"""The resident tray's background chores for a Spotify disconnect (#323).

Two things the tray has to notice without being told, since the disconnect
runs in another process (the Settings window is a child process; the CLI is
a separate one):

* A sheet deletion left pending (`_spotify_data`): retried when the tray
  starts and then every `RETRY_EVERY_S` while it runs. That is well inside
  the Spotify Developer Terms' 5 days (V.8) and the "at least daily" of #323.
* The Spotify tokens gone from disk: the tray's wiring still holds them in
  memory, with the undo journal, the cached playlist id and the counter
  sheet's row cache. `on_spotify_disconnected` fires once when the token
  file disappears, and the tray restarts on it, which drops all of that.
  First it waits for the work still running (`wait_for_running_work`): a
  like in flight at the disconnect may still write its records and its
  sheet row, which `_spotify_data.settle_after_disconnect` then deletes.
  A disconnect is also told by the disconnect count moving (#340), so one
  followed by a reconnect between two ticks is not missed. Work still running
  when the wait gives up is settled again at exit (`settle_after_running_work`).

Toolkit-free and clock-injected, so `tick` is tested directly; `start` only
runs it on a daemon thread every `TICK_S`.
"""

from __future__ import annotations

import asyncio
import atexit
import threading
import time
from typing import Callable

from like_spotify.extensions import spotify as _spotify

from . import _common, _spotify_data

#: How often a pending sheet deletion is retried while the tray runs.
RETRY_EVERY_S = 60 * 60
#: How often the tray looks for a disconnect.
TICK_S = 30.0
#: How long the tray waits for a like in flight before it settles anyway.
SETTLE_TIMEOUT_S = 60.0


def wait_for_running_work(loop: asyncio.AbstractEventLoop, timeout: float) -> bool:
    """Block until every task on *loop* (a running loop on another thread)
    has finished, or *timeout* seconds have passed. True when all finished.

    A task's blocking legs run in threads it awaits, so a finished task has
    written all it will.
    """

    async def settle() -> bool:
        me = asyncio.current_task()
        others = [t for t in asyncio.all_tasks() if t is not me]
        if not others:
            return True
        _done, pending = await asyncio.wait(others, timeout=timeout)
        return not pending

    try:
        return asyncio.run_coroutine_threadsafe(settle(), loop).result(timeout=timeout + 5.0)
    except Exception:
        return False


def settle_after_running_work(
    loop: asyncio.AbstractEventLoop,
    provider,
    storage,
    *,
    wait: Callable[[asyncio.AbstractEventLoop, float], bool] = wait_for_running_work,
    settle: Callable[..., None] | None = None,
    at_exit: Callable[[Callable[[], None]], object] = atexit.register,
    timeout: float = SETTLE_TIMEOUT_S,
) -> bool:
    """Lets the Spotify work running on *loop* finish, then deletes what it
    wrote after the disconnect (#323). Work that outlives the wait is settled
    again when the process exits: `atexit` runs after the executor threads its
    blocking legs run in have been joined, so after its last write (#340).
    True when everything finished in the wait. Only Spotify's provider serves
    a user id this way; another settles nothing."""
    finished = wait(loop, timeout)
    if not hasattr(provider, "served_user_id"):
        return finished
    settle = settle if settle is not None else _spotify_data.settle_after_disconnect

    def settle_now() -> None:
        settle(
            user_id=provider.served_user_id,
            spreadsheet_id=getattr(storage, "spreadsheet_id", None),
        )

    def settle_at_exit() -> None:
        try:
            settle_now()
        except Exception:
            pass  # the sheet part stays pending and is retried at the next start

    if not finished:
        at_exit(settle_at_exit)
    settle_now()
    return finished


class Housekeeping:
    def __init__(
        self,
        *,
        retry: Callable[[], bool] | None = None,
        token_present: Callable[[], bool] | None = None,
        disconnects: Callable[[], int | None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        retry_every: float = RETRY_EVERY_S,
    ) -> None:
        self._retry = retry if retry is not None else _spotify_data.retry_pending
        self._token_present = (
            token_present
            if token_present is not None
            else lambda: _common.SPOTIFY_TOKEN_FILE.exists()
        )
        self._disconnects = (
            disconnects
            if disconnects is not None
            else lambda: _spotify.disconnects(_common.SPOTIFY_TOKEN_FILE.parent)
        )
        self._seen_disconnects: int | None = None
        self._clock = clock
        self._retry_every = retry_every
        self._next_retry: float | None = None
        self._had_token: bool | None = None
        #: Called once, from the housekeeping thread, when the Spotify token
        #: file that was there is gone, or a disconnect was counted (#340).
        self.on_spotify_disconnected: Callable[[], None] | None = None

    def tick(self) -> None:
        now = self._clock()
        if self._next_retry is None or now >= self._next_retry:
            self._next_retry = now + self._retry_every
            try:
                self._retry()
            except Exception:
                pass  # `retry_pending` logs; a chore must not kill the tray
        present = self._token_present()
        vanished = bool(self._had_token) and not present
        self._had_token = present
        count = self._disconnects()
        counted = (
            count is not None
            and self._seen_disconnects is not None
            and count != self._seen_disconnects
        )
        if count is not None:
            self._seen_disconnects = count
        if (vanished or counted) and self.on_spotify_disconnected is not None:
            self.on_spotify_disconnected()

    def start(self) -> threading.Thread:
        def loop() -> None:
            while True:
                try:
                    self.tick()
                except Exception:
                    pass
                time.sleep(TICK_S)

        thread = threading.Thread(target=loop, name="housekeeping", daemon=True)
        thread.start()
        return thread
