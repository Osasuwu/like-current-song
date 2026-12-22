"""Windows host — tray icon rendering + synthesized-tone beep feedback.

Split out of `hosts/windows.py` in #55. Owns everything `TrayFeedback`
needs to confirm a like/remove/error to the user: the logo and heart icon
bitmaps and the PCM tone synthesis played through `winsound.PlaySound`.
"""

from __future__ import annotations

import logging
import math
import struct
import threading
import time
import webbrowser
from array import array
from collections.abc import Callable

from like_spotify.core.types import TrackLink

from .. import _common

logger = logging.getLogger(__name__)

# ── Tray icon + feedback ───────────────────────────────────────────────


# The logo's heart in a 100-unit box, as cubic Bézier segments — the same
# curves as `docs/logo.svg` and the Android launcher icon. The pause-play
# mark those carry inside the heart is left out here: at tray size it is a
# smudge.
_HEART = (
    ((50, 88), (20, 66), (6, 50), (6, 32)),
    ((6, 32), (6, 18), (17, 8), (30, 8)),
    ((30, 8), (39, 8), (46, 13), (50, 20)),
    ((50, 20), (54, 13), (61, 8), (70, 8)),
    ((70, 8), (83, 8), (94, 18), (94, 32)),
    ((94, 32), (94, 50), (80, 66), (50, 88)),
)

_ICON_SIZE = 64
# Drawn this many times larger and scaled down: Pillow's polygons have no
# anti-aliasing of their own.
_SUPERSAMPLE = 4


def _heart_points(scale: float, dx: float, dy: float, steps: int = 16):
    """[_HEART] flattened to a polygon, scaled by [scale] and moved by (dx, dy)."""
    points = []
    for p0, p1, p2, p3 in _HEART:
        for i in range(steps):
            t = i / steps
            u = 1 - t
            a, b, c, d = u**3, 3 * u * u * t, 3 * u * t * t, t**3
            points.append((
                dx + scale * (a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0]),
                dy + scale * (a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]),
            ))
    return points


def _draw_icon(
    tile: tuple[int, int, int] | None, heart: tuple[int, int, int], size: int = _ICON_SIZE
):
    from PIL import Image, ImageDraw

    s = size * _SUPERSAMPLE
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if tile is not None:
        d.rounded_rectangle([0, 0, s - 1, s - 1], radius=s * 0.22, fill=tile)
    # The heart spans 88 x 80 units, centred on (50, 48).
    scale = s * (0.66 if tile is not None else 1.0) / 100
    d.polygon(
        _heart_points(scale, s / 2 - 50 * scale, s / 2 - 48 * scale),
        fill=heart,
    )
    return img.resize((size, size), Image.LANCZOS)


def _make_logo_icon(size: int = _ICON_SIZE):
    """The logo: a white heart on the violet tile. The tray at rest, the
    Settings window, and (at 256 px) the frozen exe's file icon."""
    return _draw_icon(_ICON_BRAND, _ICON_WHITE, size)


def _make_heart_icon(color: tuple[int, int, int]):
    """A bare heart in [color] — the flash a like or a failure shows."""
    return _draw_icon(None, color)


# The logo's violet, the same as `docs/logo.svg` and the launcher icon.
_ICON_BRAND = (91, 63, 217)
_ICON_WHITE = (255, 255, 255)
_ICON_RED = (255, 60, 60)


_TONE_SAMPLE_RATE = 44100


