"""Regression tests for TrayFeedback._beep / _synth_tone (feedback.py).

Slice: #56. `hosts/windows.py`'s split in #55 isolated `TrayFeedback` into
its own module but left it untested — exactly where the SND_ASYNC-from-
memory crash (78f1e17) lived. `_play_tone` is an injectable seam
(`TrayFeedback(..., player=...)`) so these tests never touch a real sound
device.
"""

from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

import pytest

from like_spotify.core.types import TrackLink
from like_spotify.hosts.windows import feedback


# ── _synth_tone / _synth_tones ─────────────────────────────────────────


def test_synth_tone_produces_a_valid_wav_header() -> None:
    data = feedback._synth_tone([(440, 50)], volume=1.0)
    assert data[:4] == b"RIFF"
    assert data[8:12] == b"WAVE"
    assert data[12:16] == b"fmt "


def _peak(wav: bytes) -> int:
    """Largest absolute 16-bit sample after the 44-byte WAV header."""
    body = wav[44:]
    return max(abs(s) for s in struct.unpack(f"<{len(body) // 2}h", body))


def test_synth_tone_volume_scales_peak_amplitude() -> None:
    loud = feedback._synth_tone([(440, 50)], volume=1.0)
    quiet = feedback._synth_tone([(440, 50)], volume=0.1)
    # Volume doesn't change duration, only amplitude.
    assert len(loud) == len(quiet)
    # Samples, not raw bytes: the largest *byte* is 0xFF at any volume.
    assert _peak(loud) > 0
    assert _peak(quiet) == pytest.approx(_peak(loud) / 10, abs=2)


def test_synth_tones_returns_distinct_like_remove_error_undo() -> None:
    tones = feedback._synth_tones(volume=1.0)
    assert set(tones) == {"like", "remove", "error", "undo"}
    assert len(set(tones.values())) == 4


def test_like_rises_and_undo_is_the_same_pair_falling() -> None:
    # #266: undo is the like taken back — same two notes, opposite direction.
    assert feedback._TONE_SEGMENTS["like"] == [(784, 90), (1175, 110)]
    assert feedback._TONE_SEGMENTS["undo"] == [(1175, 90), (784, 110)]


_KOTLIN_TONES = (
    Path(__file__).resolve().parents[1]
    / "android/app/src/main/kotlin/com/osasuwu/like_spotify/FeedbackTones.kt"
)


def test_phone_and_desktop_share_the_like_error_undo_tones() -> None:
    # #266: the phone synthesizes the same segments, so a like sounds the same
    # on both. Parsed from FeedbackTones.kt's `val X = tone(hz to ms, ...)`.
    source = _KOTLIN_TONES.read_text(encoding="utf-8")
    phone = {
        name.lower(): [
            (int(hz), int(ms))
            for hz, ms in re.findall(r"(\d+)\s+to\s+(\d+)", args)
        ]
        for name, args in re.findall(r"val\s+(\w+)\s*=\s*tone\(([^)]*)\)", source)
    }
    shared = {k: v for k, v in feedback._TONE_SEGMENTS.items() if k != "remove"}
    assert phone == shared


# ── TrayFeedback._beep: tone selection ──────────────────────────────────


def _make_feedback(player):
    return feedback.TrayFeedback("ctrl+alt+l", player=player)


def test_beep_success_like_plays_like_tone() -> None:
    calls: list[bytes] = []
    fb = _make_feedback(player=calls.append)

    fb._beep(success=True, kind="like")

    assert calls == [fb._tones["like"]]


def test_beep_success_remove_plays_remove_tone() -> None:
    calls: list[bytes] = []
    fb = _make_feedback(player=calls.append)

    fb._beep(success=True, kind="remove")

    assert calls == [fb._tones["remove"]]


def test_beep_success_undo_plays_undo_tone() -> None:
    calls: list[bytes] = []
    fb = _make_feedback(player=calls.append)

    fb._beep(success=True, kind="undo")

    assert calls == [fb._tones["undo"]]


def test_beep_failure_plays_error_tone_regardless_of_kind() -> None:
    calls: list[bytes] = []
    fb = _make_feedback(player=calls.append)

    fb._beep(success=False, kind="remove")

    assert calls == [fb._tones["error"]]


# ── _play_tone: the real winsound seam ──────────────────────────────────
#
# Real `winsound.PlaySound` rejects `SND_MEMORY | SND_ASYNC` outright and
# raises `RuntimeError: Cannot play asynchronously from memory` — every
# beep crashed with this before 78f1e17. A fake winsound that reproduces
# that check pins the fix: `_play_tone` must never pass the async flag.


class _FakeWinsound:
    SND_MEMORY = 4
    SND_ASYNC = 1

    def __init__(self) -> None:
        self.calls: list[tuple[bytes, int]] = []

    def PlaySound(self, data: bytes, flags: int) -> None:
        if flags & self.SND_ASYNC and flags & self.SND_MEMORY:
            raise RuntimeError("Cannot play asynchronously from memory")
        self.calls.append((data, flags))


