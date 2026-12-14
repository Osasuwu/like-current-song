"""Which Spotify scopes the desktop asks for (#322).

Spotify Developer Terms V.3 and Policy I.1.1 allow asking only for what the
app needs to run, so a sign-in asks for the like path's scopes plus those of
the features that are switched on, and a feature switched on later signs in
again for what it adds. The scope literals below are the contract: they are
what Spotify's consent page lists, and what `docs/privacy.html` tells users.

The browser half of the PKCE flow is played by a fake `webbrowser.open`
that answers the local callback server the way Spotify's redirect would; the
token endpoint is a stubbed `requests.post`. Nothing leaves the machine.
"""

from __future__ import annotations

import http.client
import json
import socket
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any

import pytest

from like_spotify.core.errors import AuthError
from like_spotify.extensions import spotify
from like_spotify.extensions.spotify import SpotifyMusicProvider

LIKE_ONLY = "user-library-modify user-library-read user-read-playback-state"
PLAYLIST_SCOPES = "playlist-read-private playlist-modify-private playlist-modify-public"
FOLLOW_SCOPES = "user-follow-modify user-follow-read"
# What the desktop asked for at every sign-in before #322.
PRE_322_SCOPES = (
    "user-library-modify user-library-read user-read-playback-state "
    "playlist-read-private playlist-modify-private playlist-modify-public "
    "user-follow-modify user-follow-read"
)


@dataclass
class FakeResponse:
    status_code: int
    json_body: Any = None
    text: str = ""

    def json(self) -> Any:
        return self.json_body


@pytest.fixture
def callback_port(monkeypatch) -> int:
    """A free local port for the OAuth callback server, so tests never
    contend for the real 8793 or a socket still in TIME_WAIT."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(spotify, "REDIRECT_PORT", port)
    return port


def _browser(monkeypatch, port: int, *, answer: str = "code"):
    """Fake browser: records the authorize URL's query, then calls the
    callback server the way Spotify's redirect would. `answer` is "code"
    (the user approved) or an OAuth error such as "access_denied"."""
    seen: list[dict[str, list[str]]] = []

    def fake_open(url: str) -> bool:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        seen.append(query)
        reply = {"state": query["state"][0]}
        if answer == "code":
            reply["code"] = "auth-code-1"
        else:
            reply["error"] = answer
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/callback?" + urllib.parse.urlencode(reply))
        conn.getresponse().read()
        conn.close()
        return True

    monkeypatch.setattr(spotify.webbrowser, "open", fake_open)
    return seen


def _token_endpoint(monkeypatch, body: dict):
    calls: list[dict] = []

    def fake_post(url, data=None, timeout=None):
        calls.append(dict(data or {}))
        return FakeResponse(200, json_body=dict(body))

    monkeypatch.setattr(spotify.requests, "post", fake_post)
    return calls


def _saved(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ── The scope map ─────────────────────────────────────────────────────


def test_no_feature_asks_only_for_what_liking_needs() -> None:
    assert spotify.scopes_for(()) == LIKE_ONLY


@pytest.mark.parametrize(
    ("features", "expected"),
    [
        ({"playlists"}, f"{LIKE_ONLY} {PLAYLIST_SCOPES}"),
        ({"follow_artist"}, f"{LIKE_ONLY} {FOLLOW_SCOPES}"),
        (("follow_artist", "playlists"), f"{LIKE_ONLY} {PLAYLIST_SCOPES} {FOLLOW_SCOPES}"),
    ],
)
def test_each_feature_adds_exactly_its_scopes(features, expected) -> None:
    assert spotify.scopes_for(features) == expected


def test_every_feature_together_is_the_set_asked_for_before_322() -> None:
    """So a sign-in from before #322 covers every feature (no forced re-login)."""
    every = spotify.scopes_for(spotify.FEATURE_SCOPES)
    assert set(every.split()) == set(PRE_322_SCOPES.split())


def test_an_unknown_feature_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown Spotify feature 'follow'"):
        spotify.scopes_for({"follow"})


# ── Sign-in asks for, and remembers, what the features need ───────────


def test_sign_in_with_no_feature_on_asks_only_for_the_like_scopes(
    tmp_path, monkeypatch, callback_port
) -> None:
    seen = _browser(monkeypatch, callback_port)
    _token_endpoint(
        monkeypatch,
        {"access_token": "at", "refresh_token": "rt", "expires_in": 3600, "scope": LIKE_ONLY},
    )
    p = SpotifyMusicProvider(client_id="cid", token_path=tmp_path / "token.json")

    p.authorize()

    assert seen[0]["scope"] == [LIKE_ONLY]
    assert _saved(tmp_path / "token.json")["scope"] == LIKE_ONLY


