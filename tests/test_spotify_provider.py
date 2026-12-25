"""Contract tests for SpotifyMusicProvider.

We don't re-test the OAuth flow here; just the library calls the pipeline
makes — `is_liked`, `like`, `dislike` and `follow_artist` — against the
generic `/me/library` endpoints and their entity-specific fallbacks (#121).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from like_spotify.core.errors import RateLimited, TransientError
from like_spotify.core.types import CurrentTrack, TrackLink
from like_spotify.extensions.spotify import SpotifyMusicProvider


@dataclass
class FakeResponse:
    status_code: int
    text: str = ""
    json_body: Any = None
    headers: dict[str, str] | None = None

    def __post_init__(self) -> None:
        if self.headers is None:
            self.headers = {}

    def json(self) -> Any:
        return self.json_body


def _provider(tmp_path) -> SpotifyMusicProvider:
    """Build a provider with a primed access token to skip auth refresh."""
    import time

    token_path = tmp_path / "token.json"
    p = SpotifyMusicProvider(client_id="cid", token_path=token_path)
    # Inject a non-expired access token so _access_token() short-circuits.
    p._tokens = {
        "access_token": "test-token",
        "refresh_token": "rt",
        "expires_at": time.time() + 3600,
    }
    return p


def _track(track_id: str = "trk1") -> CurrentTrack:
    return CurrentTrack(
        provider="spotify", provider_track_id=track_id, title="t", artists=("a",)
    )


@pytest.fixture(autouse=True)
def _forget_endpoint_choice():
    """The generic-vs-legacy decision lives for the process lifetime, so it has
    to be cleared between tests."""
    SpotifyMusicProvider._use_legacy_library_endpoints = False
    yield
    SpotifyMusicProvider._use_legacy_library_endpoints = False


def _record(monkeypatch, method: str, respond) -> list[dict[str, Any]]:
    """Stub `requests.<method>`, recording every call and answering with
    `respond(url)`. Returns the growing call log, so tests can assert on the
    exact endpoint sequence the fallback produced."""
    calls: list[dict[str, Any]] = []

    def fake(url, headers=None, params=None, json=None, timeout=None):
        calls.append({"url": url, "params": params, "json": json})
        return respond(url)

    monkeypatch.setattr(f"like_spotify.extensions.spotify.requests.{method}", fake)
    return calls


# ── is_liked ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_is_liked_true(monkeypatch, tmp_path) -> None:
    calls = _record(
        monkeypatch, "get", lambda url: FakeResponse(status_code=200, json_body=[True])
    )

    p = _provider(tmp_path)
    assert await p.is_liked(_track("trk-42")) is True
    assert calls[-1]["url"].endswith("/me/library/contains")
    assert calls[-1]["params"] == {"uris": "spotify:track:trk-42"}


@pytest.mark.asyncio
async def test_is_liked_false(monkeypatch, tmp_path) -> None:
    _record(
        monkeypatch, "get", lambda url: FakeResponse(status_code=200, json_body=[False])
    )
    p = _provider(tmp_path)
    assert await p.is_liked(_track()) is False


@pytest.mark.asyncio
async def test_is_liked_empty_body_treated_as_false(monkeypatch, tmp_path) -> None:
    _record(
        monkeypatch, "get", lambda url: FakeResponse(status_code=200, json_body=[])
    )
    p = _provider(tmp_path)
    assert await p.is_liked(_track()) is False


@pytest.mark.asyncio
async def test_is_liked_accepts_a_uri_keyed_answer(monkeypatch, tmp_path) -> None:
    _record(
        monkeypatch,
        "get",
        lambda url: FakeResponse(
            status_code=200, json_body={"spotify:track:trk-42": True}
        ),
    )
    p = _provider(tmp_path)
    assert await p.is_liked(_track("trk-42")) is True


@pytest.mark.asyncio
async def test_is_liked_falls_back_to_the_legacy_endpoint(monkeypatch, tmp_path) -> None:
    def respond(url):
        if url.endswith("/me/library/contains"):
            return FakeResponse(status_code=404, text="not found")
        return FakeResponse(status_code=200, json_body=[True])

    calls = _record(monkeypatch, "get", respond)

    p = _provider(tmp_path)
    assert await p.is_liked(_track("trk-42")) is True
    assert [c["url"].rsplit("/v1", 1)[-1] for c in calls] == [
        "/me/library/contains",
        "/me/tracks/contains",
    ]
    assert calls[-1]["params"] == {"ids": "trk-42"}


# ── like ──────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_like_uses_the_generic_library_endpoint(monkeypatch, tmp_path) -> None:
    calls = _record(monkeypatch, "put", lambda url: FakeResponse(status_code=200))

    p = _provider(tmp_path)
    await p.like(_track("trk-42"))

    assert len(calls) == 1
    assert calls[0]["url"].endswith("/me/library")
    # `uris` is a query parameter; a JSON body gets a 400 (#150).
    assert calls[0]["params"] == {"uris": "spotify:track:trk-42"}
    assert calls[0]["json"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404])
async def test_like_falls_back_to_the_legacy_endpoint(
    monkeypatch, tmp_path, status: int
) -> None:
    def respond(url):
        if url.endswith("/me/library"):
            return FakeResponse(status_code=status, text="denied")
        return FakeResponse(status_code=200)

    calls = _record(monkeypatch, "put", respond)

    p = _provider(tmp_path)
    await p.like(_track("trk-42"))

    assert [c["url"].rsplit("/v1", 1)[-1] for c in calls] == ["/me/library", "/me/tracks"]
    assert calls[-1]["params"] == {"ids": "trk-42"}
    assert calls[-1]["json"] is None


@pytest.mark.asyncio
async def test_a_successful_fallback_is_remembered(monkeypatch, tmp_path) -> None:
    def respond(url):
        if url.endswith("/me/library"):
            return FakeResponse(status_code=404, text="not found")
        return FakeResponse(status_code=200)

    calls = _record(monkeypatch, "put", respond)

    p = _provider(tmp_path)
    await p.like(_track("trk-1"))
    await p.like(_track("trk-2"))
    await p.follow_artist("art-1")

    # Only the first write pays two round trips.
    assert [c["url"].rsplit("/v1", 1)[-1] for c in calls] == [
        "/me/library",
        "/me/tracks",
        "/me/tracks",
        "/me/following",
    ]


@pytest.mark.asyncio
async def test_a_failing_fallback_is_not_remembered(monkeypatch, tmp_path) -> None:
    def respond(url):
        if url.endswith("/me/library"):
            return FakeResponse(status_code=404, text="not found")
        return FakeResponse(status_code=500, text="boom")

    calls = _record(monkeypatch, "put", respond)

    p = _provider(tmp_path)
    with pytest.raises(TransientError):
        await p.like(_track("trk-1"))
    calls.clear()

    # A legacy failure proves nothing about /me/library, so the next write
    # tries the generic endpoint again.
    with pytest.raises(TransientError):
        await p.like(_track("trk-2"))
    assert calls[0]["url"].endswith("/me/library")


@pytest.mark.asyncio
async def test_a_bad_request_never_falls_back_and_carries_the_body(
    monkeypatch, tmp_path
) -> None:
    body = '{"error":{"status":400,"message":"Invalid uris"}}'
    calls = _record(
        monkeypatch, "put", lambda url: FakeResponse(status_code=400, text=body)
    )

    p = _provider(tmp_path)
    with pytest.raises(RuntimeError) as excinfo:
        await p.like(_track("trk-42"))

    # 400 means our own payload is wrong; the legacy endpoint cannot fix that,
    # so it must not be tried — and Spotify's message has to reach the caller.
    assert len(calls) == 1
    assert calls[0]["url"].endswith("/me/library")
    assert body in str(excinfo.value)


@pytest.mark.asyncio
async def test_rate_limits_surface_without_a_retry(monkeypatch, tmp_path) -> None:
    calls = _record(
        monkeypatch,
        "put",
        lambda url: FakeResponse(status_code=429, headers={"Retry-After": "7"}),
    )

    p = _provider(tmp_path)
    with pytest.raises(RateLimited):
        await p.like(_track())

    assert len(calls) == 1
    assert calls[0]["url"].endswith("/me/library")


@pytest.mark.asyncio
async def test_server_errors_surface_without_a_retry(monkeypatch, tmp_path) -> None:
    calls = _record(monkeypatch, "put", lambda url: FakeResponse(status_code=500))

    p = _provider(tmp_path)
    with pytest.raises(TransientError):
        await p.like(_track())

    assert len(calls) == 1


# ── follow_artist ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_follow_artist_uses_the_generic_library_endpoint(
    monkeypatch, tmp_path
) -> None:
    calls = _record(monkeypatch, "put", lambda url: FakeResponse(status_code=200))

    p = _provider(tmp_path)
    await p.follow_artist("art-7")

    assert len(calls) == 1
    assert calls[0]["url"].endswith("/me/library")
    assert calls[0]["params"] == {"uris": "spotify:artist:art-7"}
    assert calls[0]["json"] is None


@pytest.mark.asyncio
async def test_follow_artist_falls_back_to_the_legacy_endpoint(
    monkeypatch, tmp_path
) -> None:
    def respond(url):
        if url.endswith("/me/library"):
            return FakeResponse(status_code=403, text="forbidden")
        return FakeResponse(status_code=200)

    calls = _record(monkeypatch, "put", respond)

    p = _provider(tmp_path)
    await p.follow_artist("art-7")

    assert calls[-1]["url"].endswith("/me/following")
    assert calls[-1]["params"] == {"type": "artist", "ids": "art-7"}


# ── dislike ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_dislike_deletes_through_the_generic_library_endpoint(
    monkeypatch, tmp_path
) -> None:
    """Spotify has no dislike endpoint, so the strongest negative we can send
    is the exact inverse of `like`: the same URL, the DELETE verb (#172)."""
    calls = _record(monkeypatch, "delete", lambda url: FakeResponse(status_code=200))

    p = _provider(tmp_path)
    await p.dislike(_track("trk-42"))

    assert len(calls) == 1
    assert calls[0]["url"].endswith("/me/library")
    assert calls[0]["params"] == {"uris": "spotify:track:trk-42"}
    assert calls[0]["json"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404])
