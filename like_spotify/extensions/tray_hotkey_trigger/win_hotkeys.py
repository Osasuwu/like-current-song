"""Global hotkeys through Win32 `RegisterHotKey` (#309).

Why not the `keyboard` library: it hears keys through one low-level keyboard
hook per process, and since Windows 7 the system removes such a hook for
good, without telling anyone, when a callback runs past
`LowLevelHooksTimeout`. Our callback is Python and has to take the GIL,
which other threads hold during network calls, so after a few hours the
hotkeys went dead while the tray kept running.

`RegisterHotKey` has no callback deadline: Windows posts `WM_HOTKEY` to the
registering thread's message queue, and a press waits there until the
thread reads it. One daemon thread owns that queue for the whole process;
registration happens on it, since a hotkey belongs to the thread that
registered it.

`parse_combo` is pure and runs everywhere; the rest needs Windows.
"""

from __future__ import annotations

import itertools
import queue
import sys
import threading
from collections.abc import Callable
from concurrent.futures import Future

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000  # a held combo fires once, not at the key-repeat rate

_MODIFIERS = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "alt": MOD_ALT,
    "win": MOD_WIN,
    "windows": MOD_WIN,
    "super": MOD_WIN,
    "cmd": MOD_WIN,
}

_KEYS: dict[str, int] = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): ord(str(d)) for d in range(10)},
    **{f"F{n}": 0x6F + n for n in range(1, 25)},
    **{f"NUM {d}": 0x60 + d for d in range(10)},
    "SPACE": 0x20,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "TAB": 0x09,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "BACKSPACE": 0x08,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "DEL": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGE UP": 0x21,
    "PAGEUP": 0x21,
    "PAGE DOWN": 0x22,
    "PAGEDOWN": 0x22,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "PRINT SCREEN": 0x2C,
    "PAUSE": 0x13,
    ";": 0xBA,
    "=": 0xBB,
    ",": 0xBC,
    "-": 0xBD,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "'": 0xDE,
}


def parse_combo(combo: str) -> tuple[int, int]:
    """`'ctrl+shift+alt+w'` → `(modifier flags, virtual-key code)`.

    RegisterHotKey takes any set of modifiers plus exactly one other key;
    anything else raises `ValueError` naming what is wrong.
    """
    parts = [" ".join(p.split()).lower() for p in combo.split("+")]
    if not combo.strip() or any(not p for p in parts):
        raise ValueError(f"'{combo.strip()}' is not a key combination")
    mods = 0
    keys: list[str] = []
    for part in parts:
        if part in _MODIFIERS:
            mods |= _MODIFIERS[part]
        else:
            keys.append(part)
    if len(keys) != 1:
        raise ValueError(
            f"'{combo.strip()}' needs exactly one key besides ctrl/shift/alt/win, "
            f"found {len(keys)}"
        )
    vk = _KEYS.get(keys[0].upper())
    if vk is None:
        raise ValueError(f"'{keys[0]}' is not a key name this app knows")
    return mods, vk


class HotkeyTaken(OSError):
    """Windows refused the combo because something already holds it."""


class Hotkey:
    """A registered combo; pass it back to `unregister`."""

    def __init__(self, hotkey_id: int, combo: str) -> None:
        self.id = hotkey_id
        self.combo = combo


_WM_HOTKEY = 0x0312
_WM_APP_WAKE = 0x8000 + 1  # WM_APP + 1: "work is waiting in _requests"
_REGISTER_TIMEOUT_S = 5.0


