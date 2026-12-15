"""Switching on a feature that needs more Spotify scope (#322), desktop half.

The Settings window's Save and the end of `--setup` re-authorize when a
feature that is switched on needs a scope the current sign-in lacks. Until
Spotify grants it the feature is saved off, so the tray never runs it with
a token that cannot; declining leaves it off and says why. A sign-in from
before #322 (no stored scope) counts as the old full set and is never sent
to sign in again.

The real `SpotifyMusicProvider` reads a token file in a tmp dir; only its
`authorize` (the browser round-trip) is replaced, by a fake Spotify that
grants what it is asked for, declines, or grants less.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from like_spotify.core.errors import AuthError
from like_spotify.extensions.spotify import SpotifyMusicProvider
from like_spotify.hosts import _common, _setup
from like_spotify.hosts.settings import model, services
from like_spotify.hosts.settings.model import Settings

LIKE_ONLY = "user-library-modify user-library-read user-read-playback-state"
ADDED = {
    "follow_artist": "user-follow-modify user-follow-read",
    "playlists": "playlist-read-private playlist-modify-private playlist-modify-public",
}
WITH_FOLLOW = f"{LIKE_ONLY} {ADDED['follow_artist']}"
WITH_PLAYLISTS = f"{LIKE_ONLY} {ADDED['playlists']}"


@pytest.fixture
def tmp_paths(tmp_path, monkeypatch) -> Iterator[Path]:
    monkeypatch.setattr(_common, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(_common, "SPOTIFY_TOKEN_FILE", tmp_path / "spotify_token.json")
    monkeypatch.setattr(_common, "GOOGLE_TOKEN_FILE", tmp_path / "google_token.json")
    monkeypatch.setattr(_common, "YOUTUBE_TOKEN_FILE", tmp_path / "youtube_token.json")
    # A user who accepted the current end-user terms (#324): a grant is a
    # Spotify sign-in and waits for them. The tests without them remove this.
    _common.save_config({"terms": {"accepted_version": _common.TERMS_VERSION}})
    yield tmp_path


def _without_terms() -> None:
    """A sign-in from before #324: nothing records the terms."""
    _common.CONFIG_FILE.unlink()


def _sign_in(scope: str | None) -> None:
    """A stored Spotify sign-in; `scope=None` is one from before #322."""
    tokens = {"access_token": "at", "refresh_token": "rt", "expires_at": time.time() + 3600}
    if scope is not None:
        tokens["scope"] = scope
    _common.SPOTIFY_TOKEN_FILE.write_text(json.dumps(tokens), encoding="utf-8")


def _fake_spotify(monkeypatch, *, grants: str | None = "asked", declines: str | None = None):
    """Replace the browser round-trip. Records the features each sign-in
    asked for; then stores `grants` as the granted scope ("asked" = the
    scopes of exactly what was asked), or raises `declines`."""
    asked: list[frozenset[str]] = []

    def authorize(self, features=()) -> None:
        asked.append(frozenset(features))
        if declines is not None:
            raise AuthError(declines)
        if grants == "asked":
            scope = " ".join([LIKE_ONLY, *(ADDED[f] for f in sorted(features))])
        else:
            scope = grants
        tokens = {"access_token": "new", "refresh_token": "rt", "expires_at": time.time() + 3600}
        self._tokens = {**tokens, "scope": scope}
        _common.SPOTIFY_TOKEN_FILE.write_text(json.dumps(self._tokens), encoding="utf-8")

    monkeypatch.setattr(SpotifyMusicProvider, "authorize", authorize)
    return asked


FOLLOW_ON = Settings(
    spotify_client_id="cid",
    storage_backend="sheets",
    sheets_spreadsheet_id="sheet-1",
    follow_enabled=True,
)


