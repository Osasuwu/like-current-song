"""Storage contract suite — parametrized across every shipped impl.

Each impl is wired to an in-memory simulator over `requests`; the tests
themselves only see the `Storage` ABC and assert the invariants that
the abstraction promises:

    - increment N times → count goes 1, 2, 3, … N
    - first encounter with `was_already_liked=True` → count 2
    - subsequent presses with True still in effect → +1 each, NOT +2
      (backfill is idempotent — flag only matters on INSERT)
    - increment with False then True → count goes 1, then 2 (the flag is
      ignored after first encounter)
    - get_count for a never-touched key → 0
    - get_count for an existing key → current count
    - undo_increment reverses the latest increment and only that one: an
      undone first increment leaves no trace (the next press backfills
      again), and a second undo reaches no older increment (#270)
    - undo_record_artist_track takes a track back off the artist's record
      only when the record being undone added it, once (#283)

A regression that breaks the contract surfaces here *before* the
impl-specific HTTP-shape tests catch it. Google Sheets is currently the
only shipped backend; the parametrization stays so a second impl joins by
adding one fixture to `storage`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from like_spotify.core.storage import Storage
from like_spotify.core.types import CurrentTrack
from like_spotify.extensions.google_sheets_storage import GoogleSheetsStorage


# ── Fake backends ────────────────────────────────────────────────────────


@dataclass
class FakeResponse:
    status_code: int
    text: str = ""
    json_body: Any = None

    def json(self) -> Any:
        return self.json_body


class SheetsSim:
    def __init__(
        self, sheet: str = "Likes", artist_sheet: str = "ArtistTracks"
    ) -> None:
        self.sheets: dict[str, list[list]] = {
            sheet: [["user_id", "track_id", "count", "backfilled", "updated_at"]],
            artist_sheet: [["user_id", "artist_id", "track_id", "created_at"]],
        }
        self.sheet = sheet
        self.artist_sheet = artist_sheet

    def _sheet_for(self, url: str) -> str:
        """Extract sheet name from `.../values/<sheet>` or `.../values/<sheet>:append`."""
        tail = url.rsplit("/values/", 1)[-1]
        sheet = tail.split(":")[0].split("!")[0]
        return sheet

    def handle_get(self, url: str, **kw) -> FakeResponse:
        sheet = self._sheet_for(url)
        rows = self.sheets.get(sheet)
        if rows is None:
            return FakeResponse(status_code=400, text=f"unknown sheet {sheet}")
        return FakeResponse(status_code=200, json_body={"values": list(rows)})

    def handle_post(self, url: str, **kw) -> FakeResponse:
        if url.endswith("values:batchClear"):
            return self._batch_clear(kw["json"]["ranges"])
        if url.endswith(":clear"):
            return self._clear(url)
        body = kw.get("json", {})
        sheet = self._sheet_for(url)
        rows = self.sheets.setdefault(sheet, [])
        for row in body.get("values", []):
            rows.append(list(row))
        row_index = len(rows)
        return FakeResponse(
            status_code=200,
            json_body={"updates": {"updatedRange": f"{sheet}!A{row_index}:E{row_index}"}},
        )

    def _clear(self, url: str) -> FakeResponse:
        """`values/<sheet>!A5:E5:clear` blanks one row; the row itself stays."""
        tail = url.rsplit("/values/", 1)[-1].removesuffix(":clear")
        sheet, _, a1 = tail.partition("!")
        row_idx = int(a1.split(":")[0].lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        self.sheets[sheet][row_idx - 1] = []
        return FakeResponse(status_code=200, json_body={"clearedRange": tail})

    def _batch_clear(self, ranges: list[str]) -> FakeResponse:
        """`values:batchClear` empties the cells of each `Sheet!A5:D5` range.

        As the real API reads back: a cleared cell before a filled one comes
        back as "", trailing empty cells are dropped, and a row left with
        nothing in it reads as [].
        """
        for a1_range in ranges:
            sheet, _, a1 = a1_range.partition("!")
            first, _, last = a1.partition(":")
            row_idx = int(first.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
            start = ord(first[0]) - ord("A")
            end = ord(last[0]) - ord("A")
            row = list(self.sheets[sheet][row_idx - 1])
            for col in range(start, min(end, len(row) - 1) + 1):
                row[col] = ""
            while row and row[-1] == "":
                row.pop()
            self.sheets[sheet][row_idx - 1] = row
        return FakeResponse(status_code=200, json_body={"clearedRanges": ranges})

    def handle_put(self, url: str, **kw) -> FakeResponse:
        tail = url.rsplit("/values/", 1)[-1]
        sheet, _, a1 = tail.partition("!")
        rows = self.sheets[sheet]
        col_letter = a1.split(":")[0].rstrip("0123456789")
        row_digits = a1.split(":")[0][len(col_letter):]
        row_idx = int(row_digits)
        col = ord(col_letter.upper()) - ord("A")
        new_value = kw["json"]["values"][0][0]
        while len(rows[row_idx - 1]) <= col:
            rows[row_idx - 1].append("")
        rows[row_idx - 1][col] = new_value
        return FakeResponse(status_code=200, json_body={})


# ── Fixtures: each impl wired to its sim ─────────────────────────────────


@pytest.fixture
def sheets_storage(monkeypatch) -> Storage:
    sim = SheetsSim()
    monkeypatch.setattr(
        "like_spotify.extensions.google_sheets_storage.requests.get", sim.handle_get
    )
    monkeypatch.setattr(
        "like_spotify.extensions.google_sheets_storage.requests.post", sim.handle_post
    )
    monkeypatch.setattr(
        "like_spotify.extensions.google_sheets_storage.requests.put", sim.handle_put
    )
    return GoogleSheetsStorage(
        spreadsheet_id="s", token_provider=lambda: "tok"
    )


# Parametrize every contract test across each shipped impl's fixture.
# Using indirect fixture references keeps the test functions readable.
@pytest.fixture(params=["sheets_storage"])
def storage(request) -> Storage:
    return request.getfixturevalue(request.param)


def _track(track_id: str = "abc") -> CurrentTrack:
    return CurrentTrack(
        provider="spotify", provider_track_id=track_id, title="t", artists=("a",)
    )


# ── Contract invariants ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_increment_returns_running_count(storage: Storage) -> None:
    c1 = await storage.increment("user-1", _track("trk-a"))
    c2 = await storage.increment("user-1", _track("trk-a"))
    c3 = await storage.increment("user-1", _track("trk-a"))
    assert (c1, c2, c3) == (1, 2, 3)


@pytest.mark.asyncio
async def test_first_encounter_was_already_liked_returns_two(
    storage: Storage,
) -> None:
    count = await storage.increment(
        "user-1", _track("trk-a"), was_already_liked=True
    )
    assert count == 2


@pytest.mark.asyncio
async def test_subsequent_was_already_liked_still_plus_one(
    storage: Storage,
) -> None:
    """Flag is honoured ONCE on INSERT; later presses are plain +1."""
    a = await storage.increment("user-1", _track("trk-a"), was_already_liked=True)
    b = await storage.increment("user-1", _track("trk-a"), was_already_liked=True)
    c = await storage.increment("user-1", _track("trk-a"), was_already_liked=True)
    assert (a, b, c) == (2, 3, 4)


@pytest.mark.asyncio
async def test_flag_ignored_after_first_encounter_without_it(
    storage: Storage,
) -> None:
    """If first press was False, a later True doesn't retroactively backfill."""
    a = await storage.increment("user-1", _track("trk-a"), was_already_liked=False)
    b = await storage.increment("user-1", _track("trk-a"), was_already_liked=True)
    assert (a, b) == (1, 2)


