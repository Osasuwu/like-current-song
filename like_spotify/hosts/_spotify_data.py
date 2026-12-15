"""Disconnecting Spotify deletes the user's Spotify data (#323).

Spotify Developer Terms V.8 (in force from 2027-01-07), with Policy I.1.2:
when a user disconnects, the app deletes their Spotify personal data within
5 days and stops requesting it. The duty follows the data, so it reaches the
counter sheet the user owns as well as `~/.like_spotify/`.

The same steps as the Android half (#334):

* Locally, at once: the Spotify tokens, the like-cooldown stamps, the
  Spotify entries of the followed-artist and promoted-track records, and
  the log (`startup.log`; its warnings name tracks). YouTube Music's
  entries, the Google tokens and `config.json` (the Client ID the user
  typed) stay. The undo journal and every other cache live only in the
  running tray's memory; the tray restarts when it sees the tokens gone
  (`_housekeeping`), which drops them.
* On the sheet: the user's rows on both tabs, stamped at or before the
  disconnect, are cleared to their timestamp (`GoogleSheetsStorage.
  forget_user`). The deletion is written to a pending file first and taken
  off it only once the sheet confirmed the clear, so a sheet that cannot be
  reached is retried: by the tray at start and every hour, by the Settings
  window's Disconnect button and by `like-current-song disconnect-spotify`.

Work still running at the disconnect (a like in flight in the tray, a
one-shot like) can write after it: once that work has finished, its process
calls `settle_after_disconnect`, which deletes those writes too.

The rows are found by the Spotify user id, which the desktop never stores:
it is asked from Spotify before the tokens go. When that fails (offline, or
access already removed on Spotify's account page), the local data is still
deleted and nothing is queued; the privacy page tells the user how to delete
their rows by hand.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from like_spotify.auth import google as google_auth
from like_spotify.extensions import spotify as _spotify
from like_spotify.extensions.google_sheets_storage import (
    GoogleSheetsStorage,
    SpreadsheetNotFoundError,
)

from . import _common

logger = logging.getLogger(__name__)

#: Next to `config.json`. Holds `[{user_id, spreadsheet_id, disconnected_at}]`
#: while a sheet deletion waits; removed once nothing does.
PENDING_FILE_NAME = "spotify_deletion_pending.json"

# What became of the sheet part of a disconnect.
CLEARED = "cleared"  # the user's rows are cleared (or a pending deletion went through)
PENDING = "pending"  # the sheet could not be reached; retried until it works
UNKNOWN_USER = "unknown_user"  # the Spotify user id could not be learnt
NO_SHEET = "no_sheet"  # no counter sheet configured
NOTHING = "nothing"  # was not connected and nothing was pending

#: How often, and how long apart, a file another program holds for a moment
#: (the tray writing a refreshed token, on Windows) is tried again (#340).
_BUSY_RETRIES = 5
_BUSY_RETRY_PAUSE_S = 0.05

#: Prefix of the Spotify keys in the followed-artist and promoted-track
#: records (`<provider>:<id>`, see the two extensions).
_SPOTIFY_KEY = "spotify:"


@dataclass(frozen=True)
class DisconnectReport:
    sheet: str
    #: Files that holds Spotify data and could not be deleted.
    failed: tuple[str, ...] = field(default=())

    @property
    def complete(self) -> bool:
        """Nothing is left for the app or the user to do."""
        return not self.failed and self.sheet in (CLEARED, NO_SHEET, NOTHING)


def _pending_path() -> Path:
    return _common.CONFIG_FILE.parent / PENDING_FILE_NAME


def _log_path() -> Path:
    # The resident host's log, the one the tray's "Open log" opens.
    return _common.CONFIG_FILE.parent / "startup.log"


# ── Disconnect ─────────────────────────────────────────────────────────


def disconnect_spotify(
    cfg: dict | None = None, *, clock: Callable[[], float] = time.time
) -> DisconnectReport:
    """Delete the user's Spotify data, here at once and on the sheet as soon
    as it answers. Safe to run again: with nothing left to delete it only
    retries what is pending. Blocking (network)."""
    cfg = _common.load_config() if cfg is None else cfg
    was_connected = _common.SPOTIFY_TOKEN_FILE.exists()
    had_pending = bool(pending_deletions())
    # Asked before the tokens go: the rows are keyed by it.
    user_id = _lookup_user_id(cfg) if was_connected else None
    disconnected_at = clock()
    if was_connected:
        # Before the deletions: work already running, and a tray that would
        # not see the token file gone after a quick reconnect, tell by it (#340).
        _spotify.count_disconnect(_common.SPOTIFY_TOKEN_FILE.parent)
    failed = forget_local()

    spreadsheet_id = _spreadsheet_id(cfg)
    if was_connected and spreadsheet_id and user_id:
        _add_pending(
            {
                "user_id": user_id,
                "spreadsheet_id": spreadsheet_id,
                "disconnected_at": disconnected_at,
            }
        )
    if not retry_pending():
        sheet = PENDING
    elif was_connected and not spreadsheet_id:
        sheet = NO_SHEET
    elif was_connected and not user_id:
        sheet = UNKNOWN_USER
    elif was_connected or had_pending:
        sheet = CLEARED
    else:
        sheet = NOTHING
    return DisconnectReport(sheet=sheet, failed=tuple(failed))


def forget_local() -> list[str]:
    """Delete every local record holding a Spotify id or token.

    Returns the paths that could not be deleted (a file another program
    holds, say), so the caller can say so.
    """
    failed: list[str] = []
    for path in (_common.SPOTIFY_TOKEN_FILE, _common.LIKE_COOLDOWN_FILE):
        # The cooldown stamps carry no provider and last minutes; YouTube
        # Music's go too.
        _try(failed, path, lambda p: p.unlink(missing_ok=True))
    for path in (_common.FOLLOWED_ARTISTS_FILE, _common.PROMOTED_TRACKS_FILE):
        _try(failed, path, _drop_spotify_keys)
    # Emptied, not deleted: the running tray holds it open for appending.
    _try(failed, _log_path(), _empty)
    return failed


def settle_after_disconnect(
    *,
    user_id: str | None,
    spreadsheet_id: str | None,
    clock: Callable[[], float] = time.time,
) -> None:
    """What a process owes once its Spotify work, still running when Spotify
    was disconnected, has finished: a like in flight in the tray, or a
    one-shot like. That work may have written after the deletion, so its
    local records are deleted again, unless Spotify has been connected again
    since (they are then the new session's). The rows it may have written
    on the sheet, *spreadsheet_id*, for *user_id*, can be stamped after the
    disconnect, or have landed after the deletion read the sheet: they are
    owed again, up to now. Blocking (network)."""
    if not _common.SPOTIFY_TOKEN_FILE.exists():
        forget_local()
    if user_id and spreadsheet_id:
        _add_pending(
            {"user_id": user_id, "spreadsheet_id": spreadsheet_id, "disconnected_at": clock()}
        )
        retry_pending()


def _try(failed: list[str], path: Path, step: Callable[[Path], None]) -> None:
    for attempt in range(_BUSY_RETRIES + 1):
        try:
            step(path)
            return
        except PermissionError:
            # Windows: another process has the file open for a moment.
            if attempt < _BUSY_RETRIES:
                time.sleep(_BUSY_RETRY_PAUSE_S)
        except OSError:
            break
    failed.append(str(path))


def _drop_spotify_keys(path: Path) -> None:
    """Keep only the non-Spotify keys of a `<provider>:<id>` JSON list; a file
    left with none, or one that does not parse, is removed."""
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = None
    kept = (
        [k for k in data if isinstance(k, str) and not k.startswith(_SPOTIFY_KEY)]
        if isinstance(data, list)
        else []
    )
    if kept:
        path.write_text(json.dumps(sorted(kept)), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


def _empty(path: Path) -> None:
    if path.exists():
        path.write_text("", encoding="utf-8")


def _lookup_user_id(cfg: dict) -> str | None:
    client_id = _common.resolve_client_id(cfg)
    if not client_id:
        return None
    try:
        return asyncio.run(_common.make_provider(client_id).user_id()) or None
    except Exception:
        return None


def _spreadsheet_id(cfg: dict) -> str:
    sheets = cfg.get("sheets") if isinstance(cfg.get("sheets"), dict) else {}
    return sheets.get("spreadsheet_id") or os.environ.get("GOOGLE_SHEETS_SPREADSHEET_ID", "")


# ── Pending sheet deletions ────────────────────────────────────────────


def pending_deletions() -> list[dict]:
    """The sheet deletions still waiting, oldest first."""
    try:
        data = json.loads(_pending_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    return [
        entry
        for entry in data
        if isinstance(entry, dict)
        and isinstance(entry.get("user_id"), str)
        and isinstance(entry.get("spreadsheet_id"), str)
        and isinstance(entry.get("disconnected_at"), (int, float))
    ]


def retry_pending() -> bool:
    """Try every pending sheet deletion once. True when none is left.

    Each entry goes to the sheet it names, the one its rows were on, not to
    the one set up now. A spreadsheet that is gone (404) took the rows with
    it, and an entry naming no sheet has none to clear: both are done.
    """
    entries = pending_deletions()
    if not entries:
        return True
    done = []
    for entry in entries:
        if not entry["spreadsheet_id"].strip():
            done.append(entry)
            continue
        try:
            _storage_for(entry["spreadsheet_id"]).forget_user(
                entry["user_id"], before=float(entry["disconnected_at"])
            )
        except SpreadsheetNotFoundError:
            logger.warning(
                "The counter sheet a Spotify deletion was owed on is gone, and "
                "your rows with it; nothing is left to delete there."
            )
        except Exception as e:
            # No id in the message: this log is not wiped again.
            logger.warning(
                "Deleting your Spotify data from the counter sheet is still "
                "pending (%s); it is retried every hour while the tray runs.",
                type(e).__name__,
            )
            continue
        done.append(entry)
    _remove_pending(done)
    return len(done) == len(entries)


def _storage_for(spreadsheet_id: str) -> GoogleSheetsStorage:
    return GoogleSheetsStorage(
        spreadsheet_id=spreadsheet_id,
        token_provider=google_auth.make_token_provider(_common.GOOGLE_TOKEN_FILE),
    )


def _add_pending(entry: dict) -> None:
    _save_pending([*pending_deletions(), entry])


def _remove_pending(done: list[dict]) -> None:
    # Read again: another process (the tray, the Settings window) may have
    # added an entry while this one talked to the sheet.
    if done:
        _save_pending([e for e in pending_deletions() if e not in done])


def _save_pending(entries: list[dict]) -> None:
    path = _pending_path()
    if not entries:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries), encoding="utf-8")


# ── What the user is told ──────────────────────────────────────────────


def describe(report: DisconnectReport) -> str:
    """One paragraph for the CLI and the Settings window."""
    parts = ["Spotify is disconnected and its data on this computer is deleted."]
    if report.failed:
        parts = [
            "Spotify is disconnected, but these files could not be deleted; "
            "close the app and delete them by hand: " + ", ".join(report.failed) + "."
        ]
    parts.append(
        {
            CLEARED: "Your rows on the counter sheet are cleared.",
            PENDING: (
                "Deleting your rows on the counter sheet is pending: it could "
                "not be reached. It is retried every hour while the tray runs, "
                "and each time you disconnect again. If it stays pending, "
                "connect Google again in Settings."
            ),
            UNKNOWN_USER: (
                "Your Spotify user id could not be looked up, so your rows on "
                "the counter sheet were not found. Delete the rows with your "
                "Spotify user id in the first column from the sheet yourself."
            ),
            NO_SHEET: "No counter sheet is set up, so there was nothing to delete there.",
            NOTHING: "Nothing was waiting to be deleted from the counter sheet.",
        }[report.sheet]
    )
    return " ".join(parts)


def run_cli() -> int:
    """`like-current-song disconnect-spotify`: 0 when nothing is left to do."""
    report = disconnect_spotify()
    print(describe(report))
    return 0 if report.complete else 1
