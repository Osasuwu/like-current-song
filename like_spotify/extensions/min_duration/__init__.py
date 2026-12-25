"""MinDurationGate — skip likes on tracks shorter than a configured length.

The second `PreLikeAction` (#73). `like_cooldown` keys on like *history*;
this rule keys on the track itself: it refuses the like when the provider
reports a duration below `min_seconds` (default 30), so an accidental press
on an interlude, jingle or skit neither lands in the library nor bumps the
counter.

A provider that reports no duration (`CurrentTrack.duration_ms is None`,
YouTube Music today) is left alone — the gate returns `True` rather than
guess. Read-only: no `Storage` round-trip and no state file.

Off by default. Opt in from `config.json`:

    "actions": {"min_duration": {"enabled": true, "min_seconds": 30}}
"""

from __future__ import annotations

from like_spotify.core.actions import PreLikeAction
from like_spotify.core.types import LikeContext

DOMAIN = "min_duration"
DEFAULT_MIN_SECONDS = 30


class MinDurationGate(PreLikeAction):
    """Veto a like when the track is shorter than `min_seconds`."""

    def __init__(self, min_seconds: int = DEFAULT_MIN_SECONDS) -> None:
        if min_seconds < 1:
            raise ValueError("min_seconds must be >= 1")
        self._min_ms = min_seconds * 1000

    async def run(self, ctx: LikeContext) -> bool:
        duration_ms = ctx.track.duration_ms
        if duration_ms is None:
            return True
        return duration_ms >= self._min_ms


def PRE_LIKE_ACTION(min_seconds: int = DEFAULT_MIN_SECONDS) -> MinDurationGate:
    """Factory called by the host with the `actions.min_duration` keys."""
    return MinDurationGate(min_seconds=min_seconds)