async def test_dislike_falls_back_to_the_legacy_endpoint(
    monkeypatch, tmp_path, status: int
) -> None:
    def respond(url):
        if url.endswith("/me/library"):
            return FakeResponse(status_code=status, text="denied")
        return FakeResponse(status_code=200)

    calls = _record(monkeypatch, "delete", respond)

    p = _provider(tmp_path)
    await p.dislike(_track("trk-42"))

    assert [c["url"].rsplit("/v1", 1)[-1] for c in calls] == [
        "/me/library",
        "/me/tracks",
    ]
    assert calls[-1]["params"] == {"ids": "trk-42"}
    assert calls[-1]["json"] is None


@pytest.mark.asyncio
async def test_dislike_shares_the_remembered_endpoint_choice(
    monkeypatch, tmp_path
) -> None:
    """The latch is per-class, not per-verb: a fallback learned by a like
    spares the dislike its wasted round trip too."""
    _record(monkeypatch, "put", lambda url: FakeResponse(
        status_code=404 if url.endswith("/me/library") else 200
    ))
    deletes = _record(monkeypatch, "delete", lambda url: FakeResponse(status_code=200))

    p = _provider(tmp_path)
    await p.like(_track("trk-1"))
    await p.dislike(_track("trk-1"))

    assert [c["url"].rsplit("/v1", 1)[-1] for c in deletes] == ["/me/tracks"]