# ── Which features a configuration switches on ───────────────────────


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        (Settings(), frozenset()),
        (Settings(like_destination="playlist", like_playlist="Mine"), {"playlists"}),
        (Settings(like_destination="both", like_playlist="Mine"), {"playlists"}),
        (Settings(archive_enabled=True, archive_playlist="Weekly"), {"playlists"}),
        # A name kept under a switch that is off needs nothing.
        (Settings(archive_playlist="Weekly", like_playlist="Mine"), frozenset()),
        (
            Settings(best_enabled=True, best_playlist="Best", storage_backend="sheets"),
            {"playlists"},
        ),
        # Best and follow read the counter; with none they never run.
        (Settings(best_enabled=True, best_playlist="Best"), frozenset()),
        (Settings(follow_enabled=True, storage_backend="sheets"), {"follow_artist"}),
        (Settings(follow_enabled=True), frozenset()),
    ],
)
def test_the_features_a_configuration_switches_on(settings, expected) -> None:
    assert model.spotify_features(settings) == expected


def test_switching_off_the_playlist_feature_turns_off_every_playlist_action() -> None:
    s = Settings(
        like_destination="both",
        like_playlist="Mine",
        archive_enabled=True,
        archive_playlist="Weekly",
        best_enabled=True,
        best_playlist="Best",
        storage_backend="sheets",
        follow_enabled=True,
    )

    off = model.switch_off(s, ("playlists",))

    assert off == replace(
        s, like_destination="native", archive_enabled=False, best_enabled=False
    )


def test_switching_off_follow_artist_touches_nothing_else() -> None:
    off = model.switch_off(FOLLOW_ON, ("follow_artist",))
    assert off == replace(FOLLOW_ON, follow_enabled=False)


# ── Is a re-authorization needed? ─────────────────────────────────────


def test_a_like_only_sign_in_needs_a_grant_for_follow_artist(tmp_paths) -> None:
    _sign_in(LIKE_ONLY)
    assert services.spotify_grant_needed(FOLLOW_ON) == ("follow_artist",)


def test_a_sign_in_from_before_322_needs_no_grant(tmp_paths) -> None:
    _sign_in(None)
    assert services.spotify_grant_needed(FOLLOW_ON) == ()


def test_youtube_music_needs_no_spotify_grant(tmp_paths) -> None:
    _sign_in(LIKE_ONLY)
    assert services.spotify_grant_needed(replace(FOLLOW_ON, provider="ytmusic")) == ()


# ── Save with a grant ─────────────────────────────────────────────────


def _recorder() -> tuple[list[Settings], callable]:
    saved: list[Settings] = []
    return saved, saved.append


def test_a_granted_feature_is_saved_off_first_then_on(tmp_paths, monkeypatch) -> None:
    _sign_in(LIKE_ONLY)
    asked = _fake_spotify(monkeypatch)
    wanted = replace(FOLLOW_ON, hotkey="ctrl+alt+l")
    saved, save = _recorder()

    final, message = services.save_with_spotify_grant(wanted, save)

    assert asked == [frozenset({"follow_artist"})]
    # Held off while the consent page is open; the other change is kept.
    assert saved == [replace(wanted, follow_enabled=False), wanted]
    assert final == wanted and message is None


def test_the_grant_asks_again_for_what_is_already_granted(tmp_paths, monkeypatch) -> None:
    """The new sign-in replaces the old one and holds only what it asked for,
    so it asks for every feature that is on, not just the missing one."""
    _sign_in(WITH_PLAYLISTS)
    asked = _fake_spotify(monkeypatch)
    wanted = replace(FOLLOW_ON, archive_enabled=True, archive_playlist="Weekly")
    saved, save = _recorder()

    final, message = services.save_with_spotify_grant(wanted, save)

    assert asked == [frozenset({"playlists", "follow_artist"})]
    assert saved == [replace(wanted, follow_enabled=False), wanted]
    assert message is None