@pytest.fixture
def fake_winsound(monkeypatch) -> _FakeWinsound:
    fake = _FakeWinsound()
    monkeypatch.setitem(sys.modules, "winsound", fake)
    return fake


def test_play_tone_uses_sync_memory_playback(fake_winsound) -> None:
    feedback._play_tone(b"tonedata")

    assert fake_winsound.calls == [(b"tonedata", fake_winsound.SND_MEMORY)]


def test_tray_at_rest_shows_the_logo_tile() -> None:
    # The violet tile with a white heart, matching the launcher icon and
    # docs/logo.svg — not a bare heart, which the flashes use.
    icon = feedback._make_logo_icon()
    assert icon.size == (64, 64)
    assert icon.getpixel((32, 3))[:3] == feedback._ICON_BRAND
    assert icon.getpixel((32, 32))[:3] == feedback._ICON_WHITE


def test_flash_hearts_leave_the_corners_clear() -> None:
    icon = feedback._make_heart_icon(feedback._ICON_RED)
    assert icon.getpixel((1, 1))[3] == 0
    assert icon.getpixel((32, 40))[:3] == feedback._ICON_RED


# ── The notification: a track's name with its link (#343) ───────────────

_LINK = TrackLink(url="https://example.test/trk-42", text="LISTEN HERE")
_WM_NOTIFY = 1035
_WM_LBUTTONUP = 0x0202


class _PystrayIcon:
    """The parts of pystray 0.19's Win32 icon a notification goes through:
    one handler per window message, and a click on the icon itself."""

    def __init__(self) -> None:
        self.notified: list[str] = []
        self.icon_clicks = 0
        self._message_handlers = {1: self._on_stop, _WM_NOTIFY: self._on_notify}

    def _on_stop(self, wparam, lparam) -> None:
        raise AssertionError("not a notification message")

    def _on_notify(self, wparam, lparam) -> None:
        if lparam == _WM_LBUTTONUP:
            self.icon_clicks += 1

    def notify(self, message: str, title: str) -> None:
        self.notified.append(message)

    def shell_sends(self, lparam: int) -> None:
        self._message_handlers[_WM_NOTIFY](0, lparam)


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    """The pages opened. Threads run inline, and the flash is left out."""

    class _Inline:
        def __init__(self, target, args=(), daemon=None) -> None:
            self._run = lambda: target(*args)

        def start(self) -> None:
            self._run()

    monkeypatch.setattr(feedback.threading, "Thread", _Inline)
    monkeypatch.setattr(feedback.TrayFeedback, "_flash", lambda self, success: None)
    return []


def _attached(icon, opened: list[str]) -> feedback.TrayFeedback:
    fb = feedback.TrayFeedback(
        "ctrl+alt+l", player=lambda _tone: None, opener=opened.append
    )
    fb.attach(icon)
    return fb


def test_clicking_a_track_notification_opens_its_page(opened) -> None:
    icon = _PystrayIcon()
    fb = _attached(icon, opened)

    fb(True, "Liked", "Song — Artist", link=_LINK)
    assert icon.notified == ["Song — Artist\nLISTEN HERE: click here"]

    icon.shell_sends(feedback._NIN_BALLOONUSERCLICK)
    assert opened == ["https://example.test/trk-42"]


def test_a_later_notification_without_a_track_opens_nothing(opened) -> None:
    icon = _PystrayIcon()
    fb = _attached(icon, opened)

    fb(True, "Liked", "Song — Artist", link=_LINK)
    fb(False, "Nothing playing", "")
    icon.shell_sends(feedback._NIN_BALLOONUSERCLICK)

    assert icon.notified[-1] == "Nothing playing"
    assert opened == []


def test_a_click_on_the_icon_still_reaches_pystray(opened) -> None:
    icon = _PystrayIcon()
    fb = _attached(icon, opened)
    fb(True, "Liked", "Song — Artist", link=_LINK)

    icon.shell_sends(_WM_LBUTTONUP)

    assert icon.icon_clicks == 1
    assert opened == []


def test_the_address_is_shown_where_a_click_cannot_be_heard(opened) -> None:
    class _OtherIcon:
        def __init__(self) -> None:
            self.notified: list[str] = []

        def notify(self, message: str, title: str) -> None:
            self.notified.append(message)

    icon = _OtherIcon()
    _attached(icon, opened)(True, "Liked", "Song — Artist", link=_LINK)

    assert icon.notified == [
        "Song — Artist\nLISTEN HERE: https://example.test/trk-42"
    ]


@pytest.mark.parametrize("letter", ["a", "\N{MUSICAL SYMBOL G CLEF}"])
def test_a_long_message_is_cut_to_the_balloon_and_keeps_its_link(letter) -> None:
    text = feedback._balloon_text(letter * 400, "LISTEN HERE: click here")

    assert text.endswith("…\nLISTEN HERE: click here")
    # 256 UTF-16 units is `szInfo`, terminator included. A clef takes two, so
    # it can leave one unused.
    assert 254 <= len(text.encode("utf-16-le")) // 2 <= 255