@pytest.mark.asyncio
async def test_get_count_zero_for_unknown_key(storage: Storage) -> None:
    assert await storage.get_count("user-1", _track("never")) == 0


@pytest.mark.asyncio
async def test_get_count_reflects_running_total(storage: Storage) -> None:
    await storage.increment("user-1", _track("trk-a"))
    await storage.increment("user-1", _track("trk-a"))
    assert await storage.get_count("user-1", _track("trk-a")) == 2


@pytest.mark.asyncio
async def test_record_artist_track_returns_distinct_count(storage: Storage) -> None:
    a = await storage.record_artist_track("u1", "art1", "trk-a")
    b = await storage.record_artist_track("u1", "art1", "trk-b")
    c = await storage.record_artist_track("u1", "art1", "trk-c")
    assert (a, b, c) == (1, 2, 3)


@pytest.mark.asyncio
async def test_record_artist_track_is_idempotent(storage: Storage) -> None:
    """Re-recording the same triple does NOT increment."""
    first = await storage.record_artist_track("u1", "art1", "trk-a")
    second = await storage.record_artist_track("u1", "art1", "trk-a")
    third = await storage.record_artist_track("u1", "art1", "trk-a")
    assert (first, second, third) == (1, 1, 1)


@pytest.mark.asyncio
async def test_record_artist_track_separates_artists(storage: Storage) -> None:
    await storage.record_artist_track("u1", "art1", "trk-a")
    await storage.record_artist_track("u1", "art1", "trk-b")
    other = await storage.record_artist_track("u1", "art2", "trk-a")
    assert other == 1  # different artist starts at 1


@pytest.mark.asyncio
async def test_keys_are_independent(storage: Storage) -> None:
    """Different (user, track) tuples don't bleed into each other."""
    await storage.increment("user-1", _track("trk-a"))
    await storage.increment("user-1", _track("trk-a"))
    await storage.increment("user-2", _track("trk-a"))
    await storage.increment("user-1", _track("trk-b"))

    assert await storage.get_count("user-1", _track("trk-a")) == 2
    assert await storage.get_count("user-2", _track("trk-a")) == 1
    assert await storage.get_count("user-1", _track("trk-b")) == 1


