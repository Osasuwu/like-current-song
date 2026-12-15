# AGENTS.md — Like Current Song

## What this is

Two halves that share Spotify state and a cross-device like counter:

- **Android** (Flutter + Kotlin, `lib/` + `android/`) — listens for media button
  patterns (e.g. pause-play) and triggers Spotify actions: like current track,
  manage playlists, follow artists.
- **Desktop** (Python, `like_spotify/`) — a *pluggable framework* with five
  extension points (`Trigger`, `MusicProvider`, `Storage`, `PreLikeAction`,
  `PostLikeAction`). Each extension is a folder under `extensions/` with a
  `manifest.json`; `hosts/_extensions.py` discovers them from those
  manifests at startup (#144). The registries in `hosts/_common.py` are
  the fallback for the shipped extensions, whose construction isn't
  declarative (OAuth, legacy config keys, the cooldown pair).
  Default flavor: Windows tray host + global hotkey; `_stub.py` CLI fallback
  on macOS/Linux.

Repo: `Osasuwu/like-current-song` — **public**. Public repo = production
quality: no local hacks, no "works for me".

**Status**: feature-complete through v1.1.0, maintenance mode — lower priority
than redrobot and jarvis. No advanced protocols (PM dispatch, parallel work)
needed. Standard agent practices apply.

## Tech stack

### Android
- **Framework**: Flutter (Dart) — Android-only, other platforms are stubs
- **State management**: Riverpod (`StateNotifier<AppState>`)
- **Architecture**: Clean Architecture — domain / data / presentation layers
- **Native**: Kotlin — foreground service, notification listener, broadcast receivers
- **Auth**: Spotify OAuth 2.0 (PKCE flow)
- **Storage**: SharedPreferences + FlutterSecureStorage (tokens)

### Desktop
- **Language**: Python 3.11+, packaged via `pyproject.toml` (`like-current-song`)
- **Architecture**: ABCs in `core/`, implementations in `extensions/`, OS-bound
  side effects confined to `hosts/<platform>/`
- **Counters**: a Google Sheet the user owns, switched on by
  `storage.backend` (`sheets` / `none`) in `~/.like_spotify/config.json`.
  Supabase was removed after v1.1.0; a config still naming it resolves to no
  counter with a one-line notice (`_RETIRED_BACKENDS` in `hosts/_common.py`).
- **Config/tokens**: `~/.like_spotify/` (`config.json`, `spotify_token.json`,
  `google_token.json`)

## Architecture

```
lib/
├── core/              # Constants, shared utilities
├── domain/            # Business logic (pure, no deps)
│   ├── entities/      # TriggerConfig, SpotifyAuthState, AppLog
│   ├── services/      # SignalPatternMatcher (spec only — see below)
│   └── repositories/  # Interface contracts
├── data/              # Implementations
│   ├── spotify/       # SpotifyClient, token store, music service repo
│   ├── settings/      # SharedPrefs settings repo
│   └── platform/      # Android MethodChannel bridge
└── presentation/
    ├── state/         # AppController (StateNotifier), providers
    ├── screens/       # 7 screens (main, trigger config, logs, etc.)
    └── widgets/       # Reusable UI components

like_spotify/
├── core/                 # Pure interfaces — no I/O, no platform code
├── extensions/           # Pluggable impls (spotify, ytmusic,
│                         #   tray_hotkey_trigger, one_shot_cli_trigger,
│                         #   volume_button_trigger, google_sheets_storage,
│                         #   archive_remove, promote_to_best,
│                         #   follow_artist, like_cooldown)
├── hosts/
│   ├── settings/         # Settings window (model.py + window.py)
│   ├── windows/          # Resident tray + global hotkey + autostart
│   ├── _stub.py          # macOS / Linux CLI fallback (like-once only)
│   ├── _common.py        # Config I/O + storage/action builder registries
│   └── _setup.py         # Interactive `--setup` wizard
└── samples/              # Alt-flavor examples

android/app/src/main/kotlin/.../
├── MediaButtonForegroundService.kt  # Background service
├── MediaEventPatternDetector.kt     # Pattern matching — the live one
├── SpotifyLikeWorker.kt             # WorkManager job
├── PlaybackNotificationListenerService.kt
├── BootCompletedReceiver.kt
├── MainActivity.kt
└── AppConstants.kt
```

## Commands

```bash
flutter pub get           # Install dependencies
flutter analyze           # Lint check
flutter test              # Run all tests
flutter test --coverage   # Run tests with coverage
flutter build apk --release                                         # Build APK (credentials typed in-app)
flutter build apk --release --dart-define-from-file=.env            # …or seed credentials from .env

pip install -e .[dev]     # Desktop: install with dev extras
pytest                    # Desktop: run Python tests
like-current-song --setup # Desktop: interactive config wizard
```

## Key files

| What | Where |
|------|-------|
| Entry point | `lib/main.dart` |
| State machine | `lib/presentation/state/app_controller.dart` |
| Core algorithm (the one that runs) | `android/.../MediaEventPatternDetector.kt` |
| Core algorithm, executable spec (Dart twin, not run at trigger time) | `lib/domain/services/signal_pattern_matcher.dart` |
| Spotify OAuth | `lib/data/spotify/spotify_client.dart` |
| Repository interfaces | `lib/domain/repositories/` |
| Android service | `android/.../MediaButtonForegroundService.kt` |
| Constants | `lib/core/app_constants.dart` |
| Desktop interfaces | `like_spotify/core/` |
| Desktop pipeline | `like_spotify/core/pipeline.py` |
| Desktop builder registries | `like_spotify/hosts/_common.py` |
| Setup wizard | `like_spotify/hosts/_setup.py` |

## Testing

- Framework: `flutter_test` + `mocktail`
- Tests mirror source structure: `test/domain/`, `test/data/`, `test/presentation/`
- Domain layer tests are pure (no mocks needed)
- Data/state layer tests mock repository interfaces with `mocktail`
- Run: `flutter test`

Kotlin:

- Framework: plain JUnit under `android/app/src/test/kotlin/` — no emulator, no
  Robolectric, so anything covered has to be reachable without an Android API
- Run: `flutter build apk --debug --config-only` once (it writes the gitignored
  `android/gradlew`), then `cd android && ./gradlew :app:testDebugUnitTest`.
  A direct `gradlew` run needs `JAVA_HOME` on a JDK the AGP accepts (17 in CI);
  never pin it with `org.gradle.java.home` in the committed `gradle.properties`
- `MediaEventPatternDetector` is the Kotlin twin of the Dart
  `SignalPatternMatcher`; the two test files mirror each other on purpose

Desktop:

- Framework: `pytest` + `pytest-asyncio`, tests under `tests/`
- `Storage` impls join the parametrised contract suite in
  `tests/test_storage_contract.py` — seven shared invariants for free
- Run: `pytest`

The test-quality rule is [`docs/reference/test-quality.md`](docs/reference/test-quality.md):
read it before adding, changing, deleting or reviewing any test, in any of the three
runners. Every added or changed test gets a mutation probe against the production file,
recorded in the PR's `## Testing`.

CI (`.github/workflows/ci.yml`) runs all three: a `test` job (Flutter analyze,
`flutter test`, then the Kotlin `testDebugUnitTest`, ubuntu) and a `pytest` job
(Windows).

## Merge rules

`main` is branch-protected. Merging is gated by five required checks, enforced by branch
protection with no cooperation from the author:

- `test` (Flutter analyze, `flutter test`, Kotlin unit tests) and `pytest` (desktop, Windows);
- `verify-verdict`, the code-review verdict on the PR head;
- `require-linked-issue` (`Closes #N` or the `[no-issue]` marker);
- `waiting-human-review`, the merge hold: red while a review request is pending or while
  the `waiting-human-review` label is on the PR (a solo developer cannot request a review
  from themselves, so the label is how a hold is placed).

Rules:

- **Drafts are the manual hold.** GitHub will not merge a draft; keep a PR in draft while
  a person's attention is owed. Mark it ready only when it is content-complete.
- **A PR whose Risk Assessment is HIGH or CRITICAL gets the `waiting-human-review` label
  at creation** (applied by the author; no check applies it) and is merged only by the
  maintainer. Only a human removes that label.
- **The repo has no auto-merge** (`allow_auto_merge` is off). Once every required check is
  green, the merge is a plain `gh pr merge --squash`, never `--auto`.
- **Never push to `main`.** Branch and PR, always.
- **`gh pr merge --admin` is the maintainer's alone**, run in a plain terminal, and only
  when every other required check is green. It is sanctioned in exactly one case: a
  *review-blind* PR, one that touches the gate machinery (see "Gate machinery" in
  `CONTRIBUTING.md`), after a review of the final SHA in a fresh session. It is the only
  sanctioned bypass; a second admin-merge around the same gate means fix the gate, and a
  gate that merely inconveniences is not a case. Agents never run it: they stop and name
  the carve-out.
- A gate that cannot run is not a gate that passed: mark such a PR review-blind instead of
  treating a missing review as a pass.

## Spotify setup

Requires a Spotify Developer App:
1. Create app at https://developer.spotify.com/dashboard
2. Set redirect URI: `likespotify://auth-callback` (fixed — it is the Android
   intent filter, exposed as `AppConstants.spotifyRedirectUri`)
3. Paste the Client ID into the app, under *Connected services* → Spotify
   credentials. It is kept in `FlutterSecureStorage` under `spotify_client_id`
   and read lazily, so a prebuilt APK works.
4. Optional shortcut for your own builds: copy `.env.example` to `.env` and
   build with `--dart-define-from-file=.env`. Those values only *seed* a store
   that has never been written; whatever the UI saved wins afterwards
   (`_seedCompileTimeCredentials` in `lib/main.dart`).

## Real Spotify data stays out of AI tools

Spotify Developer Terms IV.4 (from 2027-01-07): an AI tool may receive Spotify's
documentation, sample material and API definitions, nothing else of Spotify's.
This session and the CI reviewer are AI tools, so:

- Never read or ask for real Spotify user data: track, artist, playlist or user
  IDs from a real account, tokens, the counter sheet's contents,
  `~/.like_spotify/`, `logs/`, logcat or other device logs. The CI reviewer
  reads issues, PRs and commits, so none of it goes there either.
- Tests, fixtures and docs use synthetic IDs that are visibly made up
  (`trk-42`, `SyntheticTrackId000001`), never one copied from a real response,
  not even a public catalogue track.
- Debugging from a device: the owner replaces IDs and tokens with synthetic
  ones before a log or response reaches a session, an issue or a test.
- The tools in use and their data settings are listed in
  [`docs/reference/ai-tools.md`](docs/reference/ai-tools.md), the IV.4.3
  disclosure. A new AI tool is added there in the PR that brings it in.

## OSS conventions

Public repo — outside contributors are a real audience:

- `CONTRIBUTING.md` is the plugin-author guide; keep it true when seams change.
- `CHANGELOG.md` (Keep a Changelog) gets an `Unreleased` entry per user-facing
  change; release notes are derived from it.
- Security problems go through GitHub private advisories, never a public issue
  (`SECURITY.md`).
- PRs need a linked issue in the body (`Closes #N`) or the `[no-issue]` marker —
  enforced by `.github/workflows/pr-body-check.yml`.
- Issue labels use the `domain:android` / `domain:desktop` / `domain:backend`
  axis plus `area:docs` / `area:quality`.
