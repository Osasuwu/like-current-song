"""Tests for MinDurationGate, the second PreLikeAction (#73)."""

from __future__ import annotations

import pytest

from like_spotify.core.types import CurrentTrack, LikeContext
from like_spotify.extensions.min_duration import PRE_LIKE_ACTION, MinDurationGate


def _ctx(duration_ms: int | None) -> LikeContext:
    return LikeContext(
        track=CurrentTrack(
            provider="spotify",
            provider_track_id="trk-42",
            title="Interlude",
            artists=("Artist",),
            duration_ms=duration_ms,
        )
    )


@pytest.mark.asyncio
async def test_vetoes_a_track_shorter_than_the_threshold() -> None:
    gate = MinDurationGate(min_seconds=30)

    assert await gate.run(_ctx(29_999)) is False


@pytest.mark.asyncio
async def test_allows_a_track_at_the_threshold() -> None:
    gate = MinDurationGate(min_seconds=30)

    assert await gate.run(_ctx(30_000)) is True


@pytest.mark.asyncio
async def test_allows_a_track_with_unknown_duration() -> None:
    # A provider that reports no length (YouTube Music today) is not guessed at.
    gate = MinDurationGate(min_seconds=30)

    assert await gate.run(_ctx(None)) is True


@pytest.mark.asyncio
async def test_default_threshold_is_thirty_seconds() -> None:
    gate = MinDurationGate()

    assert await gate.run(_ctx(29_999)) is False
    assert await gate.run(_ctx(30_000)) is True


@pytest.mark.asyncio
async def test_threshold_is_configurable() -> None:
    gate = MinDurationGate(min_seconds=90)

    assert await gate.run(_ctx(89_999)) is False
    assert await gate.run(_ctx(90_000)) is True


@pytest.mark.asyncio
async def test_factory_builds_the_gate_with_its_threshold() -> None:
    gate = PRE_LIKE_ACTION(min_seconds=10)

    assert await gate.run(_ctx(9_999)) is False
    assert await gate.run(_ctx(10_000)) is True


@pytest.mark.parametrize("min_seconds", [0, -5])
def test_rejects_a_non_positive_threshold(min_seconds: int) -> None:
    with pytest.raises(ValueError, match="min_seconds must be >= 1"):
        MinDurationGate(min_seconds=min_seconds)