class _Loop:
    """The one thread that owns every hotkey and reads its WM_HOTKEY."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u = self._user32
        u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        u.RegisterHotKey.restype = wintypes.BOOL
        u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        u.UnregisterHotKey.restype = wintypes.BOOL
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = wintypes.BOOL
        u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        u.PeekMessageW.restype = wintypes.BOOL
        u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostThreadMessageW.restype = wintypes.BOOL

        self._callbacks: dict[int, Callable[[], None]] = {}
        self._requests: queue.Queue[tuple[Callable[[], object], Future]] = queue.Queue()
        self._ids = itertools.count(1)
        self._tid = 0
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), name="win-hotkeys", daemon=True).start()
        if not ready.wait(_REGISTER_TIMEOUT_S) or not self._tid:
            raise OSError("the hotkey thread did not start")

    # ── loop thread ────────────────────────────────────────────────────

    def _run(self, ready: threading.Event) -> None:
        msg = self._wintypes.MSG()
        try:
            # A thread has no message queue until it touches one; make it now so
            # PostThreadMessage from other threads can't fail before the loop starts.
            self._user32.PeekMessageW(self._ctypes.byref(msg), None, 0, 0, 0)
            self._tid = self._kernel32.GetCurrentThreadId()
        finally:
            ready.set()  # a failed start must not leave the creator waiting
        while self._user32.GetMessageW(self._ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == _WM_HOTKEY:
                callback = self._callbacks.get(int(msg.wParam))
                if callback is not None:
                    try:
                        callback()
                    except Exception:
                        import logging

                        logging.getLogger(__name__).exception("hotkey callback failed")
            elif msg.message == _WM_APP_WAKE:
                self._drain()

    def _drain(self) -> None:
        while True:
            try:
                work, fut = self._requests.get_nowait()
            except queue.Empty:
                return
            if not fut.set_running_or_notify_cancel():
                continue  # the caller gave up waiting; don't act behind its back
            try:
                fut.set_result(work())
            except BaseException as e:  # noqa: BLE001 — handed to the caller
                fut.set_exception(e)

    def _do_register(self, combo: str, callback: Callable[[], None]) -> Hotkey:
        mods, vk = parse_combo(combo)
        hotkey_id = next(self._ids)
        if not self._user32.RegisterHotKey(None, hotkey_id, mods | MOD_NOREPEAT, vk):
            err = self._ctypes.get_last_error()
            if err == 1409:  # ERROR_HOTKEY_ALREADY_REGISTERED
                raise HotkeyTaken(err, f"hotkey {combo.upper()} is already used by another program")
            raise OSError(err, f"Windows refused hotkey {combo.upper()} (error {err})")
        self._callbacks[hotkey_id] = callback
        return Hotkey(hotkey_id, combo)

    def _do_unregister(self, hk: Hotkey) -> None:
        if self._callbacks.pop(hk.id, None) is not None:
            self._user32.UnregisterHotKey(None, hk.id)

    # ── any thread ─────────────────────────────────────────────────────

    def call(self, work: Callable[[], object], *, cancel_on_timeout: bool) -> object:
        """Run `work` on the loop thread and return its result.

        Requests run in order, so an unregister queued before a register of
        the same combo frees it first. On a timeout, a register is withdrawn
        if it hasn't run yet (else nobody would hold the handle to free it);
        an unregister stays queued, since it must still happen.
        """
        fut: Future = Future()
        self._requests.put((work, fut))
        if not self._user32.PostThreadMessageW(self._tid, _WM_APP_WAKE, 0, 0):
            raise OSError(self._ctypes.get_last_error(), "hotkey thread is not running")
        try:
            return fut.result(timeout=_REGISTER_TIMEOUT_S)
        except TimeoutError:
            if cancel_on_timeout and fut.cancel():
                raise
            if cancel_on_timeout:
                return fut.result()  # already running: it finishes promptly
            raise

    def post_hotkey(self, hotkey_id: int) -> None:
        self._user32.PostThreadMessageW(self._tid, _WM_HOTKEY, hotkey_id, 0)


_loop: _Loop | None = None
_loop_lock = threading.Lock()


def _get_loop() -> _Loop:
    global _loop
    if sys.platform != "win32":
        raise OSError("RegisterHotKey hotkeys need Windows")
    with _loop_lock:
        if _loop is None:
            _loop = _Loop()
        return _loop


def register(combo: str, callback: Callable[[], None]) -> Hotkey:
    """Register `combo` system-wide; `callback` runs on the hotkey thread.

    Raises `ValueError` for a combo RegisterHotKey can't express and
    `HotkeyTaken` when another program holds it, `OSError` for any other
    refusal.
    """
    parse_combo(combo)  # fail fast, on the caller's thread
    loop = _get_loop()
    return loop.call(  # type: ignore[return-value]
        lambda: loop._do_register(combo, callback), cancel_on_timeout=True
    )


def unregister(hk: Hotkey) -> None:
    loop = _get_loop()
    loop.call(lambda: loop._do_unregister(hk), cancel_on_timeout=False)


def simulate_press(hk: Hotkey) -> None:
    """Post the WM_HOTKEY a real press would; for tests."""
    _get_loop().post_hotkey(hk.id)