def test_sign_in_asks_for_the_scopes_of_the_features_given(
    tmp_path, monkeypatch, callback_port
) -> None:
    seen = _browser(monkeypatch, callback_port)
    granted = f"{LIKE_ONLY} {FOLLOW_SCOPES}"
    _token_endpoint(
        monkeypatch,
        {"access_token": "at", "refresh_token": "rt", "expires_in": 3600, "scope": granted},
    )
    p = SpotifyMusicProvider(client_id="cid", token_path=tmp_path / "token.json")

    p.authorize(features={"follow_artist"})

    assert seen[0]["scope"] == [granted]
    assert p.missing_features({"follow_artist"}) == ()


def test_an_exchange_that_names_no_scope_stores_the_requested_ones(
    tmp_path, monkeypatch, callback_port
) -> None:
    """Spotify grants all or nothing, so what was asked for is what was given."""
    _browser(monkeypatch, callback_port)
    _token_endpoint(
        monkeypatch, {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}
    )
    p = SpotifyMusicProvider(client_id="cid", token_path=tmp_path / "token.json")

    p.authorize(features={"playlists"})

    assert _saved(tmp_path / "token.json")["scope"] == f"{LIKE_ONLY} {PLAYLIST_SCOPES}"


def test_declining_on_the_consent_page_raises_and_keeps_the_old_sign_in(
    tmp_path, monkeypatch, callback_port
) -> None:
    token_path = tmp_path / "token.json"
    old = {"access_token": "old-at", "refresh_token": "old-rt", "expires_at": 1, "scope": LIKE_ONLY}
    token_path.write_text(json.dumps(old), encoding="utf-8")
    _browser(monkeypatch, callback_port, answer="access_denied")
    exchanges = _token_endpoint(monkeypatch, {"access_token": "new"})
    p = SpotifyMusicProvider(client_id="cid", token_path=token_path)

    with pytest.raises(AuthError, match="declined.*access_denied"):
        p.authorize(features={"follow_artist"})

    assert exchanges == []
    assert _saved(token_path) == old
    assert p.missing_features({"follow_artist"}) == ("follow_artist",)


# ── Refresh keeps the stored grant current ────────────────────────────


def _expired(tmp_path, **extra) -> SpotifyMusicProvider:
    token_path = tmp_path / "token.json"
    tokens = {"access_token": "at", "refresh_token": "rt", "expires_at": 0, **extra}
    token_path.write_text(json.dumps(tokens), encoding="utf-8")
    return SpotifyMusicProvider(client_id="cid", token_path=token_path)


def test_a_refresh_stores_the_scopes_spotify_returns(tmp_path, monkeypatch) -> None:
    """A pre-#322 token learns its real grant on its first refresh."""
    p = _expired(tmp_path)
    _token_endpoint(
        monkeypatch, {"access_token": "at2", "expires_in": 3600, "scope": PRE_322_SCOPES}
    )

    p._access_token()

    assert _saved(tmp_path / "token.json")["scope"] == PRE_322_SCOPES


def test_a_refresh_that_names_no_scope_keeps_the_stored_ones(tmp_path, monkeypatch) -> None:
    p = _expired(tmp_path, scope=LIKE_ONLY)
    _token_endpoint(monkeypatch, {"access_token": "at2", "expires_in": 3600})

    p._access_token()

    assert _saved(tmp_path / "token.json")["scope"] == LIKE_ONLY


# ── What a sign-in lacks ──────────────────────────────────────────────


def _signed_in(tmp_path, **extra) -> SpotifyMusicProvider:
    token_path = tmp_path / "token.json"
    tokens = {"access_token": "at", "refresh_token": "rt", "expires_at": time.time() + 3600, **extra}
    token_path.write_text(json.dumps(tokens), encoding="utf-8")
    return SpotifyMusicProvider(client_id="cid", token_path=token_path)


def test_a_like_only_sign_in_lacks_the_features_it_was_not_granted(tmp_path) -> None:
    p = _signed_in(tmp_path, scope=LIKE_ONLY)
    assert p.missing_features({"follow_artist", "playlists"}) == ("playlists", "follow_artist")


def test_a_feature_with_only_some_of_its_scopes_is_still_missing(tmp_path) -> None:
    """Follow artist reads as well as writes; write alone is not enough."""
    p = _signed_in(tmp_path, scope=f"{LIKE_ONLY} user-follow-modify")
    assert p.missing_features({"follow_artist"}) == ("follow_artist",)


def test_a_sign_in_from_before_322_lacks_nothing(tmp_path) -> None:
    """No stored scope = the old full set, so nobody is sent to sign in again."""
    p = _signed_in(tmp_path)
    assert p.missing_features({"follow_artist", "playlists"}) == ()
