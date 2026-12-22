"""Spotify ends a sign-in by itself, six months after it was made (#344).

The token endpoint then answers a refresh with 400 `invalid_grant`. The user
has to sign in again, and nothing of theirs may be lost meanwhile: an ended
sign-in is not a disconnect, which deletes their data (#323).
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from like_spotify.core.errors import AuthError, SignInEnded, TransientError
from like_spotify.core.pipeline import DiscardPipeline, Pipeline
from like_spotify.extensions import spotify
from like_spotify.extensions.spotify import SpotifyMusicProvider
from like_spotify.hosts import _common
from like_spotify.hosts.settings import services
from tests.test_spotify_provider import FakeResponse

ENDED = FakeResponse(
    400,
    text='{"error":"invalid_grant"}',
    json_body={"error": "invalid_grant", "error_description": "Refresh token revoked"},
)


@pytest.fixture
def token_path(tmp_path):
    path = tmp_path / "spotify_token.json"
    _store(path, access="old-at", refresh="old-rt", expires_at=0)
    return path


def _store(path, *, access: str, refresh: str, expires_at: float) -> None:
    path.write_text(
        json.dumps({"access_token": access, "refresh_token": refresh, "expires_at": expires_at}),
        encoding="utf-8",
    )


def _provider(token_path) -> SpotifyMusicProvider:
    return SpotifyMusicProvider(client_id="cid", token_path=token_path)


def _answer(monkeypatch, *answers) -> list[str]:
    """Answers each refresh in turn; returns the refresh tokens it was sent."""
    sent: list[str] = []
    queue = list(answers)

    def post(url, data=None, **kw):
        sent.append(data["refresh_token"])
        answer = queue.pop(0)
        return answer() if callable(answer) else answer

    monkeypatch.setattr("like_spotify.extensions.spotify.requests.post", post)
    monkeypatch.setattr(
        "like_spotify.extensions.spotify.requests.get",
        lambda url, headers=None, **kw: FakeResponse(200, json_body={"id": headers["Authorization"]}),
    )
    return sent


def test_an_ended_sign_in_drops_the_tokens_and_is_no_disconnect(token_path, monkeypatch) -> None:
    sent = _answer(monkeypatch, ENDED)
    provider = _provider(token_path)

    for _ in range(2):  # the second press must not ask Spotify again
        with pytest.raises(SignInEnded):
            asyncio.run(provider.user_id())

    assert sent == ["old-rt"]
    assert provider.sign_in_ended and not provider.has_tokens
    # The file stays without the tokens: a missing one, or a moved count, is
    # how the tray tells a disconnect, and that deletes the user's data.
    assert "old-rt" not in token_path.read_text(encoding="utf-8")
    assert spotify.disconnects(token_path.parent) == 0
    # And the next start still knows.
    assert _provider(token_path).sign_in_ended


@pytest.mark.parametrize(
    "answer, error",
    [
        (FakeResponse(503, text="busy"), TransientError),
        (FakeResponse(400, text="", json_body={"error": "invalid_client"}), AuthError),
        (FakeResponse(400, text="<html>", json_body=["not", "an", "object"]), AuthError),
    ],
)
def test_no_other_failure_ends_the_sign_in(token_path, monkeypatch, answer, error) -> None:
    _answer(monkeypatch, answer)
    provider = _provider(token_path)

    with pytest.raises(error) as raised:
        asyncio.run(provider.user_id())

    assert not isinstance(raised.value, SignInEnded)
    assert not provider.sign_in_ended
    assert "old-rt" in token_path.read_text(encoding="utf-8")


def test_a_token_another_process_replaced_is_used_instead(token_path, monkeypatch) -> None:
    def replaced_meanwhile():
        _store(token_path, access="new-at", refresh="new-rt", expires_at=time.time() + 3600)
        return ENDED

    sent = _answer(monkeypatch, replaced_meanwhile)
    provider = _provider(token_path)

    assert asyncio.run(provider.user_id()) == "Bearer new-at"
    assert sent == ["old-rt"]
    assert "new-rt" in token_path.read_text(encoding="utf-8")


def test_a_replacement_that_has_run_out_is_refreshed_itself(token_path, monkeypatch) -> None:
    def replaced_meanwhile():
        _store(token_path, access="new-at", refresh="new-rt", expires_at=0)
        return ENDED

    sent = _answer(monkeypatch, replaced_meanwhile, ENDED)

    with pytest.raises(SignInEnded):
        asyncio.run(_provider(token_path).user_id())

    assert sent == ["old-rt", "new-rt"]


def test_signing_in_again_elsewhere_revives_a_running_provider(token_path, monkeypatch) -> None:
    _answer(monkeypatch, ENDED)
    provider = _provider(token_path)
    provider._user_id_cache = "the account before"
    with pytest.raises(SignInEnded):
        provider._access_token()

    # The Settings window signed in, maybe to another account.
    _store(token_path, access="new-at", refresh="new-rt", expires_at=time.time() + 3600)
    provider._access_token()

    assert asyncio.run(provider.user_id()) == "Bearer new-at"


@pytest.mark.parametrize("connected_again", [False, True])
def test_a_disconnect_that_lands_during_the_refusal_stays_a_disconnect(
    token_path, monkeypatch, connected_again
) -> None:
    def disconnected_meanwhile():
        spotify.count_disconnect(token_path.parent)
        token_path.unlink()
        if connected_again:
            _store(token_path, access="new-at", refresh="new-rt", expires_at=time.time() + 3600)
        return ENDED

    _answer(monkeypatch, disconnected_meanwhile)

    with pytest.raises(AuthError, match="disconnected"):
        asyncio.run(_provider(token_path).user_id())

    # The next session's tokens, if any, are not this one's to use or drop.
    assert token_path.exists() is connected_again


@pytest.mark.parametrize("press", ["like", "discard"])
def test_a_press_says_to_sign_in_again_and_nothing_else(token_path, monkeypatch, press) -> None:
    _answer(monkeypatch, ENDED)
    shown: list[tuple[bool, str]] = []

    def feedback(success, title, message, *, kind="like"):
        shown.append((success, message))

    provider = _provider(token_path)
    pipeline = (
        Pipeline(provider=provider, feedback=feedback)
        if press == "like"
        else DiscardPipeline(provider=provider, feedback=feedback)
    )

    asyncio.run(pipeline.run_once())

    assert shown == [(False, spotify.SIGN_IN_ENDED_MESSAGE)]
    # The tray balloon holds 255 characters; pystray raises past that.
    assert len(spotify.SIGN_IN_ENDED_MESSAGE) <= 255


def test_settings_tells_an_ended_sign_in_from_none(token_path, monkeypatch) -> None:
    monkeypatch.setattr(_common, "SPOTIFY_TOKEN_FILE", token_path)
    assert services.spotify_connected("cid")
    assert not services.spotify_sign_in_ended("cid")

    token_path.write_text(json.dumps({spotify.SIGN_IN_ENDED: True}), encoding="utf-8")
    assert services.spotify_sign_in_ended("cid")
    assert not services.spotify_connected("cid")

    token_path.unlink()
    assert not services.spotify_sign_in_ended("cid")
