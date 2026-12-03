"""Tray-hotkey Trigger — default flavor.

Global keyboard hotkey emits a like intent. The callback fires on a hotkey
thread; we schedule the async emit on the host's event loop via
`run_coroutine_threadsafe`.

On Windows the combo is registered with `RegisterHotKey` (`win_hotkeys`),
which Windows cannot silently drop. Elsewhere the `keyboard` library's
low-level hook is still the way in (#309).
"""

from __future__ import annotations

import asyncio
import sys

from like_spotify.core.trigger import EmitFn, Trigger

DEFAULT_HOTKEY = "ctrl+shift+alt+w"


def same_hotkey(a: str, b: str) -> bool:
    """True when two combos name the same keys: case, the spaces around
    '+' and the order of the modifiers do not matter, as for Windows, which
    compares (modifiers, key) (#309). Two triggers on one combo would both
    fire on every press, or the second would fail to register, so every
    place that accepts a hotkey refuses a duplicate."""
    from .win_hotkeys import parse_combo

    try:
        return parse_combo(a) == parse_combo(b)
    except ValueError:
        pass

    def norm(combo: str) -> str:
        return "+".join(part.strip().lower() for part in combo.strip().split("+"))

    return norm(a) == norm(b)


class TrayHotkeyTrigger(Trigger):
    def __init__(self, hotkey: str = DEFAULT_HOTKEY) -> None:
        self.hotkey = hotkey
        self._loop: asyncio.AbstractEventLoop | None = None
        self._emit: EmitFn | None = None
        self._registered = False
        self._handle = None  # win_hotkeys.Hotkey on Windows

    async def start(self, emit: EmitFn) -> None:
        self._loop = asyncio.get_running_loop()
        self._emit = emit
        if sys.platform == "win32":
            from . import win_hotkeys

            # Off the event loop: the round trip to the hotkey thread must
            # not stall a like that is running on it.
            self._handle = await asyncio.to_thread(
                win_hotkeys.register, self.hotkey, self._on_hotkey
            )
        else:
            import keyboard

            keyboard.add_hotkey(self.hotkey, self._on_hotkey, suppress=False)
        self._registered = True

    async def stop(self) -> None:
        if not self._registered:
            return
        if self._handle is not None:
            from . import win_hotkeys

            handle, self._handle = self._handle, None
            await asyncio.to_thread(win_hotkeys.unregister, handle)
        else:
            import keyboard

            try:
                keyboard.remove_hotkey(self.hotkey)
            except (KeyError, ValueError):
                pass
        self._registered = False

    def _on_hotkey(self) -> None:
        if self._loop is None or self._emit is None:
            return
        asyncio.run_coroutine_threadsafe(self._emit(), self._loop)


def TRIGGER(hotkey: str = DEFAULT_HOTKEY) -> TrayHotkeyTrigger:
    return TrayHotkeyTrigger(hotkey=hotkey)