def _synth_tone(segments: list[tuple[int, int]], volume: float = 1.0) -> bytes:
    """Render (frequency_hz, duration_ms) segments to an in-memory PCM16
    mono WAV buffer, playable via `winsound.PlaySound(..., SND_MEMORY)`.

    Exists because the two built-in `winsound` options both failed on
    real hardware: `MessageBeep` plays a named system-event sound, which
    Focus Assist / Do Not Disturb suppresses like any notification sound;
    `Beep` drives the legacy PC-speaker/timer tone, which modern audio
    codecs leave unwired to the physical speakers (confirmed silent here —
    only a brief hiccup in whatever else was playing). A synthesized tone
    plays as an ordinary audio-session buffer instead, the way the phone
    plays its `AudioTrack` feedback (`FeedbackPlayer.kt`, synthesized by
    `FeedbackTones.kt` with this same algorithm), rather than routing
    through any OS notification channel.

    `volume` (0.0-1.0, see `_common.resolve_feedback_volume`) scales a
    24000-peak waveform, so 0.5 reproduces the level this shipped at
    before the setting existed.
    """
    peak = 24000 * max(0.0, min(1.0, volume))
    fade = int(_TONE_SAMPLE_RATE * 0.005)  # 5ms fade in/out — avoids clicks
    gap = int(_TONE_SAMPLE_RATE * 0.03)  # 30ms silence between notes
    samples = array("h")
    for freq, duration_ms in segments:
        n = int(_TONE_SAMPLE_RATE * duration_ms / 1000)
        for i in range(n):
            amp = 1.0
            if i < fade:
                amp = i / fade
            elif i > n - fade:
                amp = (n - i) / fade
            value = math.sin(2 * math.pi * freq * i / _TONE_SAMPLE_RATE)
            samples.append(int(value * amp * peak))
        samples.extend([0] * gap)
    data = samples.tobytes()
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(data),
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        1,  # mono
        _TONE_SAMPLE_RATE,
        _TONE_SAMPLE_RATE * 2,  # byte rate (16-bit mono)
        2,  # block align
        16,  # bits per sample
        b"data",
        len(data),
    )
    return header + data


# (frequency_hz, duration_ms) per feedback kind. like / error / undo are the
# phone's tones too: `FeedbackTones.kt` carries the same numbers, and
# tests/test_feedback.py fails when the two tables drift apart. remove
# (discard) is desktop-only — the phone has no discard trigger.
_TONE_SEGMENTS: dict[str, list[tuple[int, int]]] = {
    "like": [(784, 90), (1175, 110)],  # rising pair
    "remove": [(587, 150)],  # single mid tone
    "error": [(220, 90), (220, 90)],  # low double buzz
    "undo": [(1175, 90), (784, 110)],  # the like pair, falling
}


def _synth_tones(volume: float) -> dict[str, bytes]:
    """Every `_TONE_SEGMENTS` kind rendered — distinct enough to tell apart
    without looking at the tray. Rebuilt per `TrayFeedback` instance so
    `volume` (from `trigger.feedback_volume`) takes effect.
    """
    return {
        kind: _synth_tone(segments, volume=volume)
        for kind, segments in _TONE_SEGMENTS.items()
    }


def _play_tone(data: bytes) -> None:
    """Play a synthesized-tone WAV buffer through the default sound device.

    `SND_MEMORY` only, deliberately no `SND_ASYNC`: winsound rejects
    `SND_MEMORY | SND_ASYNC` outright (buffer lifetime can't be guaranteed
    for async playback from memory) and raises
    `RuntimeError: Cannot play asynchronously from memory` — see 78f1e17,
    which fixed a crash on every beep. `_beep` already runs on its own
    daemon thread, so synchronous playback here doesn't block the caller.
    """
    import winsound

    winsound.PlaySound(data, winsound.SND_MEMORY)


# What the shell sends to the icon's window when the notification itself is
# clicked (`shellapi.h`, WM_USER + 5).
_NIN_BALLOONUSERCLICK = 0x0405

# `szInfo` holds 256 UTF-16 units with its terminator. ctypes refuses a longer
# text outright, and the user would get no notification at all.
_BALLOON_UNITS = 255


def _utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _balloon_text(message: str, ending: str = "") -> str:
    """`message`, then `ending` on a line of its own, cut to what a balloon
    holds. The cut comes out of `message`: the ending always survives."""
    tail = f"\n{ending}" if ending else ""
    room = _BALLOON_UNITS - _utf16_units(tail)
    if _utf16_units(message) > room:
        while _utf16_units(message) > room - 1:
            message = message[:-1]
        message += "…"
    return message + tail