def test_declining_leaves_the_feature_off_and_says_why(tmp_paths, monkeypatch) -> None:
    _sign_in(LIKE_ONLY)
    _fake_spotify(monkeypatch, declines="Spotify sign-in was declined (access_denied)")
    saved, save = _recorder()

    final, message = services.save_with_spotify_grant(FOLLOW_ON, save)

    assert saved == [replace(FOLLOW_ON, follow_enabled=False)]
    assert final == replace(FOLLOW_ON, follow_enabled=False)
    assert message == (
        "Follow artist stays off: Spotify did not grant the permission it needs "
        "(user-follow-modify user-follow-read) — Spotify sign-in was declined "
        "(access_denied). Switch it on again to retry."
    )


def test_a_sign_in_that_comes_back_without_the_scope_leaves_it_off(
    tmp_paths, monkeypatch
) -> None:
    _sign_in(LIKE_ONLY)
    _fake_spotify(monkeypatch, grants=LIKE_ONLY)
    saved, save = _recorder()

    final, message = services.save_with_spotify_grant(FOLLOW_ON, save)

    assert saved == [replace(FOLLOW_ON, follow_enabled=False)]
    assert final.follow_enabled is False
    assert message is not None and message.startswith("Follow artist stays off:")


def test_nothing_missing_saves_once_and_opens_no_consent_page(tmp_paths, monkeypatch) -> None:
    _sign_in(WITH_FOLLOW)
    asked = _fake_spotify(monkeypatch)
    saved, save = _recorder()

    final, message = services.save_with_spotify_grant(FOLLOW_ON, save)

    assert asked == [] and saved == [FOLLOW_ON]
    assert final == FOLLOW_ON and message is None


def test_connect_asks_for_the_features_the_window_shows(tmp_paths, monkeypatch) -> None:
    asked = _fake_spotify(monkeypatch)

    services.connect_spotify(" cid ", features={"playlists"})

    assert asked == [frozenset({"playlists"})]


# ── A grant is a Spotify sign-in: the terms gate holds it (#324) ──────


def test_a_grant_before_the_terms_are_accepted_opens_no_consent_page(
    tmp_paths, monkeypatch
) -> None:
    """A sign-in from before #324 switching a feature on: the feature stays
    off and Spotify is not asked, until the terms are accepted."""
    _without_terms()
    _sign_in(LIKE_ONLY)
    asked = _fake_spotify(monkeypatch)
    saved, save = _recorder()

    final, message = services.save_with_spotify_grant(FOLLOW_ON, save)

    assert asked == []
    assert saved == [replace(FOLLOW_ON, follow_enabled=False)]
    assert final == replace(FOLLOW_ON, follow_enabled=False)
    assert message == (
        "Follow artist stays off: switching it on needs a new Spotify sign-in, and "
        "the Terms of Service have to be accepted first. Tick “I have read and "
        "accept the Terms of Service” under Spotify, then save again."
    )
    assert "terms" not in _common.load_config()


def test_a_ticked_terms_box_lets_the_grant_through_and_records_the_acceptance(
    tmp_paths, monkeypatch
) -> None:
    _without_terms()
    _sign_in(LIKE_ONLY)
    on_disk_at_authorize: list[dict] = []
    asked = _fake_spotify(monkeypatch)
    real = SpotifyMusicProvider.authorize

    def recording(self, features=()) -> None:
        on_disk_at_authorize.append(_common.load_config())
        real(self, features)

    monkeypatch.setattr(SpotifyMusicProvider, "authorize", recording)
    saved, save = _recorder()

    final, message = services.save_with_spotify_grant(FOLLOW_ON, save, accept_terms=True)

    assert asked == [frozenset({"follow_artist"})]
    assert final == FOLLOW_ON and message is None
    # Recorded before the browser opened, as Connect does.
    assert on_disk_at_authorize[0]["terms"]["accepted_version"] == _common.TERMS_VERSION


def test_an_older_terms_version_holds_the_grant_too(tmp_paths, monkeypatch) -> None:
    _common.save_config({"terms": {"accepted_version": "2020-01-01"}})
    _sign_in(LIKE_ONLY)
    asked = _fake_spotify(monkeypatch)
    saved, save = _recorder()

    final, message = services.save_with_spotify_grant(FOLLOW_ON, save)

    assert asked == [] and final.follow_enabled is False
    assert message is not None and "Terms of Service" in message


