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

Toolkit-free and clock-injected, so `tick` is tested directly; `start` only
runs it on a daemon thread every `TICK_S`.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from . import _common, _spotify_data

#: How often a pending sheet deletion is retried while the tray runs.
RETRY_EVERY_S = 60 * 60
#: How often the tray looks for a disconnect.
TICK_S = 30.0


class Housekeeping:
    def __init__(
        self,
        *,
        retry: Callable[[], bool] | None = None,
        token_present: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
        retry_every: float = RETRY_EVERY_S,
    ) -> None:
        self._retry = retry if retry is not None else _spotify_data.retry_pending
        self._token_present = (
            token_present
            if token_present is not None
            else lambda: _common.SPOTIFY_TOKEN_FILE.exists()
        )
        self._clock = clock
        self._retry_every = retry_every
        self._next_retry: float | None = None
        self._had_token: bool | None = None
        #: Called once, from the housekeeping thread, when the Spotify token
        #: file that was there is gone.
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
        if vanished and self.on_spotify_disconnected is not None:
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
