# Spotify disconnect: what running work can write afterwards

Audit for #340 (part of #323, Spotify Developer Terms V.8). A disconnect
deletes the user's Spotify data at once on the device and clears their
counter-sheet rows once the sheet answers. Work already running at that moment
holds its own copies (a refreshed token, a track id, a count) and can write
them back after the deletion. This lists every path that writes Spotify
tokens, the Spotify user id, a local record holding a Spotify id, or a
counter-sheet row, and what happens to that write when a disconnect lands
while it runs.

"Old work" means work that began before the disconnect. Work that begins after
it belongs to the next session and writes as usual.

## Mechanisms

- **Dart: `SpotifyDisconnectGuard`** (`lib/data/spotify/`). Each piece of
  Spotify work runs in a zone that remembers how many disconnects the process
  had seen when it began. `disconnect()` bumps the count before it sends any
  deletion. Every store that persists Spotify data checks `allowsWrites`
  right before its write and drops the write for old work. Dart runs one
  isolate and the platform channels are FIFO, so a write that passed the
  check was sent, and is applied, before the deletion.
- **Kotlin: the disconnect count** (`SpotifyDataPurge.KEY_DISCONNECTS`, #323).
  A like or undo job reads and writes prefs through `guarded`, which drops
  every write once the count moved. The check and the write share
  `LocalCounters`' lock with `forgetLocal`.
- **Sheet-write notes** (`SpotifyDataPurge.beginSheetWrite` / `endSheetWrite`,
  used by the Kotlin job and by Dart through `SheetWriteLeases`). A sheet
  write cannot be called back once sent and can land after the deletion read
  the sheet. So it is noted on disk before it goes out, with the count its
  work began with. When it ends and the count has moved, the user's rows are
  owed again up to that moment. If the process dies mid-write, the note
  stays on disk and the next start settles it (`recoverSheetWrites`, run by
  `schedule()` at app start, at each like job's start and in the purge
  worker). The rows are then owed up to the latest moment the write could
  have landed (start + 10 min, the WorkManager limit).

## Android: Dart

| Path | What it writes | Guard |
|---|---|---|
| Token refresh (`getAuthState`, `refreshIfNeeded`, `_ensureAccessToken`) | `SpotifyTokenStore.save`, `saveGrantedScopes` | Guard checks before each key |
| Same refresh, handed to the background half | `syncSpotifyTokens` | Guard: dropped |
| User-id look-up (`ensureUserId`) | Playlist service's in-memory id | Guard: not cached for old work |
| In-app like (`likeCurrentTrack`, `likeTrack`) | Native counters, last-liked time, artist-track set (`NativeLikeCountRepository`) | Guard: dropped, answers 0 |
| Same like, follow-artist | `markArtistFollowed` | Guard: dropped |
| Same like, best-playlist promotion | `markTrackPromoted` | Guard: dropped |
| Same like, counter sheet | Likes / ArtistTracks rows | No new write once disconnected; a write sent before it is noted (see Mechanisms) |
| Same like, offline | `addPendingLike` | Guard: Spotify entries dropped, other services' kept |
| Queued likes (`processPendingLikes`) | `removePendingLike` (writes the queue back) | Guard: Spotify entries dropped |
| Like result and failure lines (`likeCurrentTrackNow`) | `appendLog` | Guard: dropped |
| Background lines handed over at start (`drainBackgroundLogs`) | `appendLog` | Guard: dropped |
| Sign-in (`completeAuthorization`) | Tokens, scopes, sync | Not guarded on purpose: a new session |
| The disconnect's own deletions | Clear and forget | Run in `exempt` |
| Legacy counter migration (`main()`) | Native counters | Runs once, before the UI exists, so before any disconnect in that process |

## Android: native

| Path | What it writes | Guard |
|---|---|---|
| Background like / undo job (`SpotifyLikeWorker`, `UndoRunner`) | Tokens, user id, counters, journal, playlist cache, follows, promotions, background log | `guarded` prefs (#323) |
| Same job, counter sheet | Rows, count decrements, artist-track clears | Job-level sheet note. No new row once disconnected |
| Same job, log broadcast to Dart | Dart's log | Carries the job's count; MainActivity drops a stale line on delivery |
| App killed between a sheet write and the job's end | Rows | The note stays on disk and the next start settles it |
| Trigger press (`UndoJournal.onPress`) | Journal entry without a track id | A press after the disconnect is new work; its job finds no tokens |
| In-app undo (`UndoActionSync.tap`) | Journal state | Main thread, ordered against the purge; the undo itself runs as a guarded job |
| Dart's channel writes (`incrementLocalCount`, `recordLikedAt`, `markArtistFollowed`, `syncSpotifyTokens`, sheet-note calls) | As named | Guarded on the Dart side, then FIFO on the main thread |
| YouTube Music paths | YouTube Music data only (`ytmusic:` keys, rows keyed by Google `sub`) | Out of scope: not Spotify data |

## Desktop (Windows tray, CLI, Settings window)

Already handled by #323:

- The provider stops when the token file is gone and never re-creates it.
- The tray restarts when the file goes, after waiting up to 60 s for running
  work, then `settle_after_disconnect` deletes what that work wrote.
- A one-shot like settles in the same way.

Closed in this change (#340):

| Gap | Guard |
|---|---|
| A disconnect and reconnect within the tray's 30 s tick | Every disconnect bumps a bare counter next to the token file (`disconnects`, `count_disconnect`). The provider, the tray and a one-shot like remember the count they began with; a moved count is a disconnect even when a reconnect has put a token file back, so old work drops its tokens and the tray settles and restarts |
| Work still running after the 60 s wait | The tray settles again at exit, once the threads its blocking legs run in have been joined, so after that work's last write (`settle_after_running_work`) |
| Windows: token file open during a refresh | The disconnect retries a delete that another process holds for a moment a few times before it reports a file to delete by hand |
| A token refresh on the wire across a disconnect and reconnect | The refresh re-checks the count under the provider's lock before it writes; a moved count drops the session instead of writing over the new sign-in's file |

## Residual windows (accepted)

- **In-memory caches**: the playlist ids and the sheet repository's row cache
  live only in the process and are dropped by the next sign-in or start. A
  reconnect in the same process clears the user id again
  (`completeAuthorization`).
- **A sheet write that lands after a client timeout**: a timed-out write may
  still be applied by the server a few seconds after its note ended. This is
  rare, and the next disconnect or the 180-day retention removes it.
- **Spotify API calls in flight are not aborted.** The like or follow itself
  still completes on Spotify. Only what the app stores about it is dropped.