# ── --setup ───────────────────────────────────────────────────────────


def _answers(monkeypatch, answers: list[str]) -> None:
    queue = list(answers)

    def _input(prompt: str = "") -> str:
        if not queue:
            raise AssertionError(f"wizard asked for more input than scripted: {prompt!r}")
        return queue.pop(0)

    monkeypatch.setattr("builtins.input", _input)
    monkeypatch.setattr(_common.sys, "platform", "darwin")


SETUP_TO_A_PLAYLIST = [
    "",          # music service: spotify
    "cid",       # Spotify Client ID
    "playlist",  # like destination
    "Mine",      # playlist name
    "none",      # storage
    "",          # archive: skip
    "",          # undo hotkey: default
]


def test_setup_re_authorizes_at_the_end_for_a_feature_it_switched_on(
    tmp_paths, monkeypatch, capsys
) -> None:
    _sign_in(LIKE_ONLY)
    asked = _fake_spotify(monkeypatch)
    _answers(monkeypatch, SETUP_TO_A_PLAYLIST)

    assert _setup.do_setup() == 0

    assert asked == [frozenset({"playlists"})]
    assert _common.load_config()["like"] == {"destination": "playlist", "playlist_name": "Mine"}
    assert "Playlist actions needs a Spotify permission" in capsys.readouterr().out


def test_setup_turns_the_feature_back_off_when_spotify_declines(
    tmp_paths, monkeypatch, capsys
) -> None:
    _sign_in(LIKE_ONLY)
    _fake_spotify(monkeypatch, declines="Spotify sign-in was declined (access_denied)")
    _answers(monkeypatch, SETUP_TO_A_PLAYLIST)

    assert _setup.do_setup() == 0

    assert _common.load_config()["like"]["destination"] == "native"
    assert "Playlist actions stays off" in capsys.readouterr().out


def test_setup_first_sign_in_asks_for_what_the_config_already_switches_on(
    tmp_paths, monkeypatch
) -> None:
    _common.save_config(
        {
            "spotify": {"client_id": "cid"},
            "like": {"destination": "playlist", "playlist_name": "Mine"},
            "terms": {"accepted_version": _common.TERMS_VERSION},
        }
    )
    asked = _fake_spotify(monkeypatch)
    _answers(monkeypatch, ["", "", "", "", "none", "", ""])

    assert _setup.do_setup() == 0

    # One sign-in, already covering the playlist the config likes into.
    assert asked == [frozenset({"playlists"})]


def test_setup_asks_the_terms_before_a_grant_when_they_were_never_accepted(
    tmp_paths, monkeypatch
) -> None:
    """Tokens from before #324 skip the first sign-in, so the terms come up
    at the grant, once; the terms already accepted are not asked again (the
    scripted answers in the tests above have no terms answer)."""
    _without_terms()
    _sign_in(LIKE_ONLY)
    asked = _fake_spotify(monkeypatch)
    _answers(monkeypatch, [*SETUP_TO_A_PLAYLIST, "y"])

    assert _setup.do_setup() == 0

    assert asked == [frozenset({"playlists"})]
    cfg = _common.load_config()
    assert cfg["terms"]["accepted_version"] == _common.TERMS_VERSION
    assert cfg["like"] == {"destination": "playlist", "playlist_name": "Mine"}


def test_setup_declining_the_terms_at_the_grant_keeps_the_feature_off(
    tmp_paths, monkeypatch, capsys
) -> None:
    _without_terms()
    _sign_in(LIKE_ONLY)
    asked = _fake_spotify(monkeypatch)
    _answers(monkeypatch, [*SETUP_TO_A_PLAYLIST, "n"])

    assert _setup.do_setup() == 0

    assert asked == []
    cfg = _common.load_config()
    assert cfg["like"]["destination"] == "native"
    assert "terms" not in cfg
    assert "Playlist actions stays off: switching it on needs" in capsys.readouterr().out
