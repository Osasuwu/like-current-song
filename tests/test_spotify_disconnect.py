"""Disconnecting Spotify on the desktop deletes the user's Spotify data (#323).

Spotify Developer Terms V.8 (in force from 2027-01-07): on a disconnect the
app deletes the user's Spotify personal data within 5 days and stops asking
for it. That reaches the user's own counter sheet too. The desktop mirrors
the Android half (#334): every local file holding a Spotify id goes at
once, YouTube Music's records stay, and the user's sheet rows on both tabs
are cleared up to their timestamp (the #321 tombstone) as soon as the sheet
answers; until then a pending entry is kept and retried.

All ids here are synthetic.
"""

from __future__ import annotations

import asyncio
import calendar
import json
import time

import pytest

from like_spotify.core.errors import AuthError, TransientError
from like_spotify.core.types import CurrentTrack
from like_spotify.extensions.google_sheets_storage import GoogleSheetsStorage
from like_spotify.extensions.spotify import SpotifyMusicProvider
from like_spotify.hosts import _common, _spotify_data, _stub
from tests.test_storage_contract import FakeResponse, SheetsSim


def _at(stamp: str) -> float:
    return float(calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")))


BEFORE = "2026-12-10T08:00:00Z"
DISCONNECT = "2026-12-14T09:00:00Z"
AFTER = "2026-12-14T10:00:00Z"


@pytest.fixture
def sim(monkeypatch) -> SheetsSim:
    sim = SheetsSim()
    sim.calls = []
    prefix = "like_spotify.extensions.google_sheets_storage.requests"

    def get(url, **kw):
        sim.calls.append(("GET", url))
        return sim.handle_get(url, **kw)

    def post(url, **kw):
        sim.calls.append(("POST", url, kw.get("json")))
        return sim.handle_post(url, **kw)

    monkeypatch.setattr(f"{prefix}.get", get)
    monkeypatch.setattr(f"{prefix}.post", post)
    monkeypatch.setattr(f"{prefix}.put", sim.handle_put)
    return sim


def _storage() -> GoogleSheetsStorage:
    # The clock sits just after the disconnect, so no seeded row is past the
    # 180-day retention and nothing here is cleared for that reason.
    return GoogleSheetsStorage(
        spreadsheet_id="sheet-1", token_provider=lambda: "tok", clock=lambda: _at(AFTER)
    )


def _seed(sim: SheetsSim) -> None:
    sim.sheets["Likes"] += [
        ["user-a", "trk-1", "3", "FALSE", BEFORE],  # row 2: cleared
        ["user-b", "trk-1", "5", "FALSE", BEFORE],  # row 3: someone else's
        ["user-a", "trk-2", "1", "FALSE", AFTER],  # row 4: liked after the disconnect
        ["user-a", "trk-3", "2", "TRUE", "typed by hand"],  # row 5: undatable, cleared
        ["user-a", "trk-4", "1", "FALSE", DISCONNECT],  # row 6: the same second, cleared
    ]
    sim.sheets["ArtistTracks"] += [
        ["user-b", "art-1", "trk-1", BEFORE],  # row 2: someone else's
        ["user-a", "art-1", "trk-1", BEFORE],  # row 3: cleared
        ["user-a", "art-2", "trk-2", AFTER],  # row 4: after the disconnect
    ]


# ── GoogleSheetsStorage.forget_user ────────────────────────────────────


def test_forget_user_tombstones_the_users_rows_on_both_tabs_up_to_the_disconnect(sim) -> None:
    _seed(sim)

    cleared = _storage().forget_user("user-a", before=_at(DISCONNECT))

    assert cleared == 4
    assert sim.sheets["Likes"][1:] == [
        ["", "", "", "", BEFORE],
        ["user-b", "trk-1", "5", "FALSE", BEFORE],
        ["user-a", "trk-2", "1", "FALSE", AFTER],
        ["", "", "", "", "typed by hand"],
        ["", "", "", "", DISCONNECT],
    ]
    assert sim.sheets["ArtistTracks"][1:] == [
        ["user-b", "art-1", "trk-1", BEFORE],
        ["", "", "", BEFORE],
        ["user-a", "art-2", "trk-2", AFTER],
    ]
    writes = [c for c in sim.calls if c[0] == "POST"]
    assert writes == [
        (
            "POST",
            "https://sheets.googleapis.com/v4/spreadsheets/sheet-1/values:batchClear",
            {"ranges": ["Likes!A2:D2", "Likes!A5:D5", "Likes!A6:D6", "ArtistTracks!A3:C3"]},
        )
    ]


def test_forget_user_drops_what_the_storage_had_cached_about_the_sheet(sim) -> None:
    _seed(sim)
    storage = _storage()
    track = CurrentTrack(provider="spotify", provider_track_id="trk-1", title="t", artists=("a",))
    assert asyncio.run(storage.get_count("user-a", track)) == 3  # cached from here on
    assert asyncio.run(storage.record_artist_track("user-a", "art-1", "trk-1")) == 1

    storage.forget_user("user-a", before=_at(DISCONNECT))

    assert asyncio.run(storage.get_count("user-a", track)) == 0
    assert asyncio.run(storage.record_artist_track("user-a", "art-9", "trk-9")) == 1
    assert asyncio.run(storage.record_artist_track("user-a", "art-1", "trk-5")) == 1


def test_forget_user_with_no_artist_tab_still_clears_the_likes_tab(sim) -> None:
    del sim.sheets["ArtistTracks"]  # the GET answers 400, as for a missing tab
    sim.sheets["Likes"].append(["user-a", "trk-1", "3", "FALSE", BEFORE])

    assert _storage().forget_user("user-a", before=_at(DISCONNECT)) == 1
    assert sim.sheets["Likes"][1] == ["", "", "", "", BEFORE]


def test_forget_user_with_nothing_of_the_user_writes_nothing(sim) -> None:
    sim.sheets["Likes"].append(["user-b", "trk-1", "3", "FALSE", BEFORE])

    assert _storage().forget_user("user-a", before=_at(DISCONNECT)) == 0
    assert [c for c in sim.calls if c[0] == "POST"] == []


def test_forget_user_on_an_unreachable_sheet_raises_and_clears_nothing(sim, monkeypatch) -> None:
    _seed(sim)
    monkeypatch.setattr(
        "like_spotify.extensions.google_sheets_storage.requests.get",
        lambda url, **kw: FakeResponse(status_code=503, text="down"),
    )

    with pytest.raises(TransientError, match="5xx: 503"):
        _storage().forget_user("user-a", before=_at(DISCONNECT))
    assert sim.sheets["Likes"][1] == ["user-a", "trk-1", "3", "FALSE", BEFORE]


# ── The host's disconnect: local files ─────────────────────────────────


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Every path the disconnect reads or writes, inside tmp_path."""
    for attr, name in (
        ("CONFIG_FILE", "config.json"),
        ("SPOTIFY_TOKEN_FILE", "spotify_token.json"),
        ("GOOGLE_TOKEN_FILE", "google_token.json"),
        ("YOUTUBE_TOKEN_FILE", "youtube_token.json"),
        ("LIKE_COOLDOWN_FILE", "like_cooldown.json"),
        ("FOLLOWED_ARTISTS_FILE", "followed_artists.json"),
        ("PROMOTED_TRACKS_FILE", "promoted_tracks.json"),
    ):
        monkeypatch.setattr(_common, attr, tmp_path / name)
    return tmp_path


class _FakeSpotify:
    def __init__(self, uid: str | None) -> None:
        self._uid = uid

    async def user_id(self) -> str:
        if self._uid is None:
            raise TransientError("offline")
        # As the real provider: no tokens on disk, no answer from Spotify.
        if not _common.SPOTIFY_TOKEN_FILE.exists():
            raise AuthError("disconnected")
        return self._uid


def _write(path, data) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def _seed_home(home, monkeypatch, *, uid: str | None = "user-a", sheet: bool = True) -> None:
    cfg = {"spotify": {"client_id": "cid-1"}, "storage": {"backend": "sheets"}}
    if sheet:
        cfg["sheets"] = {"spreadsheet_id": "sheet-1"}
    _write(home / "config.json", cfg)
    _write(home / "spotify_token.json", {"access_token": "at", "refresh_token": "rt"})
    _write(home / "google_token.json", {"refresh_token": "g-rt"})
    _write(home / "youtube_token.json", {"refresh_token": "y-rt"})
    _write(home / "like_cooldown.json", {"trk-1": 1.0})
    _write(home / "followed_artists.json", ["spotify:art-1", "ytmusic:chan-1"])
    _write(home / "promoted_tracks.json", ["spotify:trk-1", "ytmusic:vid-1"])
    (home / "startup.log").write_text("warning: track trk-1 on two rows\n", encoding="utf-8")
    monkeypatch.setattr(_common, "make_provider", lambda client_id: _FakeSpotify(uid))
    monkeypatch.setattr(_spotify_data, "_storage_for", lambda sid: _storage())


def test_disconnect_deletes_every_local_spotify_record_and_keeps_the_rest(
    home, sim, monkeypatch
) -> None:
    _seed_home(home, monkeypatch)

    _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))

    assert not (home / "spotify_token.json").exists()
    assert not (home / "like_cooldown.json").exists()
    assert json.loads((home / "followed_artists.json").read_text()) == ["ytmusic:chan-1"]
    assert json.loads((home / "promoted_tracks.json").read_text()) == ["ytmusic:vid-1"]
    assert (home / "startup.log").read_text() == ""
    # Not Spotify's: the Google counter, YouTube Music and the config stay.
    assert json.loads((home / "google_token.json").read_text()) == {"refresh_token": "g-rt"}
    assert json.loads((home / "youtube_token.json").read_text()) == {"refresh_token": "y-rt"}
    assert json.loads((home / "config.json").read_text())["spotify"] == {"client_id": "cid-1"}


def test_a_record_file_left_with_only_spotify_entries_is_removed(home, sim, monkeypatch) -> None:
    _seed_home(home, monkeypatch)
    _write(home / "followed_artists.json", ["spotify:art-1"])
    (home / "promoted_tracks.json").write_text("not json", encoding="utf-8")

    _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))

    assert not (home / "followed_artists.json").exists()
    assert not (home / "promoted_tracks.json").exists()


# ── The host's disconnect: the sheet ───────────────────────────────────


def test_disconnect_with_a_reachable_sheet_clears_the_rows_and_leaves_nothing_pending(
    home, sim, monkeypatch
) -> None:
    _seed_home(home, monkeypatch)
    _seed(sim)

    report = _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))

    assert report.sheet == _spotify_data.CLEARED
    assert sim.sheets["Likes"][1] == ["", "", "", "", BEFORE]
    assert _spotify_data.pending_deletions() == []
    assert not (home / _spotify_data.PENDING_FILE_NAME).exists()


def test_an_unreachable_sheet_leaves_the_deletion_pending_until_a_retry_succeeds(
    home, sim, monkeypatch
) -> None:
    _seed_home(home, monkeypatch)
    _seed(sim)
    prefix = "like_spotify.extensions.google_sheets_storage.requests"
    reachable_get = sim.handle_get
    monkeypatch.setattr(f"{prefix}.get", lambda url, **kw: FakeResponse(503, text="down"))

    report = _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))

    assert report.sheet == _spotify_data.PENDING
    assert _spotify_data.pending_deletions() == [
        {"user_id": "user-a", "spreadsheet_id": "sheet-1", "disconnected_at": _at(DISCONNECT)}
    ]
    assert not (home / "spotify_token.json").exists()  # the local part did not wait
    assert _spotify_data.retry_pending() is False  # still down

    monkeypatch.setattr(f"{prefix}.get", reachable_get)
    assert _spotify_data.retry_pending() is True

    assert _spotify_data.pending_deletions() == []
    assert sim.sheets["Likes"][1] == ["", "", "", "", BEFORE]
    assert sim.sheets["Likes"][3] == ["user-a", "trk-2", "1", "FALSE", AFTER]


def test_an_unknown_user_id_still_deletes_locally_and_queues_nothing(
    home, sim, monkeypatch
) -> None:
    _seed_home(home, monkeypatch, uid=None)
    _seed(sim)

    report = _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))

    assert report.sheet == _spotify_data.UNKNOWN_USER
    assert not (home / "spotify_token.json").exists()
    assert _spotify_data.pending_deletions() == []
    assert sim.sheets["Likes"][1] == ["user-a", "trk-1", "3", "FALSE", BEFORE]


def test_without_a_counter_sheet_nothing_is_queued(home, sim, monkeypatch) -> None:
    _seed_home(home, monkeypatch, sheet=False)

    report = _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))

    assert report.sheet == _spotify_data.NO_SHEET
    assert _spotify_data.pending_deletions() == []


def test_a_second_account_queues_behind_the_first(home, sim, monkeypatch) -> None:
    _seed_home(home, monkeypatch)
    prefix = "like_spotify.extensions.google_sheets_storage.requests"
    monkeypatch.setattr(f"{prefix}.get", lambda url, **kw: FakeResponse(503, text="down"))
    _spotify_data.disconnect_spotify(clock=lambda: _at(BEFORE))
    _seed_home(home, monkeypatch, uid="user-c")

    _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))

    assert [p["user_id"] for p in _spotify_data.pending_deletions()] == ["user-a", "user-c"]


def test_a_deletion_queued_by_another_process_during_a_retry_stays_pending(
    home, monkeypatch
) -> None:
    # The tray retries while the Settings window queues a new disconnect.
    first = {"user_id": "user-a", "spreadsheet_id": "sheet-1", "disconnected_at": 1.0}
    second = {"user_id": "user-c", "spreadsheet_id": "sheet-1", "disconnected_at": 2.0}
    _write(home / _spotify_data.PENDING_FILE_NAME, [first])

    class _Sheet:
        def forget_user(self, user_id: str, *, before: float) -> int:
            _write(home / _spotify_data.PENDING_FILE_NAME, [first, second])
            return 1

    monkeypatch.setattr(_spotify_data, "_storage_for", lambda sid: _Sheet())

    assert _spotify_data.retry_pending() is True  # all it was asked to do went through
    assert _spotify_data.pending_deletions() == [second]


# ── CLI ────────────────────────────────────────────────────────────────


def test_cli_subcommand_disconnects_and_its_exit_code_says_whether_anything_is_left(
    home, sim, monkeypatch, capsys
) -> None:
    _seed_home(home, monkeypatch)
    prefix = "like_spotify.extensions.google_sheets_storage.requests"
    reachable_get = sim.handle_get
    monkeypatch.setattr(f"{prefix}.get", lambda url, **kw: FakeResponse(503, text="down"))

    assert _stub.main(["disconnect-spotify"]) == 1
    assert not (home / "spotify_token.json").exists()
    assert "pending" in capsys.readouterr().out

    # Run again once the sheet answers: the pending deletion goes through.
    monkeypatch.setattr(f"{prefix}.get", reachable_get)
    assert _stub.main(["disconnect-spotify"]) == 0
    assert _spotify_data.pending_deletions() == []


# ── The running tray ───────────────────────────────────────────────────


def test_housekeeping_retries_at_once_then_at_most_every_interval() -> None:
    from like_spotify.hosts import _housekeeping

    now = [0.0]
    retries: list[float] = []
    hk = _housekeeping.Housekeeping(
        retry=lambda: retries.append(now[0]) or True,
        token_present=lambda: False,
        clock=lambda: now[0],
        retry_every=3600.0,
    )

    for t in (0.0, 30.0, 3599.0, 3600.0, 3700.0, 7200.0):
        now[0] = t
        hk.tick()

    assert retries == [0.0, 3600.0, 7200.0]
    assert _housekeeping.RETRY_EVERY_S <= 24 * 60 * 60  # "at least daily" (#323)


def test_housekeeping_reports_a_vanished_spotify_token_once() -> None:
    from like_spotify.hosts import _housekeeping

    present = [True]
    fired: list[int] = []
    hk = _housekeeping.Housekeeping(
        retry=lambda: True, token_present=lambda: present[0], clock=lambda: 0.0
    )
    hk.on_spotify_disconnected = lambda: fired.append(1)

    hk.tick()
    assert fired == []
    present[0] = False
    hk.tick()
    hk.tick()

    assert fired == [1]


def test_housekeeping_does_not_report_a_token_that_was_never_there() -> None:
    from like_spotify.hosts import _housekeeping

    fired: list[int] = []
    hk = _housekeeping.Housekeeping(
        retry=lambda: True, token_present=lambda: False, clock=lambda: 0.0
    )
    hk.on_spotify_disconnected = lambda: fired.append(1)

    hk.tick()
    hk.tick()

    assert fired == []


# ── The Spotify provider stops at once ─────────────────────────────────


def test_a_provider_whose_token_file_was_deleted_stops_calling_spotify(tmp_path, monkeypatch) -> None:
    token_path = tmp_path / "spotify_token.json"
    _write(token_path, {"access_token": "at", "refresh_token": "rt", "expires_at": 0})
    provider = SpotifyMusicProvider(client_id="cid", token_path=token_path)
    calls: list[str] = []
    monkeypatch.setattr(
        "like_spotify.extensions.spotify.requests.post",
        lambda url, **kw: calls.append(url) or FakeResponse(200, json_body={"access_token": "n", "expires_in": 3600}),
    )
    monkeypatch.setattr(
        "like_spotify.extensions.spotify.requests.get",
        lambda url, **kw: calls.append(url) or FakeResponse(200, json_body={"id": "user-a"}),
    )
    token_path.unlink()  # disconnected by another process (CLI or Settings)

    with pytest.raises(AuthError, match="disconnected"):
        asyncio.run(provider.user_id())

    assert calls == []  # no refresh, so no request at all
    assert not token_path.exists()  # and the deleted tokens are not written back


def test_a_refresh_under_way_when_the_tokens_are_deleted_does_not_write_them_back(
    tmp_path, monkeypatch
) -> None:
    token_path = tmp_path / "spotify_token.json"
    _write(token_path, {"access_token": "at", "refresh_token": "rt", "expires_at": 0})
    provider = SpotifyMusicProvider(client_id="cid", token_path=token_path)

    def post(url, **kw):
        token_path.unlink()  # the disconnect lands while the refresh is on the wire
        return FakeResponse(200, json_body={"access_token": "new-at", "expires_in": 3600})

    monkeypatch.setattr("like_spotify.extensions.spotify.requests.post", post)
    monkeypatch.setattr(
        "like_spotify.extensions.spotify.requests.get",
        lambda url, **kw: FakeResponse(200, json_body={"id": "user-a"}),
    )

    with pytest.raises(AuthError, match="disconnected"):
        asyncio.run(provider.user_id())

    assert not token_path.exists()


def test_the_provider_still_knows_whose_data_it_served_after_the_disconnect(
    tmp_path, monkeypatch
) -> None:
    token_path = tmp_path / "spotify_token.json"
    _write(token_path, {"access_token": "at", "refresh_token": "rt", "expires_at": time.time() + 3600})
    provider = SpotifyMusicProvider(client_id="cid", token_path=token_path)
    monkeypatch.setattr(
        "like_spotify.extensions.spotify.requests.get",
        lambda url, **kw: FakeResponse(200, json_body={"id": "user-a"}),
    )
    assert asyncio.run(provider.user_id()) == "user-a"

    token_path.unlink()
    with pytest.raises(AuthError):
        provider._access_token()

    # Only in memory: what a like still running wrote is owed again by it.
    assert provider.served_user_id == "user-a"


# ── A pending deletion belongs to its sheet ────────────────────────────


def test_a_pending_deletion_goes_to_the_sheet_it_was_owed_on_not_the_one_set_up_now(
    home, monkeypatch
) -> None:
    _write(home / "config.json", {"sheets": {"spreadsheet_id": "sheet-2"}})
    entry = {"user_id": "user-a", "spreadsheet_id": "sheet-1", "disconnected_at": 1.0}
    _write(home / _spotify_data.PENDING_FILE_NAME, [entry])
    asked: list[str] = []

    class _Sheet:
        def forget_user(self, user_id: str, *, before: float) -> int:
            return 1

    monkeypatch.setattr(_spotify_data, "_storage_for", lambda sid: asked.append(sid) or _Sheet())

    assert _spotify_data.retry_pending() is True
    assert asked == ["sheet-1"]


def test_a_sheet_that_is_gone_took_the_rows_with_it_so_nothing_stays_pending(
    home, monkeypatch
) -> None:
    entry = {"user_id": "user-a", "spreadsheet_id": "sheet-1", "disconnected_at": 1.0}
    _write(home / _spotify_data.PENDING_FILE_NAME, [entry])
    monkeypatch.setattr(_spotify_data, "_storage_for", lambda sid: _storage())
    monkeypatch.setattr(
        "like_spotify.extensions.google_sheets_storage.requests.get",
        lambda url, **kw: FakeResponse(404, text="Requested entity was not found."),
    )

    assert _spotify_data.retry_pending() is True
    assert _spotify_data.pending_deletions() == []


def test_storage_says_which_sheet_it_writes_to() -> None:
    assert _storage().spreadsheet_id == "sheet-1"


# ── Work that was running at the disconnect ────────────────────────────


def _in_flight_writes(home, sim) -> None:
    """What a like still running at the disconnect writes after it."""
    _write(home / "like_cooldown.json", {"trk-9": 2.0})
    _write(home / "followed_artists.json", ["spotify:art-9", "ytmusic:chan-1"])
    (home / "startup.log").write_text("warning: track trk-9 on two rows\n", encoding="utf-8")
    sim.sheets["Likes"].append(["user-a", "trk-9", "1", "FALSE", AFTER])


def test_what_a_like_in_flight_wrote_after_the_disconnect_goes_once_it_has_finished(
    home, sim, monkeypatch
) -> None:
    _seed_home(home, monkeypatch)
    _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))
    _in_flight_writes(home, sim)

    _spotify_data.settle_after_disconnect(
        user_id="user-a", spreadsheet_id="sheet-1", clock=lambda: _at(AFTER) + 60
    )

    assert not (home / "like_cooldown.json").exists()
    assert json.loads((home / "followed_artists.json").read_text()) == ["ytmusic:chan-1"]
    assert (home / "startup.log").read_text() == ""
    # Stamped after the disconnect, so the first deletion left it.
    assert sim.sheets["Likes"][-1] == ["", "", "", "", AFTER]
    assert _spotify_data.pending_deletions() == []


def test_a_reconnect_before_the_work_finished_keeps_the_new_session_on_this_computer(
    home, sim, monkeypatch
) -> None:
    _seed_home(home, monkeypatch)
    _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))
    _in_flight_writes(home, sim)
    _write(home / "spotify_token.json", {"access_token": "at-2", "refresh_token": "rt-2"})

    _spotify_data.settle_after_disconnect(
        user_id="user-a", spreadsheet_id="sheet-1", clock=lambda: _at(AFTER) + 60
    )

    assert json.loads((home / "spotify_token.json").read_text())["access_token"] == "at-2"
    assert json.loads((home / "followed_artists.json").read_text()) == ["spotify:art-9", "ytmusic:chan-1"]
    # The rows the old work wrote are still owed: they are stamped before now.
    assert sim.sheets["Likes"][-1] == ["", "", "", "", AFTER]


def test_settling_with_an_unreachable_sheet_leaves_the_rows_pending(home, sim, monkeypatch) -> None:
    _seed_home(home, monkeypatch)
    _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))
    monkeypatch.setattr(
        "like_spotify.extensions.google_sheets_storage.requests.get",
        lambda url, **kw: FakeResponse(503, text="down"),
    )

    _spotify_data.settle_after_disconnect(
        user_id="user-a", spreadsheet_id="sheet-1", clock=lambda: _at(AFTER) + 60
    )

    assert _spotify_data.pending_deletions() == [
        {"user_id": "user-a", "spreadsheet_id": "sheet-1", "disconnected_at": _at(AFTER) + 60}
    ]


def test_settling_without_a_user_id_or_a_sheet_owes_nothing_on_the_sheet(home, sim, monkeypatch) -> None:
    _seed_home(home, monkeypatch)
    _spotify_data.disconnect_spotify(clock=lambda: _at(DISCONNECT))

    _spotify_data.settle_after_disconnect(user_id=None, spreadsheet_id="sheet-1")
    _spotify_data.settle_after_disconnect(user_id="user-a", spreadsheet_id=None)

    assert _spotify_data.pending_deletions() == []


class _InFlightLike:
    """A one-shot like during which Spotify is disconnected, and which then
    still writes its cooldown stamp and its sheet row."""

    def __init__(self, home, sim) -> None:
        self._home = home
        self._sim = sim

    async def run_once(self) -> None:
        (self._home / "spotify_token.json").unlink()
        _in_flight_writes(self._home, self._sim)


class _ServedSpotify:
    served_user_id = "user-a"


def test_a_one_shot_like_that_outlives_a_disconnect_deletes_what_it_wrote(
    home, sim, monkeypatch
) -> None:
    _seed_home(home, monkeypatch)

    _common.run_one_shot(
        _InFlightLike(home, sim), _stub.CliFeedback(), provider=_ServedSpotify(), storage=_storage()
    )

    assert not (home / "like_cooldown.json").exists()
    assert sim.sheets["Likes"][-1] == ["", "", "", "", AFTER]


def test_a_one_shot_like_with_spotify_still_connected_keeps_what_it_wrote(
    home, sim, monkeypatch
) -> None:
    _seed_home(home, monkeypatch)

    class _Like:
        async def run_once(self) -> None:
            _in_flight_writes(home, sim)

    _common.run_one_shot(_Like(), _stub.CliFeedback(), provider=_ServedSpotify(), storage=_storage())

    assert json.loads((home / "like_cooldown.json").read_text()) == {"trk-9": 2.0}
    assert sim.sheets["Likes"][-1] == ["user-a", "trk-9", "1", "FALSE", AFTER]
    assert _spotify_data.pending_deletions() == []


def _running_loop() -> asyncio.AbstractEventLoop:
    import threading

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    return loop


def test_the_tray_waits_for_a_like_in_flight_before_settling() -> None:
    from like_spotify.hosts import _housekeeping

    loop = _running_loop()
    done: list[int] = []

    async def like() -> None:
        await asyncio.sleep(0.2)
        done.append(1)

    asyncio.run_coroutine_threadsafe(like(), loop)
    try:
        assert _housekeeping.wait_for_running_work(loop, timeout=5.0) is True
        assert done == [1]
    finally:
        loop.call_soon_threadsafe(loop.stop)


def test_the_tray_stops_waiting_for_work_that_does_not_end() -> None:
    from like_spotify.hosts import _housekeeping

    loop = _running_loop()

    async def listener() -> None:
        await asyncio.sleep(3600)

    running = asyncio.run_coroutine_threadsafe(listener(), loop)
    try:
        assert _housekeeping.wait_for_running_work(loop, timeout=0.2) is False
    finally:
        running.cancel()
        loop.call_soon_threadsafe(loop.stop)
