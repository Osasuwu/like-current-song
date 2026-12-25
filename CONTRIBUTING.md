# Contributing

Thanks for looking! This file collects what's known to be easy to land
(good-first-PR ideas), how the desktop framework is laid out, and how
tests / CI work.

## Repo at a glance

- **Android** (`lib/`, `android/app/src/main/kotlin/…`) — Flutter + Kotlin
  app that listens for headset pause-play patterns. Feature-complete;
  development has slowed down since v1.2.0 and follows issues.
- **Desktop** (`like_spotify/`) — pluggable Python framework. Default
  flavor is a Windows tray host + global hotkey. Pluggability is what
  the OSS-framework refactor ([#19](https://github.com/Osasuwu/like-current-song/issues/19))
  is about: every concern (`Trigger`, `MusicProvider`, `Storage`,
  `PreLikeAction`, `PostLikeAction`, host) is a small interface in
  `like_spotify/core/`, and concrete implementations live under
  `like_spotify/extensions/` and `like_spotify/hosts/`.

## Desktop layout

```
like_spotify/
├── core/                 # Pure interfaces — no I/O, no platform code.
├── extensions/           # Pluggable implementations.
│   ├── spotify/                  # Spotify Web API provider (default).
│   ├── ytmusic/                  # YouTube Music provider (beta, Windows).
│   ├── tray_hotkey_trigger/      # Global-hotkey trigger (Windows).
│   ├── one_shot_cli_trigger/     # Per-invocation trigger (every OS).
│   ├── volume_button_trigger/    # Volume-key trigger (skeleton, #74).
│   ├── google_sheets_storage/    # Counter kept in a sheet you own.
│   ├── like_cooldown/            # PreLikeAction: repeat-like cooldown.
│   ├── min_duration/             # PreLikeAction: skip very short tracks (opt-in).
│   ├── archive_remove/           # PostLikeAction.
│   ├── promote_to_best/          # PostLikeAction.
│   └── follow_artist/            # PostLikeAction (needs Storage).
└── hosts/
    ├── windows/          # Resident tray + global hotkey + autostart.
    ├── settings/         # `--settings` window: model.py (pure config
    │                     #   round-trip + validation), services.py (OAuth,
    │                     #   autostart), window.py (thin tkinter view).
    ├── _stub.py          # macOS / Linux CLI fallback (like-once only).
    ├── _common.py        # Config I/O + storage/action-chain builder registries.
    └── _setup.py         # Interactive `--setup` wizard.
```

A new config key needs three touches: the runtime reader in
`hosts/_common.py`, the `--setup` prompt in `hosts/_setup.py`, and a field
in `hosts/settings/model.py` (`Settings`, `settings_from_config`,
`apply_settings`) plus its widget in `window.py`. Keep all logic in the
model so `tests/test_settings_model.py` covers it without a display.

`hosts/__init__.py` picks the right host at startup via `sys.platform`.
Anything Windows-specific (`winreg`, `winsound`, `ctypes.windll`,
`pystray`) lives in `hosts/windows/` and the `tray_hotkey_trigger`
extension — never in `core/`.

## Good-first-PR ideas

### `hosts/macos.py` — native tray host for macOS

Today macOS gets the `_stub` host: `like-current-song --setup` and
`like-current-song like-once` work; the resident tray does not. A native
macOS host would:

- Render a menu-bar icon (`rumps` is the easy path, `pyobjc` if you want
  no extra deps).
- Register a global hotkey (`pynput` works; check the accessibility
  permission flow).
- Install a Launch Agent for autostart, or print clean instructions for
  the user to copy a plist into `~/Library/LaunchAgents/` — explicit is
  fine, we don't ship a Launch Agent automatically.
- Reuse everything in `hosts/_common.py` (pipeline wiring, config paths,
  builder registries) and `hosts/_setup.py` (the setup wizard).

Mirror `hosts/windows/` for shape; aim for ~200 LOC. Hook it up by
extending the dispatch in `hosts/__init__.py::select_host`.

### `hosts/linux.py` — Linux tray host

Same shape as macOS:

- Tray icon via `pystray` (works on common DEs with an
  `AppIndicator3`/`StatusNotifierItem` daemon — Gnome needs the
  AppIndicator extension; KDE works out of the box).
- Global hotkey — the existing `keyboard` library needs root on Linux,
  so prefer `pynput` (X11/Wayland) or document the limitation.
- Autostart via a generated `.desktop` file in
  `~/.config/autostart/`.
- Same `_common` / `_setup` wiring as the other hosts.

### Smaller wins

- **`Storage` impls** — anything tabular works. One ships today (Google
  Sheets), which is exactly why this is the most useful seam to fill:
  SQLite for a purely local counter, or whatever service you already
  keep data in. The contract suite means you inherit the tests.
- **`Trigger` impls** — global hotkey is one signal source; an MQTT
  trigger or a "shake your phone" → webhook flow would be a fun second
  resident trigger.
- **`PostLikeAction` impls** — anything that wants to react to a like.
  Mood tagging, last.fm scrobble fix-up, "send to a friend's queue", etc.

## Plugin-author guide

The desktop framework has five extension points. Each one is a small
ABC under `like_spotify/core/`; concrete impls live in
`like_spotify/extensions/<your_domain>/`. Every extension has the same
shape — a manifest plus a module-level factory — modelled on Music
Assistant's provider layout, with a typed-base per seam instead of a
single generic `Plugin` (see
[docs/design/interfaces.md](docs/design/interfaces.md) §1 for the
prior-art comparison and why we chose this shape over Pano's closed
enum or MA's single-bag plugin).

### Anatomy of an extension

Every extension folder has the same shape:

```
like_spotify/extensions/<your_domain>/
├── __init__.py     # the class + a module-level factory
└── manifest.json   # static metadata for the host
```

The factory name is fixed per extension point — `TRIGGER`,
`MUSIC_PROVIDER`, `STORAGE`, `PRE_LIKE_ACTION`, or `POST_LIKE_ACTION`
— and it's a plain callable that returns one configured instance.
The one exception is `like_cooldown`, which is a *pair* of actions (a
`PreLikeAction` gate and a `PostLikeAction` recorder sharing one store) and
so exports `build_like_cooldown()` returning both instead.

**Hosts discover extensions from their manifests** ([#144](https://github.com/Osasuwu/like-current-song/issues/144)).
At startup `like_spotify/hosts/_extensions.py` reads every
`like_spotify/extensions/*/manifest.json` (folders starting with `_` or
`.` are skipped; the folder name must be a Python identifier, since it is
the import path). A manifest that is missing, unreadable, not valid JSON
or fails validation costs that one folder a one-line note on stderr,
never a crash, and the other folders still load. So does a second folder
that reuses a taken `domain` or config key. A UTF-8 byte-order mark is
accepted. A new folder with a valid manifest is picked up without
touching `hosts/_common.py`:

- **`music_provider`** is used when `music.provider` in `config.json`
  equals its config key.
- **`storage`** is used when `storage.backend` equals its config key.
- **`pre_like_action` / `post_like_action`** run on every like, after the
  shipped ones, unless their `actions.<key>` block sets
  `"enabled": false`.
- **`trigger`** is listed but not built: each host owns its trigger (the
  tray hotkey on Windows, the one-shot CLI on the stub).

The config key is the manifest's optional `config_key`, defaulting to
`domain`. A provider or backend may not use one of the host's own
top-level blocks (`music`, `storage`, `actions`, `trigger`, `like`). The factory is called with the extension's config block as
keyword arguments: `cfg[<key>]` for a provider or backend,
`cfg["actions"][<key>]` for an action, with `enabled` removed. It also
gets `config_dir` (the folder `config.json` lives in) and, for an action,
`storage` (the counter backend, or `None`) when its signature names
them. A factory that raises, or returns something that is not the
extension point's ABC, is skipped with a note.

The shipped extensions are still built by hand-written builders in
`_common.py` (`_STORAGE_BUILDERS`, `PROVIDER_BUILDERS`,
`_ACTION_EXTENSION_BUILDERS`). Those builders handle what a manifest
can't declare: OAuth token files, legacy config spellings, and
`like_cooldown`'s gate/recorder pair. They are the fallback for that
kind of construction, and they win over a discovered extension with the
same key. The `--setup` wizard and the Settings window offer only the
shipped services and backends. A discovered one is configured by editing
`config.json`, and the Settings window keeps it when it saves.

Example manifest:

```json
{
  "domain": "volume_button_trigger",
  "extension_point": "trigger",
  "name": "Volume Buttons",
  "description": "Listen for vol-up-up on a connected MIDI / HID device and emit a like intent.",
  "codeowners": ["@you"],
  "requirements": ["hid>=1.0"],
  "documentation": "https://github.com/Osasuwu/like-current-song/blob/main/CONTRIBUTING.md",
  "stage": "experimental"
}
```

Discovery needs `domain`, `extension_point`, `name` and `stage`;
`domain` (and `config_key`, if set) must be Python identifiers. `stage`
is one of `experimental | beta | stable | deprecated`. It is shown, not
enforced: `like-current-song --config` lists every installed extension
with its extension point and stage. `requirements` is pip-compatible. A
requirement that doesn't parse rejects the manifest. One that isn't met
(not installed, or the wrong version) is named once on stderr and in the
`--config` listing, but the extension is still loaded. Nothing installs
it for you, so also say so in your extension's README. A frozen
(PyInstaller) build ships no package metadata, so it skips the check.

### 1. `Trigger` — emit a like intent

```python
# like_spotify/core/trigger.py (already shipped)
class Trigger(ABC):
    @abstractmethod
    async def start(self, emit: EmitFn) -> None: ...
    @abstractmethod
    async def stop(self) -> None: ...
```

`start(emit)` is called once. Long-lived triggers register a listener
(global hotkey, system-tray menu item, MQTT subscription, MIDI HID
read loop) and call `emit()` each time the user signals "like the
playing track". One-shot triggers (`OneShotCliTrigger`) `await emit()`
inside `start` and return. `stop()` must be idempotent.

Existing impls:

- `tray_hotkey_trigger` — global keyboard hotkey (Windows).
- `one_shot_cli_trigger` — per-invocation, any OS.

**Skeleton for a third trigger (good-first-PR — `VolumeButtonTrigger`):**

```python
# like_spotify/extensions/volume_button_trigger/__init__.py
"""VolumeButtonTrigger — emit a like intent on a vol-up-up double-tap.

Watches an HID device for media-volume-up events. Two presses inside
DOUBLE_TAP_WINDOW_MS count as a like signal — single presses still
adjust system volume normally because we don't suppress them.

Status: skeleton only — the HID device discovery + event-loop are
TODOs. Pick this up by:

  1. Decide your HID library (hidapi via `pip install hid`, or evdev on
     Linux). Document it in `manifest.json::requirements`.
  2. Implement `_listen` as an asyncio task that reads HID events and
     calls `self._on_volume_up` on each press.
  3. Match the "two presses in N ms" pattern (mirror the Android
     `MediaEventPatternDetector.kt` logic — same domain shape, just
     translated to Python).
  4. Tests: feed synthetic timestamps to `_on_volume_up` and assert
     `emit` is called exactly once per matched double-tap, never on
     a single press, never on three presses spaced > window.

Acceptance: vol-up-up likes the playing track; single vol-up still
changes system volume. No state shared with TrayHotkeyTrigger.
"""

from __future__ import annotations

import asyncio
import time

from like_spotify.core.trigger import EmitFn, Trigger

DOUBLE_TAP_WINDOW_MS = 400


class VolumeButtonTrigger(Trigger):
    def __init__(self, double_tap_window_ms: int = DOUBLE_TAP_WINDOW_MS) -> None:
        self._window_ms = double_tap_window_ms
        self._last_press_ms: float | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._emit: EmitFn | None = None
        self._task: asyncio.Task | None = None

    async def start(self, emit: EmitFn) -> None:
        self._loop = asyncio.get_running_loop()
        self._emit = emit
        # TODO: open the HID device here and spawn a listener task that
        # calls `self._on_volume_up()` on each press event.
        self._task = self._loop.create_task(self._listen())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        # TODO: close the HID device here.

    async def _listen(self) -> None:
        # TODO: replace with a real `await device.read()` loop.
        raise NotImplementedError("VolumeButtonTrigger HID listener — see TODOs")

    def _on_volume_up(self, now_ms: float | None = None) -> None:
        now_ms = now_ms if now_ms is not None else time.monotonic() * 1000
        if (
            self._last_press_ms is not None
            and (now_ms - self._last_press_ms) <= self._window_ms
        ):
            # Double-tap matched — emit and reset so a third press doesn't
            # also fire.
            self._last_press_ms = None
            if self._loop is not None and self._emit is not None:
                asyncio.run_coroutine_threadsafe(self._emit(), self._loop)
            return
        self._last_press_ms = now_ms


def TRIGGER(**_cfg) -> VolumeButtonTrigger:
    return VolumeButtonTrigger()
```

### 2. `MusicProvider` — read playback + write a like

```python
# like_spotify/core/music_provider.py
class MusicProvider(ABC):
    @abstractmethod
    async def get_currently_playing(self) -> CurrentTrack | None: ...
    @abstractmethod
    async def like(self, track: CurrentTrack) -> None: ...
    @abstractmethod
    async def is_liked(self, track: CurrentTrack) -> bool: ...
    @abstractmethod
    async def user_id(self) -> str: ...
```

`extensions/ytmusic/` is the second implementation: it reads now-playing
from the OS media session instead of the service's API, which is the
pattern to copy for services without a "currently playing" endpoint.
A provider is selected by `music.provider` in `config.json`; register a
builder in `PROVIDER_BUILDERS` (`hosts/_common.py`) to make yours
selectable in `--setup`. Tidal or local Mopidy would fit the same seam.
To make the playlist actions work with your provider too, implement the
optional `PlaylistCapableProvider` protocol (see *Provider-aware actions*
below).

If your service asks for a link next to a track's name, as Spotify does, set
`CurrentTrack.link` to a `TrackLink` with the page's URL and the service's own
wording. The pipeline passes it to the host's feedback as `link` with every
message that names the track.

OAuth flows belong inside the extension. See `extensions/spotify/`
for a PKCE example (~70 LOC) and `like_spotify/auth/google.py` for an
installed-app OAuth pattern with refresh.

### 3. `Storage` — count likes across devices

```python
# like_spotify/core/storage.py
class Storage(ABC):
    @abstractmethod
    async def increment(
        self, user_id: str, track: CurrentTrack, was_already_liked: bool = False
    ) -> int: ...
    @abstractmethod
    async def get_count(self, user_id: str, track: CurrentTrack) -> int: ...
    @abstractmethod
    async def record_artist_track(
        self, user_id: str, artist_id: str, track_id: str
    ) -> int: ...
    # Optional, for undo (#270, #283); the defaults raise NotImplementedError.
    async def undo_increment(self, user_id: str, track: CurrentTrack) -> int: ...
    async def undo_record_artist_track(
        self, user_id: str, artist_id: str, track_id: str
    ) -> int: ...
```

`increment` is the hot path; it must be safe to call concurrently from
multiple devices and return the new count. `was_already_liked` is the
backfill flag — on first encounter with `True`, seed `count=2` and a
`backfilled=TRUE` marker, otherwise `count=1`. See
[#24](https://github.com/Osasuwu/like-current-song/issues/24)
for why this exists.

Raising is safe: the pipeline logs the failure, lets the like succeed and
reports no count. That silence is right for a blip, wrong for a problem
only the user can clear (a spreadsheet they deleted, an API they never
switched on) — mix `like_spotify.core.errors.UserActionRequired` into your
exception type for those, and the message you raise is shown to the user
alongside the like. See
[#168](https://github.com/Osasuwu/like-current-song/issues/168).

**Existing impls**: `google_sheets_storage` — REST PUT/APPEND on a sheet
you own. A Supabase backend shipped alongside it through v1.1.0 and was
removed in v1.2.0: a hosted Postgres project was a lot of setup to
ask of someone who wanted a like counter, and the Sheets impl covered the
same job. What it left behind is the useful part — `core/storage.py` is
written against neither, and the Android half arrives at the same counts
through a separately-shaped Dart interface of its own
(`lib/domain/repositories/like_count_repository.dart`) — same sheet, same
rows, no shared code.

**Wanted next** (good-first-PR): `sqlite_storage`, for a counter that
never leaves the machine. The shared contract test in
`tests/test_storage_contract.py` is already parametrised over the
`Storage` implementations rather than hard-coded to one — add a fixture
and you get all seven invariants for free. A second implementation is
what keeps that contract honest: until one exists, nothing stops the
interface from quietly growing a Google-Sheets-shaped assumption.

### 4. `PreLikeAction` — veto a like before it happens

```python
# like_spotify/core/actions.py
class PreLikeAction(ABC):
    @abstractmethod
    async def run(self, ctx: LikeContext) -> bool: ...
```

Returning `False` aborts the like (feedback shows "Skipped by
`<ActionName>`"). Pre-actions are independent: a raising pre-action is
logged and skipped, later pre-actions still run, the like still
proceeds. **Independence is the contract** — if you need a hard veto
that survives a raise, raise from inside `run` and the host will catch
it; but plan around that as the rare case.

**Existing impls**:

- `like_cooldown` — ignores a repeat like on the same track within a
  configurable window (10 minutes by default), local-only, no `Storage`
  round-trip. It keys on like *history*.
- `min_duration` — skips likes on tracks shorter than a configurable
  length (30 seconds by default), so an accidental press on an interlude
  or jingle is not counted. It keys on the track's own duration
  (`CurrentTrack.duration_ms`), not on history, and is **off by default**:
  enable it in `config.json` with
  `"actions": {"min_duration": {"enabled": true, "min_seconds": 30}}`.
  A provider that reports no duration (YouTube Music today) is left
  alone.

Both are about fifty lines and are the shortest things to read before
writing your own; `min_duration` is the minimal single-gate rule.

**Wanted next**: a grace-window rule — skip a press in the first N
seconds of a track, probably a misclick on the previous one. It needs a
playback position (`progress_ms`) on `CurrentTrack`, which no provider
reports yet.

### 5. `PostLikeAction` — react to a successful like

```python
class PostLikeAction(ABC):
    @abstractmethod
    async def run(self, ctx: LikeContext) -> None: ...
```

Each action runs independently; a raise is logged and the chain
continues (mirrors the Pre-action rule). The `ctx.like_count` field
is populated by Storage *before* the post-chain runs — that's how
`PromoteToBestAction` gates on "liked 3+ times".

Existing impls: `archive_remove`, `promote_to_best`, `follow_artist`.

`archive_remove` reads its target playlist from
`actions.archive_remove.playlist_name` in `config.json`; a blank name
disables it (and `build_action_chains` drops the action). The same name
feeds the standalone **discard** flow: `DiscardPipeline` (in
`core/pipeline.py`) says “not this one” about the playing track *without*
a like. It has three legs — dislike through the provider, remove from the
archive playlist, and remove from the like destination playlist (when
`like.destination` is `playlist` or `both`) — and runs whichever are
available, independently: one leg raising never costs the others, and the
feedback line names what actually happened. The two playlist legs are
de-duplicated by name (casefolded, like `find_playlist_by_name`), so an
archive that *is* the like destination is removed once and reported once,
and each leg caches its own resolved playlist id, so a failure invalidates
only that leg's id. The Windows tray host binds it to a second global
hotkey, `trigger.remove_hotkey` (default `Ctrl+Shift+Alt+Q`), and every
host exposes it as `like-current-song discard-once` (`remove-once` is kept
as a deprecated alias). The hotkey is skipped only if it equals
`trigger.hotkey`, or if there is no archive name, **no** like-destination
playlist and **no** dislike-capable provider — any one of the three on its
own is enough to wire it. `resolve_archive_playlist_name` and
`resolve_like_destination` in `hosts/_common.py` are the single sources of
truth the flows read (`build_discard_pipeline` takes an already-resolved
`LikeDestination` when a host has one, so a malformed `like` block is not
reported twice), and `DiscardPipeline.label` is the single source of truth
for how a press is described (tray menu, startup balloon).

**Where a like goes** is a property of the like itself, not an action:
`like.destination` in `config.json` is `native` (the provider's own like),
`playlist` (add to `like.playlist_name`) or `both`. Hosts resolve it once
with `resolve_like_destination` in `hosts/_common.py` and hand the
resulting `LikeDestination` to `Pipeline` — and to
`build_discard_pipeline`, which turns the same playlist into the discard
press's third leg. Three rules to keep if you touch it:

- A config with no `like` block resolves to `native` with no notice —
  that is the upgrade path, and it must stay byte-identical to the old
  behaviour. An unreadable value (unknown name, or a playlist destination
  with no name) falls back to `native` and says so on one line, the same
  way a retired storage backend does.
- `both` fails only when *both* legs fail. A partial failure still counts
  the like and names the leg that failed in the notification, because the
  user did get their like somewhere.
- A playlist destination on a provider that is not a
  `PlaylistCapableProvider` is refused where the config is read, not at
  the first press: `resolve_like_destination` raises
  `LikeDestinationError` naming the configured service, and `Pipeline`
  raises `ValueError` if you construct it anyway.

Under `playlist`, the backfill probe (`was_already_liked`) asks whether
the track is already in the destination playlist instead of calling
`is_liked` — otherwise every first like on a playlist destination would
look like a backfill. `native` and `both` keep `is_liked`.

**Provider-aware actions** check a capability, not a class. Playlist and
follow operations live on the `PlaylistCapableProvider` protocol
(`core/music_provider.py`), not on `MusicProvider`:

| Method | Contract |
|--------|----------|
| `find_playlist_by_name(name)` | Id or `None`; case-insensitive, trimmed |
| `find_or_create_playlist(name)` | Id; creates a private playlist if missing |
| `get_playlist_track_ids(playlist_id)` | Set of `provider_track_id`s |
| `add_track_to_playlist(track_id, playlist_id)` | Append |
| `remove_track_from_playlist(track_id, playlist_id)` | Every occurrence; absent is not an error |
| `follow_artist(artist_id)` | An id from `CurrentTrack.artist_ids`; already-followed is not an error |

Your action checks `isinstance(ctx.music_provider, PlaylistCapableProvider)`
and stays silent when the provider doesn't qualify. The protocol is
structural, so a provider opts in by implementing all six methods, with no
inheritance. Both `spotify` and `ytmusic` do, so archive-remove,
promote-to-best and follow-artist run on either unchanged. A provider
that can't name a track's artist leaves `artist_ids` empty, and
follow-artist skips that track. For an API that only one provider has,
downcast to the concrete class and ship the action in a folder named
after that provider, so the dependency is visible.

**`DislikeCapableProvider`** is the second such protocol, declared and
checked the same way:

| Method | Contract |
|--------|----------|
| `dislike(track)` | The strongest negative signal the service supports; already-disliked is not an error |

It is deliberately *not* on the `MusicProvider` ABC — adding an abstract
method there would break every third-party provider written against this
guide. A provider opts in by defining the method; callers check
`isinstance(provider, DislikeCapableProvider)` and degrade quietly when it
is absent.

What `dislike` means is the service's business, and the docs must say so
rather than imply a shared feature. `ytmusic` sends a real thumbs-down
(`videos.rate` with `rating=dislike`; ratings are exclusive, so it also
clears an existing like). `spotify` **cannot** — the Spotify Web API has no
dislike endpoint, and the “Hide this song” control in the first-party
clients is not exposed to third-party apps — so it removes the track from
the user's library, the strongest negative it can honestly send. If you
add a provider whose service has no negative signal at all, implement
nothing: no `dislike` method is a truthful answer, and the discard flow
will simply leave that leg out.

### 6. Undo — take back the last like

The Windows tray host binds a third hotkey, `trigger.undo_hotkey`
(default `Ctrl+Shift+Alt+Z`, resolved by `resolve_undo_hotkey` in
`hosts/_common.py` the same way `remove_hotkey` is), and a tray item,
*Undo last like*. Both call `Pipeline.undo_last()`, which reverses the
effects of the last press, and only that press, for 10 s after it
(`undo_window_s`). The window closes after an undo, so a second undo
never reaches an older like. The settings window and `--setup` refuse an
undo hotkey that is the like or the remove hotkey; the tray host also
skips one that a hand-edited config puts there.

The pipeline reverses in the opposite order it acted: post-like actions
last to first, then the counter, then the like-destination playlist, then
the service's like. Each step is independent. A failed step is named in
the error notification and costs none of the others. The playlist and the
service like are reversed only when the press added them: a track that
was already liked, or already in the playlist, stays.

If your extension changes something outside the process, give it a
reverse:

| Extension point | Hook | Contract |
|-----------------|------|----------|
| `PostLikeAction` | `async undo(ctx)` | Gets the same `ctx` that `run` got. Reverses only what `run` recorded in `ctx.extras` under a key of its own. Called even when `run` raised, so record each effect as it happens. |
| `Storage` | `async undo_increment(user_id, track) -> int` | Reverses this instance's last `increment` for the key, once. Returns the count now stored. An undone first increment leaves no row, so the backfill flag still works. With nothing to reverse, raises `LookupError` and changes nothing. |
| `Storage` | `async undo_record_artist_track(user_id, artist_id, track_id) -> int` | Reverses this instance's last `record_artist_track` for the triple, once. Returns the artist's distinct-track count now stored. A record that added the track takes it back off; one that found it already counted changes nothing. With nothing to reverse, raises `LookupError` and changes nothing. |
| `MusicProvider` | `UnlikeCapableProvider.unlike(track)` | Optional protocol, checked like `DislikeCapableProvider`. Without it the like stays and the notification says so. |
| `PlaylistCapableProvider` | `UnfollowCapableProvider.is_following_artist` / `unfollow_artist` | Optional protocol. `follow_artist` asks before it follows, so an artist the user already followed stays followed. |

The three hooks are concrete methods whose default raises
`NotImplementedError`, so an extension written before undo existed keeps
working. The pipeline logs that as "not undoable" and does not count it
as a failure. When an effect cannot be taken back, raise
`NotImplementedError` yourself with the reason as the message. That
reason is the log line. `follow_artist` does this for a provider that
cannot unfollow, and for a storage that cannot reverse its artist-track
record; the unfollow still happens. A `PreLikeAction` has nothing to undo: it
only reads.

Shipped reverses: `archive_remove` adds the track back to the archive
(at the end; the API has no insert-at-position). `promote_to_best`
removes the track from *Best* only if this press added it.
`follow_artist` unfollows only the artists this press followed, and hands
each artist-track record the press made back to the storage, followed or
not. `like_cooldown` puts back the stamp the press replaced, so the track can
be liked again at once. `google_sheets_storage` takes one off the count
the sheet reads now, so a press another device made since is kept, but it
never writes a count below 0 (the phone's undo leaves a row at 0 too). A row the press created is blanked only while
its count is still the one the press wrote and it is still the last row of
the tab: a blank row inside the table could make the next append shift rows
that other devices have cached by number. Otherwise it changes nothing and
says so. On the ArtistTracks tab it blanks the row the press appended,
wherever it is now: that tab is a set that no device caches by row number,
and the phone's undo clears the same row.

## Adding an extension — checklist

1. Create `like_spotify/extensions/<your_domain>/__init__.py` with the
   concrete class and the matching top-level factory name (`TRIGGER`,
   `MUSIC_PROVIDER`, `STORAGE`, `PRE_LIKE_ACTION`, or
   `POST_LIKE_ACTION`).
2. Create `manifest.json` next to it. The required keys are
   `domain`, `extension_point`, `name`, `description`,
   `codeowners`, `requirements`, and `stage`.
3. Register the manifest in `pyproject.toml`'s
   `[tool.setuptools.package-data]` block so it ships in the wheel —
   discovery reads it at runtime, and a test fails if one is missing.
4. Configuration comes from `config.json` as keyword arguments to your
   factory (see *Anatomy of an extension*), so a declarative extension
   needs no edit to `hosts/_common.py`. Only when construction can't be
   expressed that way (an OAuth flow, a legacy config spelling, one
   factory serving two extension points) write a `_build_*` helper and
   register it in `_common.py`'s `_STORAGE_BUILDERS`,
   `PROVIDER_BUILDERS` or `_ACTION_EXTENSION_BUILDERS`. To prompt for it
   in the wizard, extend `like_spotify/hosts/_setup.py::do_setup`.
5. Tests under `tests/`. For `Storage`, drop your fixture into the
   parametrised contract suite (`tests/test_storage_contract.py`). For
   everything else, small async unit tests against the interface +
   one slice in `tests/test_pipeline.py` if the host wiring is novel.
6. If `run` (or `increment`) changes anything outside the process, add
   the reverse described in *Undo* above, or raise `NotImplementedError`
   from it with the reason it cannot be undone.

## Running tests

```bash
pip install -e .[dev]
pytest                  # all tests
pytest tests/test_pipeline.py -k storage   # one slice
flutter test            # the Dart half
```

The Kotlin half (`android/app/src/main/kotlin/…`) has JVM unit tests of its
own, under `android/app/src/test/kotlin/…`. They are plain JUnit — no
emulator, no Robolectric — so anything they cover has to be reachable without
an Android API; where the shipped code is tangled with one, the decision is
lifted into a class that is not (`SpotifyLibraryWrite` next to
`SpotifyLikeWorker` is the pattern to copy).

```bash
flutter build apk --debug --config-only   # once: writes android/gradlew
cd android && ./gradlew :app:testDebugUnitTest          # all Kotlin tests
cd android && ./gradlew :app:testDebugUnitTest --tests '*MediaEventPatternDetectorTest'
```

`android/gradlew` is gitignored — Flutter generates it — so the config step
comes first on a fresh clone. Calling `./gradlew` directly bypasses Flutter's
JDK resolution, so `JAVA_HOME` has to point at a JDK the Android Gradle Plugin
accepts (17 is what CI uses; Android Studio's bundled `jbr` works too). If it
points at something newer, the build fails with just the version number as the
message. Do not fix that by putting `org.gradle.java.home` in
`android/gradle.properties` — that file is committed, and a machine-specific
path there breaks every other checkout, CI included. `~/.gradle/gradle.properties`
is the place for a local override.

The HTML report of a failed run is written to
`build/app/reports/tests/testDebugUnitTest/index.html`. `MediaEventPatternDetector`
is the Kotlin twin of the Dart `SignalPatternMatcher`, and its tests
deliberately mirror `test/domain/services/signal_pattern_matcher_test.dart`:
change one side's behaviour and change the other's, or the pair silently drifts.

CI (`.github/workflows/ci.yml`) runs on push/PR to `main`: a `test` job
(Flutter analyze, `flutter test`, and the Kotlin `testDebugUnitTest`, ubuntu)
and a `pytest` job (windows, since the default host is Windows-bound). A PR
must also carry a linked issue in its body (`Closes #123`) or the `[no-issue]`
marker for trivial drive-bys — see `.github/workflows/pr-body-check.yml`.

## Code review gate

Every PR to `main` needs a green `verify-verdict` check. It is decided from
review *evidence*, not from a comment. The shape of this gate is the locked one
from jarvis: see section 3 of [`docs/reference/github-repo-setup.md`](https://github.com/Osasuwu/jarvis/blob/main/docs/reference/github-repo-setup.md#the-code-gate-rule-review-evidence-1964),
"The `code-gate` rule: Review evidence". What is specific to this repo is described
in this section:

- `code-review.yml` runs an LLM reviewer on the PR and uploads a
  `review-evidence-<attempt>` artifact (`review-evidence.json`, stamped with
  the PR's head SHA and base branch), one per run attempt, never overwritten.
  It never decides anything itself. The reviewer's tool subprocesses run with
  their environment scrubbed of secrets, which needs bubblewrap: the job
  installs it and fails at that step, by name, if it cannot (#240). The same
  step removes `/run/podman`: while the CLI cannot resolve the socket's path
  there, no sandboxed command starts in a read-only workspace (#228).
- The reviewer's boundary is that same bubblewrap, in three parts (#228). Its
  Bash runs in the sandbox set by `.github/review-sandbox.json`, whose
  `denyWrite` is exactly `/home`, `/opt`, `/var` and `/run`. `/home` covers the
  workspace, the runner's temp directory with the trusted copies and the
  workflow command files, the downloaded actions, `~/.claude` and the Homebrew
  tree the runner's user owns in `/home/linuxbrew`; `/opt` holds the node those
  actions run on. The rest of what the CLI opens stays writable from inside:
  `/tmp`, on purpose, and `/mnt` and `/root`, where the canary's last step shows
  the runner's user writes nothing. `/usr/local/bin` is
  writable by that user but is not in what the CLI opens, so the sandbox holds
  it read-only. The list is a denylist against the CLI's own allowance, which
  the CLI can change, so the canary below reads that allowance from its run and
  fails on anything new. The job fails if the sandbox cannot start, and
  `check-sandbox` fails it if the sandbox died at setup, which the action itself
  reports as a success. The `Edit` grant on `.review/findings.json` is its only write to the
  workspace, and that file is read only as data. The env scrub, with the PID
  namespace it runs in, keeps secrets out of its subprocesses. The
  `--allowed-tools` and `--disallowed-tools` lists are no part of it: they match
  command text and only steer the reviewer. The steps after the reviewer run
  the copies made before it under the runner's temp directory, inside the
  denied `/home`, and actions on the runner's node under `/opt`, also denied.
  `check-tree` fails a run that left any changed, new or ignored file in the
  workspace. `/tmp` is the one place both attempts can write: no later step runs
  code from it, and what the first reviewer leaves there reaches the second as
  data, no more trusted than the PR.
- `review-sandbox-canary.yml` runs a real reviewer on the PR's copy of those
  files, since a change to them never meets the review workflow's own run, and
  a run on a developer machine shows nothing about bubblewrap.
  One job has it attempt `git --output` writes the sandbox must refuse, in the
  workspace, across the runner's home, in `/home/linuxbrew/.linuxbrew` and
  beside what `/opt`, `/var` and `/run`
  hold, a `docker version` on `/run/docker.sock` it must refuse too, a write
  into `/tmp` and an `api.github.com` call it must allow, and runs
  `check-sandbox` on its log. A trusted step first confirms each refused target
  works outside the sandbox, so a refusal cannot pass on a path that was never
  writable. An image that drops `/home/linuxbrew/.linuxbrew` fails that step,
  which is the intended result: the attack would prove nothing there, so it has
  to move. The job's last step fails, listing the paths, if the runner's user
  can write anything inside the allowance the run's own debug log names and
  outside the denied roots and `/tmp`, or can replace a `PATH` directory, node
  runtime or binary a later step runs from inside it. It prints the mode of any
  path there it could not read, and fails if that user can search one, since
  what the path holds is then reachable and the walk did not see it. The other
  job has no bubblewrap and must fail.
- `code-gate-verdict.yml` runs from the **default branch** (it never checks out
  PR code), reads the artifacts of the review runs bound to the head SHA and
  posts `verify-verdict` as the `osasuwu-ci` GitHub App, on every PR event, when
  a review run completes, and once a day for every open PR into `main`. The rule and its
  provenance checks live in `.github/scripts/code_gate_verdict.py`; a PR cannot
  change the verdict that judges it.

`verify-verdict` is green when a successful review run for the head SHA carries
a non-blocking artifact and no run for that SHA is blocking, or when every
changed file is cosmetic. It is red when the reviewer declines to run, an
artifact is missing or expired, or a finding blocks. The check's summary names
the reason and the fix. When a finding blocks, the summary also lists each
blocking finding — its class, file and the reviewer's description — per review
attempt; it is bounded in size, and when it cuts a description or drops
findings it says so and points to the `review-evidence-<attempt>` artifact,
which holds the full list. The description is for humans: it decides nothing,
and a finding without one still blocks. A blocking artifact stays in force for its commit
even if a later run, or a re-run of the same run, for that SHA is clean, and
even if the re-run failed or was cancelled, and after the artifact itself is
gone (a re-run deletes the earlier attempts' artifacts, and every artifact
expires): the verdict records what it has read for the SHA in its own
`verify-verdict` check run, which nobody else can write and which never
expires. A review attempt that succeeded but whose artifact was gone before the
verdict read it is red as `evidence-unobserved` for the same reason: it may
have been blocking. Either way the fix is a new commit. An
artifact the verdict could not download stays red, whatever else is clean,
until the verdict job is re-run and reads it. Every other red (missing,
expired or malformed evidence) clears as soon as a run for the same SHA comes
back clean.

**Expiry.** Review evidence is kept 90 days, and nothing happens on the PR when
it expires, so the verdict workflow also runs on a daily schedule
(05:23 UTC) and re-decides the head of every open PR into `main` (#231). A PR
whose only evidence has expired goes red as `evidence-expired` within a day of
the expiry, with no push and no dispatch; a push or a fresh dispatch clears it.
That bound is a day plus however late GitHub starts the scheduled run (it may
delay it under load), and GitHub disables a repository's schedules after 60
days without activity. A sweep over more than 256 open PRs (one job per PR)
fails, sweeping none, and says so in its run.

**Listing caps.** The verdict reads several paginated listings: the PR's
files, the open PRs, the review runs, each run's artifacts and the commit's
check runs. Each has a cap, and a listing that reaches its cap with its last
page full is red as `listing-truncated`, naming the listing, never decided on
the part that was read (#237). When the truncated listing is the commit's check
runs, the verdict also posts a new red check, since its own earlier check may be
among those it did not read. Dispatched review runs are listed
from 35 days before the PR was opened (a dispatch needs the PR to exist, and a
run lives at most 35 days), so other PRs' older dispatches cannot push a PR's
own past the cap of 1000 runs; more than 1000 dispatches in that window is red
too.

**Which runs count.** A `pull_request` review run counts for the PR it lists
into `main`. If it also lists an open PR into another base on the same commit,
it may have run that branch's copy of the review workflow, so it is evidence
for no PR and the summary says so; a blocking artifact it carries still
sticks. Close or retarget the other PR, or have a maintainer re-dispatch. A
dispatched run counts for the PR number and SHA in its title only when the
commit it ran from is `main`'s tip or one of its ancestors (#241), so it keeps
counting after `main` moves on, and a dispatch from any other ref counts for
nothing.

**PRs into other bases.** Only a PR into `main` gets a `verify-verdict`, so
the `pull_request` review run of a PR into another base skips the reviewer
(`base-not-default`), unless an open PR into `main` has the same head commit,
whose verdict reads that run (#234). The
check belongs to the commit, so two open PRs into `main` with the same head
commit are red with `shared-head` until one is closed or gets its own commit
(#230).

**Cosmetic** (no review needed): `docs/**` markdown and images except
`docs/reference/**`, the root `README.md`, `SECURITY.md`,
`THIRD_PARTY_LICENSES` and the licence files `LICENSE`, `LICENSE.md`,
`LICENSE.txt`, `LICENSE-APACHE` and `LICENSE-MIT` (by exact name), and
png/jpg/gif/webp images anywhere. Everything else,
including `docs/index.html` and `docs/style.css`, is code.

**Gate machinery.** A PR that touches `code-review.yml`,
`code-gate-verdict.yml`, `code_gate_verdict.py`, `.github/review-sandbox.json`
or anything under `.github/actions/` is always red: its own review cannot be trusted, it is the
thing under change. Its review run skips the reviewer (`gate-machinery`), since
no evidence could clear it (#234). The maintainer unblocks it by an admin-merge after a
review of the final SHA in a fresh session. This is the only sanctioned
bypass; a second admin-merge around the same gate means the gate is fixed
instead.

**Fork and Dependabot PRs** get no automatic review (their runs carry no
secrets), so `verify-verdict` stays red with a remediation message. A
maintainer reads the diff, then dispatches the review for exactly that commit:

```bash
gh workflow run code-review.yml --ref main -f pr_number=<N> -f head_sha=<full 40-char sha>
```

The dispatch runs in the `untrusted-review` environment and counts only for
that SHA, and only from `--ref main`; a later push needs a fresh dispatch. Dependabot PRs (grouped, monthly)
take the same path. A PR whose fork was deleted has no head repository to read
the change from: its review, dispatched or not, skips with `head-repo-deleted`
(#233), so it cannot pass the gate; close it.

**One-time repository setup** (maintainer): install the `osasuwu-ci` GitHub App
on the repo; create the `code-gate-verdict` and `untrusted-review`
environments (deployments restricted to `main`); add the secrets
`GATE_APP_ID` and `GATE_APP_PRIVATE_KEY` (the App) and
`CLAUDE_CODE_OAUTH_TOKEN` (the reviewer); in branch protection require
`verify-verdict` bound to the App's app id, with `strict: true`.

## Signing an Android release

Day to day you need none of this: with no `android/key.properties` present,
`flutter build apk --release` signs with the per-machine debug key and says so.
That is fine for testing on your own phone and it is what CI does.

It is *not* fine for anything you hand to someone else. A debug key is
generated per machine, so an APK signed with yours can never be upgraded in
place by a build signed anywhere else — including the next official release.

To produce a publishable APK, generate a keystore once:

```bash
keytool -genkey -v -keystore ../like-current-song.jks \
  -keyalg RSA -keysize 2048 -validity 10000 -alias like-current-song
```

Then copy `android/key.properties.example` to `android/key.properties` and fill
in `storeFile`, `storePassword`, `keyAlias`, `keyPassword`. Both the keystore
and that file are gitignored, and nothing reads them but Gradle.

**Keep the keystore.** Losing it means every existing install is stranded on
the version it has: the only way forward is a new application ID, which reads
as a different app. Back it up somewhere that is not this repository and not
the machine you build on.

Gradle warns which key it used whenever a release is assembled, but
`flutter build` hides Gradle's output, so before publishing anything check the
artifact itself:

```bash
apksigner verify --print-certs build/app/outputs/flutter-apk/app-release.apk
```

A debug-signed APK names `CN=Android Debug, O=Android, C=US`. Anything you
publish must not.

## Releasing the Windows exe

`LikeCurrentSong.exe` is the desktop app for people without Python: one
windowed file with every extension and the YouTube Music extra inside. It is
published the same way as the APK, by hand, from a Windows machine:

```bash
pip install -e .[dev,ytmusic]
python tools/build_exe.py
```

That builds `dist/LikeCurrentSong.exe` from `tools/LikeCurrentSong.spec`, runs
the bundle check (`tools/check_bundle.py`), and prints the file's SHA-256.
Attach the exe to the GitHub Release and paste the SHA-256 into the release
notes. The README tells users to compare it with `Get-FileHash`.

**The exe goes to strangers, so it carries no credentials.** Everyone enters
their own Spotify or Google app in Settings. The bundle check fails the build
when the archive holds a `.env`, a token or `config.json`, a keystore, or a
filled-in client secret or refresh token, so a build made on your own machine,
with your own `~/.like_spotify/` next to it, can't leak it by accident. It also
fails when an extension package or a lazily imported module (the Settings
window, SMTC, Tk) is missing from the archive, since that would only show up
on a user's machine. CI builds the exe on every PR, runs the same check, and
smoke-tests it with `--config` and `--self-check`.

A new extension needs nothing extra: the spec collects every `like_spotify`
submodule and every `manifest.json`, and the check requires every extension
folder it finds. A new *third-party* dependency that is imported lazily does
need a line, in the spec's `hiddenimports` and in `LAZY_MODULES` in
`check_bundle.py`.

The exe isn't code-signed, so SmartScreen warns on first launch; UPX is off
because packed executables trip antivirus heuristics.

## Conventions

- **One Spotify development-mode app per developer.** Spotify limits each
  developer to a single Development Mode Client ID, allows at most 5
  allowlisted users on it, and requires the app owner to hold Spotify Premium
  for the app to function at all. So don't plan on a throwaway Spotify app per
  branch or per test account: reuse your one client ID for phone and desktop,
  and add any account you test with under **Settings → User Management** in
  the dashboard — a missing account gets 403s *after* a successful login. See
  [README](README.md#1-spotify-developer-app).
- Cross-platform helpers in `hosts/_common.py` (config I/O, builder
  registries) and `hosts/_setup.py` (the wizard); OS-bound side effects
  in `hosts/<platform>/` (or `hosts/_stub.py`). **No `winreg` / `winsound` / `ctypes.windll`
  outside `hosts/windows/`.**
- Each `PostLikeAction` is independent — a failure must not abort the
  chain (see `like_spotify/core/pipeline.py`).
- "Abstractions need two real implementations" — when you add an
  interface, also ship the second concrete impl (or wait until you
  have a second use case in hand).
- Issues drive scope; the design lives in issue bodies. Decisions live
  in commit messages and the design docs under `docs/design/`.
- **No real Spotify data in AI tools.** From 2027-01-07 Spotify's Developer
  Terms (IV.4) allow an AI-assisted development tool to receive only
  Spotify's documentation, sample material and API definitions. This repo is
  written with Claude Code and every PR is read by an AI reviewer, so no real
  Spotify user data goes into a session, an issue, a PR, a commit or a test:
  no IDs from a real account (tracks, artists, playlists, users), no tokens,
  no counter-sheet contents, nothing from `~/.like_spotify/`, `logs/` or a
  device's logcat. Use synthetic IDs that are visibly made up (`trk-42`,
  `SyntheticTrackId000001`), and swap real IDs out of a log before you paste
  it. The same applies to any AI tool you use on your own contribution. The
  tools this repo uses, and their data settings, are listed in
  [docs/reference/ai-tools.md](docs/reference/ai-tools.md).