@pytest.mark.asyncio
async def test_dislike_surfaces_rate_limits(monkeypatch, tmp_path) -> None:
    calls = _record(
        monkeypatch,
        "delete",
        lambda url: FakeResponse(status_code=429, headers={"Retry-After": "7"}),
    )

    p = _provider(tmp_path)
    with pytest.raises(RateLimited):
        await p.dislike(_track())

    assert len(calls) == 1


# ── unlike / is_following_artist / unfollow_artist (#270) ────────────


def test_spotify_provider_can_undo_a_like_and_a_follow(tmp_path) -> None:
    from like_spotify.core.music_provider import (
        UnfollowCapableProvider,
        UnlikeCapableProvider,
    )

    p = _provider(tmp_path)
    assert isinstance(p, UnlikeCapableProvider)
    assert isinstance(p, UnfollowCapableProvider)


@pytest.mark.asyncio
async def test_unlike_deletes_the_track_from_the_library(monkeypatch, tmp_path) -> None:
    calls = _record(monkeypatch, "delete", lambda url: FakeResponse(status_code=200))

    await _provider(tmp_path).unlike(_track("trk-42"))

    assert len(calls) == 1
    assert calls[0]["url"].endswith("/me/library")
    assert calls[0]["params"] == {"uris": "spotify:track:trk-42"}


