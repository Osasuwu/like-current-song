"""Counter rows expire 180 days after their last like (#321).

The Spotify Developer Terms in force from 2027-01-07 allow ids to be kept
only while the app needs them. The owner fixed 180 days on #321. An expired
row is cleared up to its timestamp (a tombstone), never deleted: other
devices hold rows by number (#278 S4).

The sheet is the contract simulator from ``test_storage_contract``, so the
tombstone is checked as the Sheets API would read it back.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass

import pytest

from like_spotify.core.errors import TransientError
from like_spotify.core.types import CurrentTrack
from like_spotify.extensions.google_sheets_storage import GoogleSheetsStorage
from tests.test_storage_contract import FakeResponse, SheetsSim


def _at(stamp: str) -> float:
    """Unix seconds of a `YYYY-MM-DD` day at midnight UTC."""
    year, month, day = (int(part) for part in stamp.split("-"))
    return float(calendar.timegm((year, month, day, 0, 0, 0)))


TODAY = "2026-12-13"
# 179 and 181 days before TODAY, counted by hand: Jun 17 + 13 + 31 + 31 + 30
# + 31 + 30 + 13 days = Dec 13.
KEPT = "2026-06-17T00:00:00Z"
EXPIRED = "2026-06-15T00:00:00Z"
RECENT = "2026-12-01T00:00:00Z"


@dataclass
class Clock:
    now: float

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def sim(monkeypatch) -> SheetsSim:
    sim = SheetsSim()
    prefix = "like_spotify.extensions.google_sheets_storage.requests"
    monkeypatch.setattr(f"{prefix}.get", sim.handle_get)
    monkeypatch.setattr(f"{prefix}.post", sim.handle_post)
    monkeypatch.setattr(f"{prefix}.put", sim.handle_put)
    return sim


@pytest.fixture
def clock() -> Clock:
    return Clock(_at(TODAY))


@pytest.fixture
def notices() -> list[str]:
    return []


@pytest.fixture
def storage(sim: SheetsSim, clock: Clock, notices: list[str]) -> GoogleSheetsStorage:
    return GoogleSheetsStorage(
        spreadsheet_id="s",
        token_provider=lambda: "tok",
        clock=clock,
        notice=notices.append,
    )


def _track(track_id: str) -> CurrentTrack:
    return CurrentTrack(
        provider="spotify", provider_track_id=track_id, title="t", artists=("a",)
    )


def _likes(sim: SheetsSim) -> list[list]:
    return sim.sheets["Likes"][1:]


def _artists(sim: SheetsSim) -> list[list]:
    return sim.sheets["ArtistTracks"][1:]


# ── Likes ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_row_past_180_days_is_cleared_to_its_timestamp_and_one_inside_is_kept(
    sim: SheetsSim, storage: GoogleSheetsStorage
) -> None:
    _likes(sim)  # header present
    sim.sheets["Likes"] += [
        ["user-1", "trk-expired", 7, "FALSE", EXPIRED],
        ["user-1", "trk-kept", 4, "FALSE", KEPT],
    ]

    assert await storage.get_count("user-1", _track("trk-kept")) == 4

    assert _likes(sim) == [
        ["", "", "", "", EXPIRED],
        ["user-1", "trk-kept", 4, "FALSE", KEPT],
    ]
    assert await storage.get_count("user-1", _track("trk-expired")) == 0


@pytest.mark.asyncio
async def test_a_like_of_an_expired_track_starts_a_new_count_at_one(
    sim: SheetsSim, storage: GoogleSheetsStorage
) -> None:
    sim.sheets["Likes"].append(["user-1", "trk-a", 7, "TRUE", EXPIRED])

    assert await storage.increment("user-1", _track("trk-a")) == 1

    assert _likes(sim) == [
        ["", "", "", "", EXPIRED],
        ["user-1", "trk-a", 1, "FALSE", "2026-12-13T00:00:00Z"],
    ]


@pytest.mark.asyncio
async def test_tombstones_are_neither_counted_nor_reported_as_duplicates(
    sim: SheetsSim, storage: GoogleSheetsStorage, notices: list[str]
) -> None:
    sim.sheets["Likes"] += [
        ["", "", "", "", EXPIRED],
        ["", "", "", "", EXPIRED],
        ["user-1", "trk-a", 2, "FALSE", RECENT],
    ]

    assert await storage.increment("user-1", _track("trk-a")) == 3

    assert notices == []
    assert sim.sheets["Likes"][3][2] == 3


@pytest.mark.asyncio
async def test_a_row_with_an_unreadable_timestamp_is_kept(
    sim: SheetsSim, storage: GoogleSheetsStorage
) -> None:
    sim.sheets["Likes"].append(["user-1", "trk-a", 5, "FALSE", "last spring"])

    assert await storage.get_count("user-1", _track("trk-a")) == 5
    assert _likes(sim) == [["user-1", "trk-a", 5, "FALSE", "last spring"]]


@pytest.mark.asyncio
async def test_a_cached_row_that_expired_meanwhile_is_reread_not_written_into(
    sim: SheetsSim, storage: GoogleSheetsStorage, clock: Clock
) -> None:
    # Loaded while fresh; months later the phone has tombstoned it.
    sim.sheets["Likes"].append(["user-1", "trk-a", 3, "FALSE", RECENT])
    assert await storage.get_count("user-1", _track("trk-a")) == 3
    clock.now = _at("2027-06-10")
    sim.sheets["Likes"][1] = ["", "", "", "", RECENT]

    assert await storage.increment("user-1", _track("trk-a")) == 1

    assert _likes(sim) == [
        ["", "", "", "", RECENT],
        ["user-1", "trk-a", 1, "FALSE", "2027-06-10T00:00:00Z"],
    ]


@pytest.mark.asyncio
async def test_a_clear_that_fails_fails_the_press_instead_of_counting_the_expired_row(
    sim: SheetsSim, storage: GoogleSheetsStorage, monkeypatch
) -> None:
    sim.sheets["Likes"].append(["user-1", "trk-a", 7, "FALSE", EXPIRED])
    handle_post = sim.handle_post

    def refuse_batch_clear(url: str, **kw) -> FakeResponse:
        if url.endswith("values:batchClear"):
            return FakeResponse(status_code=503)
        return handle_post(url, **kw)

    monkeypatch.setattr(
        "like_spotify.extensions.google_sheets_storage.requests.post",
        refuse_batch_clear,
    )

    with pytest.raises(TransientError, match="batchClear 5xx: 503"):
        await storage.increment("user-1", _track("trk-a"))
    assert _likes(sim) == [["user-1", "trk-a", 7, "FALSE", EXPIRED]]


# ── ArtistTracks ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_expired_artist_track_is_cleared_and_drops_out_of_the_count(
    sim: SheetsSim, storage: GoogleSheetsStorage
) -> None:
    sim.sheets["ArtistTracks"] += [
        ["user-1", "art-1", "trk-old", EXPIRED],
        ["user-1", "art-1", "trk-kept", KEPT],
    ]

    count = await storage.record_artist_track("user-1", "art-1", "trk-new")

    assert count == 2  # trk-kept and trk-new; trk-old is gone
    assert _artists(sim) == [
        ["", "", "", EXPIRED],
        ["user-1", "art-1", "trk-kept", KEPT],
        ["user-1", "art-1", "trk-new", "2026-12-13T00:00:00Z"],
    ]


@pytest.mark.asyncio
async def test_a_track_whose_artist_record_expired_is_counted_again(
    sim: SheetsSim, storage: GoogleSheetsStorage
) -> None:
    sim.sheets["ArtistTracks"].append(["user-1", "art-1", "trk-a", EXPIRED])

    assert await storage.record_artist_track("user-1", "art-1", "trk-a") == 1

    assert _artists(sim)[-1] == ["user-1", "art-1", "trk-a", "2026-12-13T00:00:00Z"]


@pytest.mark.asyncio
async def test_a_cached_artist_track_that_expired_meanwhile_leaves_the_count(
    sim: SheetsSim, storage: GoogleSheetsStorage, clock: Clock
) -> None:
    sim.sheets["ArtistTracks"].append(["user-1", "art-1", "trk-a", RECENT])
    assert await storage.record_artist_track("user-1", "art-1", "trk-b") == 2
    clock.now = _at("2027-06-10")

    # trk-a (Dec 1) is past retention now; trk-b (Dec 13) is not.
    assert await storage.record_artist_track("user-1", "art-1", "trk-c") == 2

    assert _artists(sim)[0] == ["", "", "", RECENT]
