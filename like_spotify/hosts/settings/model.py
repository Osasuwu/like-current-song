"""Settings window — toolkit-free model layer.

`config.json` → `Settings` (a flat, editable snapshot) → `validate` →
`apply_settings` back into the *existing* schema. No tkinter here: the
window (`window.py`) is a thin view over these functions, and pytest drives
the round-trips directly.

Rules that keep a save from surprising anyone:

- **Unknown keys survive.** `apply_settings` deep-copies the loaded dict and
  only touches the keys this module owns.
- **Unchanged fields are not rewritten.** A save writes a field only when it
  differs from what was loaded, so opening the window and pressing Save on
  an existing config leaves `config.json` semantically unchanged, including
  env-var fallbacks and legacy keys the window doesn't show.
- **A fresh config gets its extra actions written as explicitly off.** The
  host treats a missing `actions.like_cooldown` / `actions.follow_artist`
  block as *on* (back-compat for configs written before those extensions
  existed), so "off by default" in the window has to be written down.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path

from like_spotify.core.pipeline import LIKE_DESTINATIONS, NATIVE
from like_spotify.extensions import spotify as _spotify
from like_spotify.extensions.follow_artist import (
    DEFAULT_THRESHOLD as DEFAULT_FOLLOW_THRESHOLD,
)
from like_spotify.extensions.like_cooldown import DEFAULT_MINUTES as DEFAULT_COOLDOWN_MINUTES
from like_spotify.extensions.promote_to_best import (
    DEFAULT_THRESHOLD as DEFAULT_BEST_THRESHOLD,
)
from like_spotify.extensions.tray_hotkey_trigger import DEFAULT_HOTKEY, same_hotkey

from .. import _common, _extensions

PROVIDER_LABELS: dict[str, str] = {
    "spotify": "Spotify",
    "ytmusic": "YouTube Music (beta, Windows)",
}
STORAGE_BACKENDS: tuple[str, ...] = ("none", "sheets")


def _known_provider(name: str) -> bool:
    """A shipped provider, or one an installed manifest declares (#144)."""
    return name in _common.PROVIDER_BUILDERS or (
        _extensions.find(("music_provider",), name) is not None
    )


def _known_backend(name: str) -> bool:
    """A shipped backend, or one an installed manifest declares (#144).

    The window lists only the shipped ones; a discovered backend a config
    already selects must still read back, validate and survive a Save.
    """
    return name in STORAGE_BACKENDS or (
        _extensions.find(("storage",), name) is not None
    )

# Where a like lands (#173) — a core like setting, not an extra action:
# it changes what one press *does*, which is why it isn't tucked into the
# collapsed "Extra actions" section.
LIKE_DESTINATION_LABELS: dict[str, str] = {
    "native": "Like on the music service",
    "playlist": "Add to a playlist",
    "both": "Both",
}
LIKE_DESTINATION_HINT = (
    "On YouTube Music the service's own like shares one bucket with liked "
    "videos, so a playlist is the only song-only list you can keep. 'Both' "
    "still feeds the service's recommendations. A name that doesn't exist "
    "yet is created on the first like."
)

# One-line hints shown under each extra action in the window. Kept here so
# the copy lives next to the defaults it describes.
ACTION_HINTS: dict[str, str] = {
    "archive_remove": (
        "Liking a track removes it from this playlist (e.g. a saved copy of "
        "Discover Weekly). The discard hotkey also takes tracks back out "
        "of it."
    ),
    "promote_to_best": (
        "Adds a track to this playlist once you've liked it N times "
        "(needs counter storage)."
    ),
    "follow_artist": (
        "Follows an artist once you've liked N different tracks by them "
        "(needs counter storage)."
    ),
    "like_cooldown": (
        "Ignores a repeat like of the same track within N minutes, so a "
        "double press doesn't count twice."
    ),
}


@dataclass(frozen=True)
class Settings:
    """Everything the window edits, flattened. Field names mirror config keys."""

    provider: str = _common.DEFAULT_PROVIDER
    spotify_client_id: str = ""

    like_destination: str = NATIVE
    like_playlist: str = ""

    storage_backend: str = "none"
    sheets_spreadsheet_id: str = ""

    hotkey: str = DEFAULT_HOTKEY
    remove_hotkey: str = _common.DEFAULT_REMOVE_HOTKEY
    undo_hotkey: str = _common.DEFAULT_UNDO_HOTKEY
    feedback_volume: float = _common.DEFAULT_FEEDBACK_VOLUME

    archive_enabled: bool = False
    archive_playlist: str = ""
    best_enabled: bool = False
    best_playlist: str = ""
    best_threshold: int = DEFAULT_BEST_THRESHOLD
    follow_enabled: bool = False
    follow_threshold: int = DEFAULT_FOLLOW_THRESHOLD
    cooldown_enabled: bool = False
    cooldown_minutes: int = DEFAULT_COOLDOWN_MINUTES


# Field groups that are written together (a change to one rewrites the group).
_ACTION_GROUPS: dict[str, tuple[str, ...]] = {
    "archive_remove": ("archive_enabled", "archive_playlist"),
    "promote_to_best": ("best_enabled", "best_playlist", "best_threshold"),
    "follow_artist": ("follow_enabled", "follow_threshold"),
    "like_cooldown": ("cooldown_enabled", "cooldown_minutes"),
}


# Pre-v1.1.1 spellings of an action block. Read as a fallback, dropped once
# the window rewrites the block under its current name.
_LEGACY_ACTION_NAMES: dict[str, str] = {"promote_to_best": "promote_to_best_of"}


# ── Reading ────────────────────────────────────────────────────────────


def _section(cfg: dict, key: str) -> dict:
    value = cfg.get(key)
    return value if isinstance(value, dict) else {}


def _as_int(raw, default: int) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _infer_storage_backend(cfg: dict) -> str:
    """The backend the window shows.

    Mirrors `_common.build_storage`: anything that isn't a backend we still
    ship — including a config left on a retired one — reads back as "none",
    which is what the host does with it too. The user then picks Sheets (or
    leaves the counter off) and saves.
    """
    backend = _section(cfg, "storage").get("backend", "")
    return backend if _known_backend(backend) else "none"


def _infer_like_destination(cfg: dict) -> str:
    """The like destination the window shows.

    Same shape as `_infer_storage_backend`, and the same reason: a value
    the host would fall back on (unknown name, or a playlist destination
    with no playlist name) has to read back as what the host actually
    does — `native` — or the window would offer to save a setting that
    silently doesn't apply. `_common.resolve_like_destination` is not
    reused here because it prints to stderr; opening a window is not the
    moment for that.
    """
    like = _section(cfg, "like")
    mode = like.get("destination") or NATIVE
    if mode not in LIKE_DESTINATIONS:
        return NATIVE
    if mode != NATIVE and not str(like.get("playlist_name") or "").strip():
        return NATIVE
    return mode


def is_fresh(cfg: dict) -> bool:
    """A config nobody has written yet (missing, empty, or unreadable file)."""
    return not cfg


def settings_from_config(cfg: dict) -> Settings:
    """What the host would *effectively* do with `cfg`, as editable fields.

    For an existing config the extra actions reflect runtime behavior (a
    missing `like_cooldown` block means the cooldown is on). For a fresh
    config they are all off — see the module docstring.
    """
    trigger = _section(cfg, "trigger")
    actions = _section(cfg, "actions")
    archive = _section(actions, "archive_remove")
    # `promote_to_best_of` is the pre-v1.1.1 name of the block; it is still
    # read so an existing config keeps its rule, and never written back.
    best = _section(actions, "promote_to_best") or _section(actions, "promote_to_best_of")
    follow = _section(actions, "follow_artist")
    cooldown = _section(actions, "like_cooldown")

    archive_name = (
        archive.get("playlist_name")
        or actions.get("archive_playlist_name")
        or cfg.get("archive_playlist_name")
        or ""
    )
    best_name = (
        best.get("playlist_name")
        or actions.get("best_of_playlist_name")
        or cfg.get("best_of_playlist_name")
        or ""
    )
    fresh = is_fresh(cfg)

    return Settings(
        provider=_common.resolve_provider_name(cfg),
        spotify_client_id=_section(cfg, "spotify").get("client_id", "") or "",
        like_destination=_infer_like_destination(cfg),
        like_playlist=str(_section(cfg, "like").get("playlist_name") or "").strip(),
        storage_backend=_infer_storage_backend(cfg),
        sheets_spreadsheet_id=_section(cfg, "sheets").get("spreadsheet_id", "") or "",
        hotkey=trigger.get("hotkey") or DEFAULT_HOTKEY,
        remove_hotkey=trigger.get("remove_hotkey") or _common.DEFAULT_REMOVE_HOTKEY,
        undo_hotkey=_common.resolve_undo_hotkey({"trigger": trigger}),
        feedback_volume=_common.resolve_feedback_volume({"trigger": trigger}),
        archive_enabled=(
            not fresh and bool(archive_name) and bool(archive.get("enabled", True))
        ),
        archive_playlist=archive_name,
        best_enabled=(
            not fresh and bool(best_name) and bool(best.get("enabled", True))
        ),
        best_playlist=best_name,
        best_threshold=_as_int(best.get("threshold"), DEFAULT_BEST_THRESHOLD),
        follow_enabled=not fresh and bool(follow.get("enabled", True)),
        follow_threshold=_as_int(follow.get("threshold"), DEFAULT_FOLLOW_THRESHOLD),
        cooldown_enabled=not fresh and bool(cooldown.get("enabled", True)),
        cooldown_minutes=_as_int(cooldown.get("minutes"), DEFAULT_COOLDOWN_MINUTES),
    )


# ── Validation ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Issue:
    field: str
    message: str


@dataclass(frozen=True)
class Validation:
    errors: tuple[Issue, ...] = ()
    warnings: tuple[Issue, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors


def hotkey_problem(combo: str) -> str | None:
    """Syntactic check for a `keyboard`-style combo like `ctrl+shift+alt+w`.

    Deliberately shallow (the `keyboard` library is the real parser, and the
    window runs it too when available); this catches the typos that would
    otherwise only surface as a failed hotkey registration in the tray.
    """
    text = combo.strip()
    if not text:
        return "is empty"
    if any(not part.strip() for part in text.split("+")):
        return f"'{text}' has an empty key between '+' signs"
    return None


def validate(s: Settings) -> Validation:
    errors: list[Issue] = []
    warnings: list[Issue] = []

    def err(field: str, msg: str) -> None:
        errors.append(Issue(field, msg))

    if not _known_provider(s.provider):
        err("provider", f"Unknown music service '{s.provider}'.")
    if s.provider == "spotify" and not s.spotify_client_id.strip():
        err(
            "spotify_client_id",
            "Spotify needs a Client ID from developer.spotify.com/dashboard.",
        )

    if s.like_destination not in LIKE_DESTINATIONS:
        err("like_destination", f"Unknown like destination '{s.like_destination}'.")
    elif s.like_destination != NATIVE and not s.like_playlist.strip():
        # Blocking, unlike the spreadsheet warning: there is nothing in the
        # window that would fill this in later, and saving it would leave a
        # destination the host quietly falls back out of.
        err("like_playlist", "Add the name of the playlist likes should go to.")

    if not _known_backend(s.storage_backend):
        err("storage_backend", f"Unknown storage backend '{s.storage_backend}'.")
    elif s.storage_backend == "sheets" and not s.sheets_spreadsheet_id.strip():
        # A warning, not an error: the window can now make the spreadsheet,
        # and blocking Save would trap the user in a dialog they must fill
        # before they can reach the button that would fill it.
        warnings.append(
            Issue(
                "sheets_spreadsheet_id",
                "No spreadsheet yet — create one or paste an ID, or counts "
                "stay on this device.",
            )
        )

    problem = hotkey_problem(s.hotkey)
    if problem:
        err("hotkey", f"Like hotkey {problem}.")
    # Checked whenever a combo is set, not just when archiving is on:
    # since #172 the discard hotkey also works with no archive playlist at
    # all (a dislike-capable service is enough), so gating the check on
    # `archive_enabled` would let a broken combo through. A blank field
    # falls back to the default on load and needs no check.
    if s.remove_hotkey.strip():
        problem = hotkey_problem(s.remove_hotkey)
        if problem:
            err("remove_hotkey", f"Discard hotkey {problem}.")
        elif same_hotkey(s.remove_hotkey, s.hotkey):
            err(
                "remove_hotkey",
                "The discard hotkey must differ from the like hotkey.",
            )
    # The undo hotkey (#270) is always live, so it is always checked. A
    # blank field loads as the default, so the default is what a blank
    # field must not clash with — and the same goes for the discard field.
    undo = s.undo_hotkey.strip() or _common.DEFAULT_UNDO_HOTKEY
    problem = hotkey_problem(undo)
    if problem:
        err("undo_hotkey", f"Undo hotkey {problem}.")
    elif same_hotkey(undo, s.hotkey):
        err("undo_hotkey", "The undo hotkey must differ from the like hotkey.")
    elif same_hotkey(undo, s.remove_hotkey.strip() or _common.DEFAULT_REMOVE_HOTKEY):
        err("undo_hotkey", "The undo hotkey must differ from the discard hotkey.")

    if not 0.0 <= s.feedback_volume <= 1.0:
        err("feedback_volume", "Feedback volume must be between 0 and 100%.")

    if s.archive_enabled and not s.archive_playlist.strip():
        err("archive_playlist", "Archive clean-up needs a playlist name.")
    if s.best_enabled:
        if not s.best_playlist.strip():
            err("best_playlist", "Best needs a playlist name.")
        if s.best_threshold < 1:
            err("best_threshold", "Best threshold must be at least 1.")
    if s.follow_enabled and s.follow_threshold < 1:
        err("follow_threshold", "Follow-artist threshold must be at least 1.")
    if s.cooldown_enabled and s.cooldown_minutes < 1:
        err("cooldown_minutes", "Cooldown must be at least 1 minute.")

    if s.storage_backend == "none":
        if s.best_enabled:
            warnings.append(
                Issue("best_enabled", "Best stays inactive until counter storage is set.")
            )
        if s.follow_enabled:
            warnings.append(
                Issue(
                    "follow_enabled",
                    "Follow artist stays inactive until counter storage is set.",
                )
            )

    return Validation(tuple(errors), tuple(warnings))


# ── Spotify features (#322) ────────────────────────────────────────────


def spotify_features(s: Settings) -> frozenset[str]:
    """The optional Spotify features `s` switches on, by the names
    `extensions/spotify` maps to scopes. The like itself is always implied.

    Mirrors what actually runs, so no scope is asked for a feature that
    would do nothing: a playlist action needs its playlist name, and best
    and follow-artist read the counter, so with no counter they never run.
    """
    counter = s.storage_backend != "none"
    playlists = (
        (s.like_destination != NATIVE and bool(s.like_playlist.strip()))
        or (s.archive_enabled and bool(s.archive_playlist.strip()))
        or (s.best_enabled and bool(s.best_playlist.strip()) and counter)
    )
    features = set()
    if playlists:
        features.add(_spotify.PLAYLISTS)
    if s.follow_enabled and counter:
        features.add(_spotify.FOLLOW_ARTIST)
    return frozenset(features)


def switch_off(s: Settings, features) -> Settings:
    """`s` with every switch that `features` covers turned off.

    Playlist names are kept, so switching the feature on again later does
    not make the user retype them.
    """
    features = set(features)
    if _spotify.PLAYLISTS in features:
        s = replace(s, like_destination=NATIVE, archive_enabled=False, best_enabled=False)
    if _spotify.FOLLOW_ARTIST in features:
        s = replace(s, follow_enabled=False)
    return s


# ── Writing ────────────────────────────────────────────────────────────


def _ensure(cfg: dict, key: str) -> dict:
    value = cfg.get(key)
    if not isinstance(value, dict):
        value = {}
        cfg[key] = value
    return value


def _retired_backend(cfg: dict) -> bool:
    """Does `cfg` name a counter backend this build no longer ships?

    A missing `storage` block, or one with no `backend` key, is not retired —
    it is simply unset, and `apply_settings` leaves untouched keys untouched.
    """
    return _section(cfg, "storage").get("backend", "none") not in STORAGE_BACKENDS


def _changed(s: Settings, baseline: Settings | None, *names: str) -> bool:
    if baseline is None:
        return True
    return any(getattr(s, n) != getattr(baseline, n) for n in names)


def apply_settings(cfg: dict, s: Settings, baseline: Settings | None = None) -> dict:
    """Return a copy of `cfg` with `s` written into the existing schema.

    `baseline` is what `settings_from_config(cfg)` returned when the window
    opened; only fields that differ from it are written. `None` (or a fresh
    config) writes every field.
    """
    out = copy.deepcopy(cfg)
    if is_fresh(cfg):
        baseline = None

    if _changed(s, baseline, "provider"):
        _ensure(out, "music")["provider"] = s.provider
    if _changed(s, baseline, "spotify_client_id") and (
        s.spotify_client_id or "client_id" in _section(out, "spotify")
    ):
        _ensure(out, "spotify")["client_id"] = s.spotify_client_id.strip()

    # The playlist name is written whenever it is set, even under `native`,
    # so switching the destination back and forth doesn't make the user
    # retype it — the host ignores the name unless the destination uses it.
    if _changed(s, baseline, "like_destination", "like_playlist"):
        like_out = _ensure(out, "like")
        like_out["destination"] = s.like_destination
        if s.like_playlist.strip():
            like_out["playlist_name"] = s.like_playlist.strip()

    # Baseline diffing is not enough for the backend: a config left on a
    # retired backend reads back as "none" (`_infer_storage_backend`), so a
    # user who opens the window and leaves the counter off changes nothing,
    # nothing is written, and the stale name survives in `config.json` —
    # `build_storage` would then print its retirement notice on every startup
    # with no way out but `--setup`. So a name we no longer ship also forces
    # the write. Invariant: one save from this window always leaves
    # `storage.backend` set to a backend we still ship.
    #
    # The now-dead `supabase` block is deliberately left alone. `apply_settings`
    # preserves keys it doesn't own — that is what lets an older or newer
    # config survive a save — and the block holds a project URL and key the
    # user pasted in by hand. Making the settings window the one place that
    # quietly deletes a user's credentials is not worth the tidiness; it is
    # inert either way, and the user can remove it themselves.
    if _changed(s, baseline, "storage_backend") or _retired_backend(out):
        _ensure(out, "storage")["backend"] = s.storage_backend
    if _changed(s, baseline, "sheets_spreadsheet_id") and (
        s.sheets_spreadsheet_id or "sheets" in out
    ):
        _ensure(out, "sheets")["spreadsheet_id"] = s.sheets_spreadsheet_id.strip()

    if _changed(s, baseline, "hotkey"):
        _ensure(out, "trigger")["hotkey"] = s.hotkey.strip()
    if _changed(s, baseline, "remove_hotkey"):
        _ensure(out, "trigger")["remove_hotkey"] = s.remove_hotkey.strip()
    if _changed(s, baseline, "undo_hotkey"):
        _ensure(out, "trigger")["undo_hotkey"] = s.undo_hotkey.strip()
    if _changed(s, baseline, "feedback_volume"):
        _ensure(out, "trigger")["feedback_volume"] = round(s.feedback_volume, 2)

    for name, group in _ACTION_GROUPS.items():
        if not _changed(s, baseline, *group):
            continue
        actions_out = _ensure(out, "actions")
        block = _ensure(actions_out, name)
        _write_action(name, block, s)
        # The block just written is authoritative, so drop the superseded
        # spelling rather than leave two blocks disagreeing.
        legacy = _LEGACY_ACTION_NAMES.get(name)
        if legacy is not None:
            actions_out.pop(legacy, None)

    return out


def _write_action(name: str, block: dict, s: Settings) -> None:
    if name == "archive_remove":
        block["enabled"] = s.archive_enabled
        if s.archive_playlist.strip():
            block["playlist_name"] = s.archive_playlist.strip()
    elif name == "promote_to_best":
        block["enabled"] = s.best_enabled
        if s.best_playlist.strip():
            block["playlist_name"] = s.best_playlist.strip()
        block["threshold"] = s.best_threshold
    elif name == "follow_artist":
        block["enabled"] = s.follow_enabled
        block["threshold"] = s.follow_threshold
    elif name == "like_cooldown":
        block["enabled"] = s.cooldown_enabled
        block["minutes"] = s.cooldown_minutes


# ── File I/O ───────────────────────────────────────────────────────────


class ConfigDocument:
    """One editing session over `config.json`: load, remember, save.

    Unlike `_common.load_config`, an unreadable file is *reported*
    (`load_error`) instead of silently treated as empty, and `save` backs
    it up before replacing it — the window must never quietly destroy a
    hand-edited config with a typo in it.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else _common.CONFIG_FILE
        self.load_error: str | None = None
        self.cfg: dict = {}
        self._raw: str | None = None
        self.reload()

    def reload(self) -> None:
        self.load_error = None
        self._raw = None
        self.cfg = {}
        try:
            self._raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError as e:
            self.load_error = f"could not read {self.path}: {e}"
            return
        try:
            data = json.loads(self._raw) if self._raw.strip() else {}
        except json.JSONDecodeError as e:
            self.load_error = f"{self.path.name} is not valid JSON ({e})"
            return
        if not isinstance(data, dict):
            self.load_error = f"{self.path.name} does not contain a JSON object"
            return
        self.cfg = data

    @property
    def fresh(self) -> bool:
        return is_fresh(self.cfg)

    def initial_settings(self) -> Settings:
        return settings_from_config(self.cfg)

    def save(self, s: Settings) -> Path | None:
        """Write `s` to disk atomically. Returns the backup path, if one was made.

        Re-reads the file first and applies only the fields the user changed
        (relative to what was loaded when the window opened), so an edit made
        elsewhere while the window was open, to a key the user didn't touch
        here, is kept rather than overwritten with a stale copy.
        """
        baseline = None if self.fresh else settings_from_config(self.cfg)
        target = self.cfg
        backup: Path | None = None
        if self.load_error:
            if self._raw is not None:
                backup = self.path.with_name(
                    f"{self.path.name}.broken-{time.strftime('%Y%m%d-%H%M%S')}"
                )
                backup.write_text(self._raw, encoding="utf-8")
        else:
            on_disk = _read_json_object(self.path)
            if on_disk is not None:
                target = on_disk
        _atomic_write_json(self.path, apply_settings(target, s, baseline))
        self.reload()
        return backup


def _read_json_object(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


__all__ = [
    "ACTION_HINTS",
    "ConfigDocument",
    "Issue",
    "LIKE_DESTINATIONS",
    "LIKE_DESTINATION_HINT",
    "LIKE_DESTINATION_LABELS",
    "NATIVE",
    "PROVIDER_LABELS",
    "STORAGE_BACKENDS",
    "Settings",
    "Validation",
    "apply_settings",
    "hotkey_problem",
    "is_fresh",
    "settings_from_config",
    "spotify_features",
    "switch_off",
    "validate",
]