@pytest.mark.asyncio
@pytest.mark.parametrize("body,expected", [([True], True), ([False], False)])
async def test_is_following_artist_asks_the_library(
    monkeypatch, tmp_path, body, expected
) -> None:
    calls = _record(
        monkeypatch, "get", lambda url: FakeResponse(status_code=200, json_body=body)
    )

    assert await _provider(tmp_path).is_following_artist("art-7") is expected
    assert calls[-1]["url"].endswith("/me/library/contains")
    assert calls[-1]["params"] == {"uris": "spotify:artist:art-7"}


@pytest.mark.asyncio
async def test_is_following_artist_falls_back_to_the_legacy_endpoint(
    monkeypatch, tmp_path
) -> None:
    def respond(url):
        if url.endswith("/me/library/contains"):
            return FakeResponse(status_code=404, text="not found")
        return FakeResponse(status_code=200, json_body=[True])

    calls = _record(monkeypatch, "get", respond)

    assert await _provider(tmp_path).is_following_artist("art-7") is True
    assert [c["url"].rsplit("/v1", 1)[-1] for c in calls] == [
        "/me/library/contains",
        "/me/following/contains",
    ]
    assert calls[-1]["params"] == {"type": "artist", "ids": "art-7"}


@pytest.mark.asyncio
async def test_unfollow_artist_deletes_through_the_library(
    monkeypatch, tmp_path
) -> None:
    calls = _record(monkeypatch, "delete", lambda url: FakeResponse(status_code=200))

    await _provider(tmp_path).unfollow_artist("art-7")

    assert len(calls) == 1
    assert calls[0]["url"].endswith("/me/library")
    assert calls[0]["params"] == {"uris": "spotify:artist:art-7"}


@pytest.mark.asyncio
async def test_unfollow_artist_falls_back_to_the_legacy_endpoint(
    monkeypatch, tmp_path
) -> None:
    def respond(url):
        if url.endswith("/me/library"):
            return FakeResponse(status_code=403, text="forbidden")
        return FakeResponse(status_code=200)

    calls = _record(monkeypatch, "delete", respond)

    await _provider(tmp_path).unfollow_artist("art-7")

    assert calls[-1]["url"].endswith("/me/following")
    assert calls[-1]["params"] == {"type": "artist", "ids": "art-7"}


# ── The playing track's page (#343) ───────────────────────────────────


def test_the_playing_track_comes_with_its_spotify_page(monkeypatch, tmp_path) -> None:
    """Spotify Developer Policy II.4.2: a track's name is shown with a link
    back to that track, in one of the wordings the guidelines allow."""
    item = {"id": "trk-42", "name": "t", "artists": [{"id": "art-1", "name": "a"}]}
    _record(
        monkeypatch,
        "get",
        lambda url: FakeResponse(status_code=200, json_body={"item": item}),
    )

    track = _provider(tmp_path)._get_currently_playing_sync()

    assert track.link == TrackLink(
        url="https://open.spotify.com/track/trk-42", text="LISTEN ON SPOTIFY"
    )


def test_the_playing_track_carries_its_duration(monkeypatch, tmp_path) -> None:
    """The `min_duration` pre-like rule needs the track's length (#73)."""
    item = {
        "id": "trk-42",
        "name": "t",
        "artists": [{"id": "art-1", "name": "a"}],
        "duration_ms": 41234,
    }
    _record(
        monkeypatch,
        "get",
        lambda url: FakeResponse(status_code=200, json_body={"item": item}),
    )

    track = _provider(tmp_path)._get_currently_playing_sync()

    assert track.duration_ms == 41234