def _on_balloon_click(icon, action: Callable[[], None]) -> bool:
    """Have a click on `icon`'s notification run `action`; False if it can't.

    pystray hands the shell's messages to `_on_notify` and ignores this one,
    and has no public hook for it. So its handler is wrapped in place, and an
    icon that is built differently is left alone.
    """
    try:
        handlers = icon._message_handlers
        original = icon._on_notify
        code = next(c for c, handler in handlers.items() if handler == original)
    except (AttributeError, StopIteration):
        logger.info("tray: this pystray gives no way to hear a notification click")
        return False

    def on_notify(wparam, lparam):
        if lparam == _NIN_BALLOONUSERCLICK:
            action()
            return None
        return original(wparam, lparam)

    handlers[code] = on_notify
    return True


class TrayFeedback:
    """Owns the tray icon + flash / beep / balloon feedback."""

    def __init__(
        self,
        hotkey: str,
        volume: float = _common.DEFAULT_FEEDBACK_VOLUME,
        *,
        player: Callable[[bytes], None] = _play_tone,
        opener: Callable[[str], object] = webbrowser.open,
    ) -> None:
        self._hotkey = hotkey
        self._icon_default = _make_logo_icon()
        self._icon_success = _make_heart_icon(_ICON_WHITE)
        self._icon_error = _make_heart_icon(_ICON_RED)
        self._icon = None  # set in run()
        self._tones = _synth_tones(volume)
        self._player = player
        self._opener = opener
        # The page behind the notification on screen; None when the last one
        # named no track.
        self._link: TrackLink | None = None
        self._click_opens = False

    def attach(self, icon) -> None:
        self._icon = icon
        self._click_opens = _on_balloon_click(icon, self._open_link)

    def _open_link(self) -> None:
        link = self._link
        if link is None:
            return
        # Off the tray's message loop: starting a browser can take seconds.
        threading.Thread(target=self._opener, args=(link.url,), daemon=True).start()

    def _link_line(self, link: TrackLink | None) -> str:
        """How the notification offers `link`: a click, or the address itself
        where a click cannot be heard."""
        if link is None:
            return ""
        if self._click_opens:
            return f"{link.text}: click here"
        return f"{link.text}: {link.url}"

    def set_volume(self, volume: float) -> None:
        """Re-synthesize the tones — the tray applies a settings save live."""
        self._tones = _synth_tones(volume)

    def __call__(
        self,
        success: bool,
        title: str,
        message: str,
        *,
        kind: str = "like",
        link: TrackLink | None = None,
    ) -> None:
        threading.Thread(
            target=self._beep, args=(success, kind), daemon=True
        ).start()
        threading.Thread(target=self._flash, args=(success,), daemon=True).start()
        self._link = link
        if self._icon is not None:
            try:
                self._icon.notify(
                    _balloon_text(message or title, self._link_line(link)),
                    "Like Current Song",
                )
            except Exception:
                pass

    def _flash(self, success: bool) -> None:
        if self._icon is None:
            return
        self._icon.icon = self._icon_success if success else self._icon_error
        time.sleep(0.4)
        self._icon.icon = self._icon_default

    def _beep(self, success: bool, kind: str) -> None:
        """Audible confirmation through the default sound device.

        Plays a synthesized tone (`_synth_tone`, see module docstring)
        through `self._player` (`_play_tone` by default) rather than
        `MessageBeep` or `Beep` — both proved unreliable/silent on real
        hardware. Distinct tones per outcome so like / remove / undo /
        error are distinguishable without looking at the tray. `player`
        is an injectable seam so tests can capture playback without
        touching `winsound`/real audio.
        """
        if not success:
            tone = self._tones["error"]
        elif kind in ("remove", "undo"):
            tone = self._tones[kind]
        else:
            tone = self._tones["like"]
        self._player(tone)

    @property
    def default_icon(self):
        return self._icon_default
