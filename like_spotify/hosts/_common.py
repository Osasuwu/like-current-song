"""Cross-platform host helpers shared by every host implementation.

Hosts (windows / _stub / future macos+linux) compose the same pipeline:
config + provider + storage + post-action chain. The differences are the
runtime shell (tray vs CLI vs systemd) and the OS-bound side effects
(autostart, single-instance, native beep). Everything else lives here so
the host modules stay thin and platform-pure.

Slice history:
    #21 — extracted from the original tray launcher.
    #27 — split out of `hosts/tray.py` so `_stub.py` (mac/linux CLI)
          can share the same setup / config code without dragging in
          winreg / winsound / pystray.
    #58 — storage backends and action-chain extensions moved from
          hand-written if/elif chains to registries (`_STORAGE_BUILDERS`,
          `_ACTION_EXTENSION_BUILDERS`); the interactive setup wizard
          moved out to `hosts/_setup.py`.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Callable

from like_spotify.auth import google as google_auth
from like_spotify.core.actions import PostLikeAction, PreLikeAction
from like_spotify.core.music_provider import (
    DislikeCapableProvider,
    PlaylistCapableProvider,
)
from like_spotify.core.pipeline import (
    LIKE_DESTINATIONS,
    NATIVE,
    DiscardPipeline,
    FeedbackFn,
    LikeDestination,
)
from like_spotify.core.storage import Storage
from like_spotify.extensions.one_shot_cli_trigger import (
    TRIGGER as make_one_shot_cli_trigger,
)
from like_spotify.extensions.archive_remove import (
    POST_LIKE_ACTION as make_archive_remove_action,
)
from like_spotify.extensions.follow_artist import (
    POST_LIKE_ACTION as make_follow_artist_action,
)
from like_spotify.extensions.google_sheets_storage import (
    STORAGE as make_google_sheets_storage,
)
from like_spotify.extensions.like_cooldown import (
    DEFAULT_MINUTES as DEFAULT_LIKE_COOLDOWN_MINUTES,
    build_like_cooldown,
)
from like_spotify.extensions.min_duration import (
    DEFAULT_MIN_SECONDS as DEFAULT_MIN_DURATION_SECONDS,
    PRE_LIKE_ACTION as make_min_duration_action,
)
from like_spotify.extensions.promote_to_best import (
    POST_LIKE_ACTION as make_promote_to_best_action,
)
from like_spotify.extensions.spotify import MUSIC_PROVIDER as make_spotify_provider
from like_spotify.extensions.ytmusic import MUSIC_PROVIDER as make_ytmusic_provider
from like_spotify.hosts import _extensions

# Second hotkey: remove the current track from the archive playlist WITHOUT
# liking it. Distinct from DEFAULT_HOTKEY (the like trigger). The desktop can
# bind arbitrarily many triggers; headphones are limited to one media-button
# pattern, so this is desktop-only by design.
DEFAULT_REMOVE_HOTKEY = "ctrl+shift+alt+q"

# Third hotkey (#270): take back the last like within the undo window.
DEFAULT_UNDO_HOTKEY = "ctrl+shift+alt+z"

# Beep loudness (0.0-1.0) for the synthesized tray tone (#53). Tuned down
# from the tone's initial full-scale level, which was audible but jarring
# for a hotkey confirmation played over whatever's already in the speakers.
DEFAULT_FEEDBACK_VOLUME = 0.25

# ── Paths ──────────────────────────────────────────────────────────────


def _config_dir() -> Path:
    return Path.home() / ".like_spotify"


CONFIG_FILE = _config_dir() / "config.json"
SPOTIFY_TOKEN_FILE = _config_dir() / "spotify_token.json"
GOOGLE_TOKEN_FILE = _config_dir() / "google_token.json"
YOUTUBE_TOKEN_FILE = _config_dir() / "youtube_token.json"
LIKE_COOLDOWN_FILE = _config_dir() / "like_cooldown.json"
FOLLOWED_ARTISTS_FILE = _config_dir() / "followed_artists.json"
PROMOTED_TRACKS_FILE = _config_dir() / "promoted_tracks.json"


def load_config() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(cfg: dict) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


# ── End-user terms (#324) ──────────────────────────────────────────────
#
# Spotify Developer Terms V.11: users accept an end-user agreement naming
# Spotify as third-party beneficiary before they sign in. The acceptance is
# kept in config.json as {"terms": {"accepted_version", "accepted_at"}};
# only the version decides, so a new version of the page asks again.

TERMS_URL = "https://osasuwu.github.io/like-current-song/terms.html"

#: The `terms-version` meta of docs/terms.html, and the Android app's
#: `AppConstants.termsVersion`; tests/test_terms_version_parity.py keeps
#: the three equal.
TERMS_VERSION = "2026-12-14"


class TermsNotAcceptedError(ValueError):
    """A Spotify sign-in was asked for before the current terms were accepted."""

    def __init__(self) -> None:
        super().__init__(
            "accept the Terms of Service before signing in to Spotify "
            f"(read them at {TERMS_URL})"
        )


def terms_accepted(cfg: dict) -> bool:
    terms = cfg.get("terms")
    return isinstance(terms, dict) and terms.get("accepted_version") == TERMS_VERSION


def record_terms_acceptance(cfg: dict) -> None:
    """Mark the current terms version as accepted in `cfg`, in place."""
    cfg["terms"] = {
        "accepted_version": TERMS_VERSION,
        "accepted_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }


# ── Storage / provider builders ────────────────────────────────────────


def _build_sheets_storage(cfg: dict) -> Storage | None:
    sheets = cfg.get("sheets", {}) if isinstance(cfg.get("sheets"), dict) else {}
    sid = sheets.get("spreadsheet_id") or os.environ.get(
        "GOOGLE_SHEETS_SPREADSHEET_ID", ""
    )
    if not sid:
        return None
    try:
        token_provider = google_auth.make_token_provider(GOOGLE_TOKEN_FILE)
        return make_google_sheets_storage(
            spreadsheet_id=sid,
            token_provider=token_provider,
        )
    except Exception:
        return None


# Backend name → hand-written builder, for the shipped backend only: it reads
# an env-var fallback and the Google token file, which no manifest describes.
# Any other backend is found by its manifest (`_extensions`) and needs no
# entry here (#144).
_STORAGE_BUILDERS: dict[str, Callable[[dict], Storage | None]] = {
    "sheets": _build_sheets_storage,
}

# Backends this desktop half used to ship and no longer does. They resolve
# like any other unknown backend (None — likes keep working, nothing is
# counted), but we name them on stderr so a user upgrading into the removal
# is told what happened instead of quietly losing their counter.
_RETIRED_BACKENDS: dict[str, str] = {
    "supabase": (
        "The Supabase counter backend was removed. Likes still work, but "
        "nothing is being counted — re-run `like-current-song --setup` and "
        "pick the Google Sheets backend to get your counter back."
    ),
}


def build_storage(cfg: dict) -> Storage | None:
    """Return the configured Storage impl, or None when none is wired.

    Selection (set in `cfg["storage"]["backend"]`):
        - "sheets"   → GoogleSheetsStorage, backed by tokens persisted
          in `GOOGLE_TOKEN_FILE` (refreshed automatically).
        - any other name an installed storage extension's manifest selects
          by (`config_key`, default its `domain`) → built from the
          `cfg[<name>]` block, see `_extensions.build`.
        - "none" / missing / unknown → None. Pipeline treats `None` as
          "counter silently unavailable" — AC #22 says like still succeeds.

    A config still naming a retired backend (`supabase`) is *not* an error:
    it takes the `None` path like any unknown name, with a one-line note on
    stderr pointing at `--setup`. Crashing here would take the like flow
    down with the counter, which is exactly what AC #22 forbids.
    """
    backend = (cfg.get("storage", {}) or {}).get("backend", "")

    retired = _RETIRED_BACKENDS.get(backend)
    if retired:
        print(f"Like Current Song: {retired}", file=sys.stderr)
        return None

    builder = _STORAGE_BUILDERS.get(backend)
    if builder:
        return builder(cfg)
    ext = _extensions.find(("storage",), backend)
    if ext is None:
        return None
    return _extensions.build(ext, cfg.get(backend), config_dir=CONFIG_FILE.parent)


def resolve_archive_playlist_name(cfg: dict) -> str:
    """The configured Discover Weekly archive playlist name, or "".

    Single source of truth for both the like-flow `ArchiveRemoveAction`
    and the discard hotkey's `DiscardPipeline` — they curate
    the *same* playlist, so they must read the same key. Honors the
    `actions.archive_remove.enabled = false` opt-out (returns "" when off).
    """
    nested = cfg.get("actions") if isinstance(cfg.get("actions"), dict) else {}
    archive_cfg = (
        nested.get("archive_remove")
        if isinstance(nested.get("archive_remove"), dict)
        else {}
    )
    if not archive_cfg.get("enabled", True):
        return ""
    return (
        archive_cfg.get("playlist_name")
        or nested.get("archive_playlist_name")
        or cfg.get("archive_playlist_name")  # legacy flat key
        or ""
    )


# An action-extension builder takes (cfg, storage) and returns whichever
# half(s) of the chain it contributes — either can be None.
_ActionChainBuilder = Callable[
    [dict, "Storage | None"], "tuple[PreLikeAction | None, PostLikeAction | None]"
]


def _build_like_cooldown_actions(
    cfg: dict, _storage: Storage | None
) -> tuple[PreLikeAction | None, PostLikeAction | None]:
    """Build the like-cooldown gate + recorder from one shared `_CooldownStore`.

    `actions.like_cooldown.minutes` (default 10), opt-out via
    `actions.like_cooldown.enabled = false`. Both halves come from a single
    `build_like_cooldown` call so the gate and recorder are structurally
    coupled to the same store, rather than each independently constructing
    (and silently diverging on) their own.
    """
    nested = cfg.get("actions") if isinstance(cfg.get("actions"), dict) else {}
    cooldown_cfg = (
        nested.get("like_cooldown") if isinstance(nested.get("like_cooldown"), dict) else {}
    )
    if not cooldown_cfg.get("enabled", True):
        return None, None
    try:
        return build_like_cooldown(
            LIKE_COOLDOWN_FILE,
            minutes=int(cooldown_cfg.get("minutes", DEFAULT_LIKE_COOLDOWN_MINUTES)),
        )
    except Exception:
        return None, None


def _build_min_duration_actions(
    cfg: dict, _storage: Storage | None
) -> tuple[PreLikeAction | None, PostLikeAction | None]:
    """Build the opt-in minimum-duration gate (#73).

    Off unless `actions.min_duration.enabled` is truthy;
    `actions.min_duration.min_seconds` sets the threshold (default 30).
    A missing or `enabled: false` block builds nothing, so an existing
    config gains no new rule on upgrade. Hand-built rather than left to
    manifest discovery because discovery builds an action when its block is
    missing; this rule has to be opt-in.
    """
    nested = cfg.get("actions") if isinstance(cfg.get("actions"), dict) else {}
    duration_cfg = (
        nested.get("min_duration")
        if isinstance(nested.get("min_duration"), dict)
        else {}
    )
    if not duration_cfg.get("enabled", False):
        return None, None
    try:
        gate = make_min_duration_action(
            min_seconds=int(
                duration_cfg.get("min_seconds", DEFAULT_MIN_DURATION_SECONDS)
            )
        )
    except Exception:
        return None, None
    return gate, None


def _build_archive_remove_actions(
    cfg: dict, _storage: Storage | None
) -> tuple[PreLikeAction | None, PostLikeAction | None]:
    archive_name = resolve_archive_playlist_name(cfg)
    if not archive_name:
        return None, None
    try:
        return None, make_archive_remove_action(playlist_name=archive_name)
    except Exception:
        return None, None


def _build_promote_to_best_actions(
    cfg: dict, _storage: Storage | None
) -> tuple[PreLikeAction | None, PostLikeAction | None]:
    nested = cfg.get("actions") if isinstance(cfg.get("actions"), dict) else {}
    # `promote_to_best_of` is what this block was called up to v1.1.0; it is
    # still read so an existing config keeps working, and only the current name
    # is ever written back (see the settings window's `_write_action`).
    best_cfg = next(
        (
            nested[key]
            for key in ("promote_to_best", "promote_to_best_of")
            if isinstance(nested.get(key), dict)
        ),
        {},
    )
    best_name = (
        best_cfg.get("playlist_name")
        or nested.get("best_of_playlist_name")
        or cfg.get("best_of_playlist_name")  # legacy flat
        or ""
    )
    if not best_name or not best_cfg.get("enabled", True):
        return None, None
    try:
        return None, make_promote_to_best_action(
            playlist_name=best_name,
            threshold=int(best_cfg.get("threshold", 3)),
            promoted_path=PROMOTED_TRACKS_FILE,
        )
    except Exception:
        return None, None


def _build_follow_artist_actions(
    cfg: dict, storage: Storage | None
) -> tuple[PreLikeAction | None, PostLikeAction | None]:
    # FollowArtistAction requires Storage (uses record_artist_track).
    if storage is None:
        return None, None
    nested = cfg.get("actions") if isinstance(cfg.get("actions"), dict) else {}
    follow_cfg = (
        nested.get("follow_artist") if isinstance(nested.get("follow_artist"), dict) else {}
    )
    if not follow_cfg.get("enabled", True):
        return None, None
    try:
        return None, make_follow_artist_action(
            storage=storage,
            threshold=int(follow_cfg.get("threshold", 5)),
            followed_path=FOLLOWED_ARTISTS_FILE,
        )
    except Exception:
        return None, None


# Hand-written builders for the shipped action extensions, in the order each
# contributes to the chains. They stay hand-written because no manifest can
# say what they need: legacy config keys, a pre/post pair sharing one store,
# state files the tests relocate. A new action extension needs no entry here:
# its manifest is found by `_extensions` and it is appended after these (#144).
_ACTION_EXTENSION_BUILDERS: list[tuple[str, _ActionChainBuilder]] = [
    ("like_cooldown", _build_like_cooldown_actions),
    ("min_duration", _build_min_duration_actions),
    ("archive_remove", _build_archive_remove_actions),
    ("promote_to_best", _build_promote_to_best_actions),
    ("follow_artist", _build_follow_artist_actions),
]


def build_action_chains(
    cfg: dict, storage: Storage | None
) -> tuple[list[PreLikeAction], list[PostLikeAction]]:
    """Compose the default-flavor pre- and post-like chains together.

    Iterates `_ACTION_EXTENSION_BUILDERS` rather than hand-checking each
    extension in a growing if-chain — every extension is independently
    togglable via `actions.<name>.enabled = false` (or by leaving its
    config key blank), and each builder gets the full `(cfg, storage)`
    context so extensions like like-cooldown that need to construct
    shared state across the pre/post split (see `_build_like_cooldown_actions`)
    still can.
    """
    pre_actions: list[PreLikeAction] = []
    post_actions: list[PostLikeAction] = []

    for _name, builder in _ACTION_EXTENSION_BUILDERS:
        pre, post = builder(cfg, storage)
        if pre is not None:
            pre_actions.append(pre)
        if post is not None:
            post_actions.append(post)

    # Then every other installed action extension, in folder order, each
    # built from its `actions.<config_key>` block (#144).
    hand_built = {name for name, _builder in _ACTION_EXTENSION_BUILDERS}
    nested = cfg.get("actions") if isinstance(cfg.get("actions"), dict) else {}
    for ext in _extensions.installed():
        if ext.extension_point not in ("pre_like_action", "post_like_action"):
            continue
        if ext.config_key in hand_built:
            continue
        section = nested.get(ext.config_key)
        section = section if isinstance(section, dict) else {}
        if not section.get("enabled", True):
            continue
        action = _extensions.build(
            ext, section, config_dir=CONFIG_FILE.parent, storage=storage
        )
        if action is None:
            continue
        if ext.extension_point == "pre_like_action":
            pre_actions.append(action)
        else:
            post_actions.append(action)

    return pre_actions, post_actions


def resolve_client_id(cfg: dict) -> str:
    return cfg.get("spotify", {}).get("client_id", "") or os.environ.get(
        "SPOTIFY_CLIENT_ID", ""
    )


def make_provider(client_id: str):
    return make_spotify_provider(client_id=client_id, token_path=SPOTIFY_TOKEN_FILE)


def make_ytmusic():
    return make_ytmusic_provider(token_path=YOUTUBE_TOKEN_FILE)


DEFAULT_PROVIDER = "spotify"


def resolve_provider_name(cfg: dict) -> str:
    music = cfg.get("music", {}) if isinstance(cfg.get("music"), dict) else {}
    return music.get("provider") or DEFAULT_PROVIDER


def _build_spotify_provider(cfg: dict):
    client_id = resolve_client_id(cfg)
    return make_provider(client_id) if client_id else None


def _build_ytmusic_provider(_cfg: dict):
    # Everything it needs lives in the token file written by --setup;
    # `has_tokens` tells the host whether that happened.
    return make_ytmusic()


#: Why a provider whose `sign_in_ended` is set cannot be used (#344), worded
#: to follow "can't start: " and "Settings saved, but ".
SIGN_IN_ENDED_REASON = (
    "the music service has ended your sign-in, so you need to sign in again "
    "(your like counts are kept)"
)


# Provider name → hand-written builder for the shipped providers, which read
# an env-var fallback and token paths the tests relocate. None means "not
# configured yet" (host shows the setup hint); a provider without tokens
# means "configured, not authorized". The setup wizard and Settings window
# offer only these names, since each needs its own setup steps. Any other
# provider is found by its manifest (`_extensions`) and needs no entry (#144).
PROVIDER_BUILDERS: dict[str, Callable[[dict], object | None]] = {
    "spotify": _build_spotify_provider,
    "ytmusic": _build_ytmusic_provider,
}


def build_provider(cfg: dict):
    """Return the configured MusicProvider, or None when it isn't set up.

    Selected by `cfg["music"]["provider"]` (default "spotify", so configs
    written before YouTube Music support keep working unchanged). A name
    that is not a shipped provider is looked up among the installed
    extensions' manifests and built from the `cfg[<name>]` block.
    """
    name = resolve_provider_name(cfg)
    builder = PROVIDER_BUILDERS.get(name)
    if builder:
        return builder(cfg)
    ext = _extensions.find(("music_provider",), name)
    if ext is None:
        return None
    return _extensions.build(ext, cfg.get(name), config_dir=CONFIG_FILE.parent)


DEFAULT_LIKE_DESTINATION = NATIVE

LIKE_DESTINATION_HINT = (
    f"Re-run `like-current-song --setup` and pick '{NATIVE}' as the like "
    f"destination, or switch to a music service that has playlists."
)


class LikeDestinationError(ValueError):
    """A configured like destination the chosen music service can't serve."""


def resolve_like_destination(cfg: dict, provider=None) -> LikeDestination:
    """Read `like.destination` / `like.playlist_name` (#173).

    A config with no `like` block is every config written before this
    setting existed, and it means what it always meant: like on the music
    service. That default is the reason the block is read this leniently.

    A destination we can't honour — an unknown name, or a playlist one
    with no playlist name — falls back to `native` with a line on stderr,
    the `_RETIRED_BACKENDS` rule: a config mistake must not cost the user
    their like. The one case that *is* refused is a playlist destination
    on a provider with no playlist API, because falling back there would
    silently send likes somewhere the user deliberately moved them away
    from. Pass `provider` to have that checked (hosts do, at wiring time,
    so the press never fails); the wizard omits it, since it configures
    the destination before anything is built.
    """
    like_cfg = cfg.get("like") if isinstance(cfg.get("like"), dict) else {}
    mode = like_cfg.get("destination") or DEFAULT_LIKE_DESTINATION
    name = str(like_cfg.get("playlist_name") or "").strip()

    if mode not in LIKE_DESTINATIONS:
        print(
            f"Like Current Song: unknown like destination {mode!r} — liking on "
            f"the music service instead. Expected one of "
            f"{', '.join(LIKE_DESTINATIONS)}; fix it with "
            f"`like-current-song --setup`.",
            file=sys.stderr,
        )
        mode = DEFAULT_LIKE_DESTINATION
    elif mode != DEFAULT_LIKE_DESTINATION and not name:
        print(
            f"Like Current Song: like destination {mode!r} needs a playlist "
            f"name — liking on the music service instead. Set one with "
            f"`like-current-song --setup`.",
            file=sys.stderr,
        )
        mode = DEFAULT_LIKE_DESTINATION

    destination = LikeDestination(mode=mode, playlist_name=name)
    if (
        destination.wants_playlist
        and provider is not None
        and not isinstance(provider, PlaylistCapableProvider)
    ):
        # A bare clause, no trailing period: the tray host splices it into
        # sentences of its own ("Like Current Song can't start: …"), and
        # the CLI hosts append LIKE_DESTINATION_HINT.
        raise LikeDestinationError(
            f"the '{resolve_provider_name(cfg)}' music service has no playlist "
            f"API, so the like destination '{destination.mode}' can't work"
        )
    return destination


def resolve_remove_hotkey(cfg: dict) -> str:
    return cfg.get("trigger", {}).get("remove_hotkey", DEFAULT_REMOVE_HOTKEY)


def resolve_undo_hotkey(cfg: dict) -> str:
    """`trigger.undo_hotkey`; missing or blank → the default (#270)."""
    return cfg.get("trigger", {}).get("undo_hotkey") or DEFAULT_UNDO_HOTKEY


def resolve_feedback_volume(cfg: dict) -> float:
    """Clamp `trigger.feedback_volume` to [0.0, 1.0]; bad/missing → default."""
    raw = cfg.get("trigger", {}).get("feedback_volume", DEFAULT_FEEDBACK_VOLUME)
    try:
        volume = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_FEEDBACK_VOLUME
    return max(0.0, min(1.0, volume))


def run_one_shot(pipeline, feedback, *, provider=None, storage=None) -> int:
    """Drive a single pipeline pass via OneShotCliTrigger; return an exit code.

    Shared by every host's `like-once` / `discard-once` subcommand: the
    only thing that varies between them is which pipeline is built and how
    config errors are surfaced (handled by the caller). Exit code follows
    the pipeline's last feedback outcome — 0 on success, 1 on failure or
    if nothing was emitted — so the command is scriptable.

    *provider* and *storage* are the pipeline's: when Spotify is disconnected
    while the pass runs (#323), what it still wrote is deleted once it ends.
    """
    # Only Spotify's provider serves a user id this way.
    spotify = provider is not None and hasattr(provider, "served_user_id")
    was_connected = spotify and SPOTIFY_TOKEN_FILE.exists()
    from like_spotify.extensions.spotify import disconnects

    seen = disconnects(SPOTIFY_TOKEN_FILE.parent) if was_connected else None
    try:
        return _run_one_shot(pipeline, feedback)
    finally:
        now = disconnects(SPOTIFY_TOKEN_FILE.parent) if was_connected else None
        # Also after a reconnect that put a token file back (#340).
        recounted = seen is not None and now is not None and now != seen
        if was_connected and (recounted or not SPOTIFY_TOKEN_FILE.exists()):
            from . import _spotify_data

            try:
                _spotify_data.settle_after_disconnect(
                    user_id=provider.served_user_id,
                    spreadsheet_id=getattr(storage, "spreadsheet_id", None),
                )
            except Exception:
                pass  # the sheet part stays pending; the disconnect's own files are gone


def _run_one_shot(pipeline, feedback) -> int:
    trigger = make_one_shot_cli_trigger()

    async def emit() -> None:
        await pipeline.run_once()

    async def run() -> None:
        try:
            await trigger.start(emit)
        finally:
            await trigger.stop()

    asyncio.run(run())

    if not getattr(feedback, "calls", None):
        return 1
    return 0 if feedback.calls[-1][0] else 1


def build_discard_pipeline(
    cfg: dict,
    provider,
    feedback: FeedbackFn,
    destination: LikeDestination | None = None,
) -> DiscardPipeline | None:
    """Build the discard pipeline, or None when the press could do nothing.

    Three independent reasons to wire it, and *any one* is enough:

      * an archive playlist name is set, so the archive leg has a target
        (the same playlist the like-flow archive action curates — see
        `resolve_archive_playlist_name`), or
      * a like lands in a playlist (`like.destination` is `playlist` or
        `both`, #177), so the discard leg that undoes such a like has a
        target, or
      * the provider is `DislikeCapableProvider` (#172), so the dislike
        leg can speak to the service even with no playlist configured.

    Only when none holds is there nothing a press could accomplish, and
    the second hotkey stays dark rather than failing every time. Note this
    gate is deliberately coarser than `DiscardPipeline`'s own per-leg
    checks: the playlist legs additionally need a playlist-capable
    provider, but a configured playlist name with a provider that cannot
    do playlists is a misconfiguration worth a clear message on press, not
    a silently missing hotkey.

    `destination` lets a host pass the `LikeDestination` it already
    resolved (the tray does, once per reload) so a malformed `like` block
    isn't reported twice; omit it and it is resolved here. It is resolved
    *without* the provider either way: a destination the provider can't
    serve is the like flow's error to raise, and must not take the discard
    hotkey down with it.
    """
    archive_name = resolve_archive_playlist_name(cfg)
    if destination is None:
        destination = resolve_like_destination(cfg)
    destination_name = destination.playlist_name if destination.wants_playlist else ""
    if (
        not archive_name
        and not destination_name
        and not isinstance(provider, DislikeCapableProvider)
    ):
        return None
    return DiscardPipeline(
        provider=provider,
        feedback=feedback,
        playlist_name=archive_name,
        destination_playlist_name=destination_name,
    )


# ── CLI ────────────────────────────────────────────────────────────────


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse the shared CLI surface.

    Subcommands:
        (none)       — run the platform's default host (tray on Windows,
                       CLI-only stub elsewhere).
        like-once    — perform a single like and exit (uses OneShotCliTrigger,
                       works on every platform).
        discard-once — reject the currently-playing track WITHOUT liking it:
                       dislike it on the service and take it out of the
                       archive playlist, whichever of the two applies.
        remove-once  — deprecated alias of `discard-once`, kept because the
                       README has told people to bind it in AutoHotkey /
                       Stream Deck since #43. Normalised to `discard-once`
                       here, so hosts only ever see the new name.
        disconnect-spotify — sign out of Spotify and delete the Spotify data
                       (#323): here at once, on the counter sheet as soon as
                       it answers (see `hosts/_spotify_data.py`).

    Flags (back-compat with the original tray launcher):
        --setup    — interactive Client ID + browser OAuth.
        --config   — print config / token paths and exit.
        --settings — open the settings window (tkinter; see hosts/settings).
    """
    p = argparse.ArgumentParser(prog="like-current-song")
    p.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=["run", "like-once", "discard-once", "remove-once", "disconnect-spotify"],
        help=(
            "run (default) — start the long-lived host (tray on Windows). "
            "like-once — perform a single like and exit. "
            "discard-once — dislike the current track and remove it from "
            "the archive playlist, without liking it "
            "(remove-once is a deprecated alias). "
            "disconnect-spotify — sign out of Spotify and delete your Spotify "
            "data, on this computer and on the counter sheet."
        ),
    )
    p.add_argument("--setup", action="store_true", help="Interactive setup wizard.")
    p.add_argument(
        "--reauth",
        action="store_true",
        help=(
            "With --setup: re-run OAuth even if valid tokens are present "
            "(use after revoking access or switching accounts)."
        ),
    )
    p.add_argument("--config", action="store_true", help="Print config / token paths.")
    p.add_argument(
        "--settings",
        action="store_true",
        help="Open the settings window (a GUI over everything --setup configures).",
    )
    # Internal: set when the tray spawns the window, so the window knows the
    # running tray will pick up the save and doesn't tell the user to restart.
    p.add_argument("--from-tray", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if args.command == "remove-once":
        args.command = "discard-once"
    return args


def print_config_paths() -> int:
    print(f"Config:        {CONFIG_FILE}")
    print(f"Spotify token: {SPOTIFY_TOKEN_FILE}")
    print(f"Google token:  {GOOGLE_TOKEN_FILE}")
    print(f"YouTube token: {YOUTUBE_TOKEN_FILE}")
    # Installed extensions with their stage, so a user can see what is beta
    # or experimental before enabling it (#144).
    print("Extensions:")
    for ext in _extensions.installed():
        print(f"  {_extensions.describe(ext)}")
    return 0


# ── Error reporting (cross-platform fallback) ──────────────────────────


def msgbox(text: str, title: str = "Like Current Song") -> None:
    """Surface a user-visible error.

    Windows host overrides with a real MessageBoxW; here we just print so
    the stub host (mac/linux CLI) and any test environment still get the
    message on stderr.
    """
    print(f"{title}: {text}", file=sys.stderr)