# ── Undo (#270) ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_undo_increment_restores_the_previous_count(storage: Storage) -> None:
    await storage.increment("user-1", _track("trk-a"))
    await storage.increment("user-1", _track("trk-a"))

    assert await storage.undo_increment("user-1", _track("trk-a")) == 1
    assert await storage.get_count("user-1", _track("trk-a")) == 1
    assert await storage.increment("user-1", _track("trk-a")) == 2


@pytest.mark.asyncio
async def test_undone_first_increment_leaves_no_trace(storage: Storage) -> None:
    """The next press is a first encounter again, so backfill still applies."""
    await storage.increment("user-1", _track("trk-a"))

    assert await storage.undo_increment("user-1", _track("trk-a")) == 0
    assert await storage.get_count("user-1", _track("trk-a")) == 0
    again = await storage.increment(
        "user-1", _track("trk-a"), was_already_liked=True
    )
    assert again == 2


@pytest.mark.asyncio
async def test_undo_increment_never_reaches_an_older_increment(
    storage: Storage,
) -> None:
    await storage.increment("user-1", _track("trk-a"))
    await storage.increment("user-1", _track("trk-a"))
    await storage.undo_increment("user-1", _track("trk-a"))

    with pytest.raises(LookupError):
        await storage.undo_increment("user-1", _track("trk-a"))
    assert await storage.get_count("user-1", _track("trk-a")) == 1


@pytest.mark.asyncio
async def test_undo_increment_touches_only_its_own_key(storage: Storage) -> None:
    """The pipeline only ever undoes its latest press, so that is the one
    undone here; Sheets refuses to blank a row with rows below it (#278)."""
    await storage.increment("user-1", _track("trk-a"))
    await storage.increment("user-1", _track("trk-b"))

    await storage.undo_increment("user-1", _track("trk-b"))

    assert await storage.get_count("user-1", _track("trk-a")) == 1
    assert await storage.get_count("user-1", _track("trk-b")) == 0


@pytest.mark.asyncio
async def test_undo_record_artist_track_takes_a_new_track_back_off(
    storage: Storage,
) -> None:
    """The artist's count reads what it read before the press, and the
    track counts again when it is liked again (#283)."""
    await storage.record_artist_track("u1", "art1", "trk-a")
    assert await storage.record_artist_track("u1", "art1", "trk-b") == 2

    assert await storage.undo_record_artist_track("u1", "art1", "trk-b") == 1
    assert await storage.record_artist_track("u1", "art1", "trk-a") == 1
    assert await storage.record_artist_track("u1", "art1", "trk-b") == 2


@pytest.mark.asyncio
async def test_undo_record_artist_track_keeps_a_track_already_counted(
    storage: Storage,
) -> None:
    """A record that found the track already counted added nothing, so its
    undo takes nothing off (#283)."""
    await storage.record_artist_track("u1", "art1", "trk-a")
    await storage.record_artist_track("u1", "art1", "trk-b")
    await storage.record_artist_track("u1", "art1", "trk-a")

    assert await storage.undo_record_artist_track("u1", "art1", "trk-a") == 2
    assert await storage.record_artist_track("u1", "art1", "trk-c") == 3


@pytest.mark.asyncio
async def test_undo_record_artist_track_never_reaches_an_older_record(
    storage: Storage,
) -> None:
    """Each record is reversible once: a second undo raises and leaves the
    count alone, as does an undo of a triple never recorded."""
    await storage.record_artist_track("u1", "art1", "trk-a")
    await storage.record_artist_track("u1", "art1", "trk-b")
    await storage.undo_record_artist_track("u1", "art1", "trk-b")

    with pytest.raises(LookupError, match="no record of trk-b"):
        await storage.undo_record_artist_track("u1", "art1", "trk-b")
    with pytest.raises(LookupError, match="no record of never"):
        await storage.undo_record_artist_track("u1", "art1", "never")
    assert await storage.record_artist_track("u1", "art1", "trk-a") == 1


@pytest.mark.asyncio
async def test_undo_record_artist_track_touches_only_its_own_artist(
    storage: Storage,
) -> None:
    """The same track by another artist stays counted, even when its row
    sits below the one being undone (#283)."""
    await storage.record_artist_track("u1", "art2", "trk-a")
    await storage.record_artist_track("u1", "art1", "trk-a")

    assert await storage.undo_record_artist_track("u1", "art2", "trk-a") == 0

    assert await storage.record_artist_track("u1", "art1", "trk-b") == 2
    assert await storage.record_artist_track("u1", "art2", "trk-b") == 1
