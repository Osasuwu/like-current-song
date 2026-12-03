"""Win32 `RegisterHotKey` hotkeys (#309).

The `keyboard` library hears keys through one low-level hook, which Windows
drops for good when a callback is late; these tests pin the replacement:
combos parse into RegisterHotKey's (modifiers, virtual key), a slow callback
does not lose later presses, and a combo Windows refuses is reported.
"""

from __future__ import annotations

import sys
import threading
import time

import pytest

from like_spotify.extensions.tray_hotkey_trigger import win_hotkeys as wh

# ── parsing (pure, every platform) ─────────────────────────────────────


def test_parse_default_like_combo() -> None:
    mods, vk = wh.parse_combo("ctrl+shift+alt+w")
    assert mods == wh.MOD_CONTROL | wh.MOD_SHIFT | wh.MOD_ALT
    assert vk == ord("W")


def test_parse_ignores_case_spaces_and_modifier_order() -> None:
    assert wh.parse_combo(" Alt + CTRL+ q ") == (wh.MOD_CONTROL | wh.MOD_ALT, ord("Q"))


@pytest.mark.parametrize(
    ("combo", "vk"),
    [("ctrl+f9", 0x78), ("ctrl+5", ord("5")), ("win+space", 0x20), ("shift+page down", 0x22)],
)
def test_parse_named_keys(combo: str, vk: int) -> None:
    assert wh.parse_combo(combo)[1] == vk


def test_parse_win_modifier() -> None:
    assert wh.parse_combo("win+z")[0] == wh.MOD_WIN


@pytest.mark.parametrize("combo", ["ctrl+a+b", "ctrl+shift", "", "ctrl+nosuchkey"])
def test_parse_refuses_what_registerhotkey_cannot_express(combo: str) -> None:
    with pytest.raises(ValueError):
        wh.parse_combo(combo)


# ── the message-loop thread (Windows only) ─────────────────────────────

win_only = pytest.mark.skipif(sys.platform != "win32", reason="RegisterHotKey is Win32")

# Combos nobody binds, so a developer's real hotkeys never collide with a run.
FREE = "ctrl+shift+alt+f23"
FREE2 = "ctrl+shift+alt+f22"


@win_only
def test_a_slow_callback_does_not_lose_later_presses() -> None:
    """The failure in #309: a stalled callback must not cost the next press.
    WM_HOTKEY waits in the thread's queue instead of being dropped."""
    seen: list[float] = []
    first_done = threading.Event()

    def callback() -> None:
        seen.append(time.monotonic())
        if len(seen) == 1:
            time.sleep(2.0)  # longer than any LowLevelHooksTimeout
            first_done.set()

    hk = wh.register(FREE, callback)
    try:
        wh.simulate_press(hk)
        wh.simulate_press(hk)  # arrives while the first callback still blocks
        deadline = time.monotonic() + 5
        while len(seen) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert first_done.is_set()
        assert len(seen) == 2
    finally:
        wh.unregister(hk)


@win_only
def test_a_combo_already_taken_is_refused() -> None:
    hk = wh.register(FREE, lambda: None)
    try:
        with pytest.raises(OSError, match="already"):
            wh.register(FREE, lambda: None)
    finally:
        wh.unregister(hk)


@win_only
def test_same_key_with_other_modifiers_is_a_different_hotkey() -> None:
    """The modifiers reach Windows: ctrl+shift+alt+F23 and shift+F23 are two
    combos, so holding one doesn't block the other."""
    a = wh.register(FREE, lambda: None)
    try:
        b = wh.register("shift+f23", lambda: None)
        wh.unregister(b)
    finally:
        wh.unregister(a)


@win_only
def test_unregister_frees_the_combo_and_stops_delivery() -> None:
    calls: list[str] = []
    hk = wh.register(FREE2, lambda: calls.append("old"))
    wh.unregister(hk)
    hk2 = wh.register(FREE2, lambda: calls.append("new"))  # would raise if still held
    try:
        wh.simulate_press(hk)  # the old id no longer routes anywhere
        wh.simulate_press(hk2)
        deadline = time.monotonic() + 2
        while not calls and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.1)
        assert calls == ["new"]
    finally:
        wh.unregister(hk2)


# ── the trigger uses it (Windows only) ─────────────────────────────────


@win_only
def test_tray_trigger_presses_reach_emit_and_stop_releases_the_combo() -> None:
    import asyncio

    from like_spotify.extensions.tray_hotkey_trigger import TrayHotkeyTrigger

    async def scenario() -> None:
        pressed = asyncio.Event()

        async def emit() -> None:
            pressed.set()

        trigger = TrayHotkeyTrigger(hotkey=FREE)
        await trigger.start(emit)
        try:
            wh.simulate_press(trigger._handle)
            await asyncio.wait_for(pressed.wait(), timeout=2)
        finally:
            await trigger.stop()
        # Released: registering the combo again succeeds.
        wh.unregister(wh.register(FREE, lambda: None))

    asyncio.run(scenario())


def test_same_hotkey_ignores_modifier_order_and_case() -> None:
    from like_spotify.extensions.tray_hotkey_trigger import same_hotkey

    assert same_hotkey("ctrl+alt+w", "Alt+Ctrl+W")
    assert not same_hotkey("ctrl+alt+w", "ctrl+shift+w")
