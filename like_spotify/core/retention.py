"""How long the app keeps a Spotify id it has stored (#321).

The Spotify Developer Terms in force from 2027-01-07 allow Spotify Content
to be stored only while the app needs it (Terms IV.3.1.1, V.7; Policy
I.1.2). The counters need an id while it can still move a count towards a
threshold; past :data:`RETENTION_DAYS` without a new like it is deleted, so
a count reads "likes in the last 180 days". The number is the owner's
decision, recorded on #321.

Every half applies the same number: the Dart and Kotlin counter schemas
declare it too, and ``tests/test_counter_schema_parity.py`` fails the build
if the three stop agreeing.
"""

from __future__ import annotations

import calendar
import time

#: Days a stored id survives without a new like.
RETENTION_DAYS = 180

RETENTION_SECONDS = RETENTION_DAYS * 24 * 60 * 60

#: The shape every half stamps a sheet row with: ``2026-12-13T09:30:00Z``.
SHEET_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def is_expired(stamped_at: float, now: float, *, margin: float = 0.0) -> bool:
    """Whether something stamped at *stamped_at* (unix seconds) is past the
    retention period at *now*.

    *margin* brings the deadline forward: a caller holding a cached copy
    passes it so that a row another device, with a clock running a little
    ahead, may already have deleted is re-read rather than written to.
    """
    return now - stamped_at > RETENTION_SECONDS - margin


def parse_sheet_time(value: object) -> float | None:
    """Unix seconds of a sheet timestamp; ``None`` when it is not one.

    A cell that does not parse is kept rather than treated as expired: every
    half writes this shape, so an unreadable cell was typed by the user, and
    a counter does not delete what it cannot date.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        return float(calendar.timegm(time.strptime(value, SHEET_TIME_FORMAT)))
    except ValueError:
        return None
