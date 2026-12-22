"""Settings window — side effects that aren't `config.json`.

Account connection (the same OAuth entry points `--setup` calls: the
provider's own `authorize` for Spotify / YouTube Music, and
`auth.google.authorize` for the Sheets counter) and the Windows autostart
toggle. Toolkit-free, so the window stays a thin view and these stay
reachable from tests.

Everything goes through `_common.<name>` at call time, the same as
`_setup.py`, so tests that redirect token paths or monkeypatch the
provider factories affect the window too.

The `connect_*` functions block until the browser round-trip finishes (or
times out inside the auth helper), so the window runs them on a worker
thread.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable

from like_spotify.auth import google as google_auth
from like_spotify.extensions import spotify as _spotify
from like_spotify.extensions.google_sheets_storage.create import (
    CreatedSpreadsheet,
    create_counter_spreadsheet,
)
from like_spotify.extensions.google_sheets_storage.errors import (
    SHEETS_API_LIBRARY_URL,
    SheetsApiDisabledError,
)

from .. import _common
from . import model

YTMUSIC_SETUP_URL = (
    "https://github.com/Osasuwu/like-current-song/blob/main/"
    "like_spotify/extensions/ytmusic/README.md"
)
SPOTIFY_DASHBOARD_URL = "https://developer.spotify.com/dashboard"
SPOTIFY_REDIRECT_URI = "http://127.0.0.1:8793/callback"
TERMS_URL = _common.TERMS_URL
GOOGLE_CREDENTIALS_URL = "https://console.cloud.google.com/apis/credentials"
#: Creating the client and enabling the API are two different pages, and the
#: credentials one above cannot do the second — hence its own link (#165).
GOOGLE_SHEETS_API_URL = SHEETS_API_LIBRARY_URL


# ── Account status ─────────────────────────────────────────────────────


def spotify_connected(client_id: str) -> bool:
    if not client_id.strip():
        return False
    try:
        return bool(_common.make_provider(client_id.strip()).has_tokens)
    except Exception:
        return False


def spotify_sign_in_ended(client_id: str) -> bool:
    """Whether Spotify itself ended the stored sign-in (#344)."""
    if not client_id.strip():
        return False
    try:
        return bool(_common.make_provider(client_id.strip()).sign_in_ended)
    except Exception:
        return False


def ytmusic_connected() -> bool:
    try:
        return bool(_common.make_ytmusic().has_tokens)
    except Exception:
        return False


def sheets_connected() -> bool:
    return bool(google_auth.load_tokens(_common.GOOGLE_TOKEN_FILE).get("refresh_token"))


def saved_google_client(which: str) -> tuple[str, str]:
    """(client_id, client_secret) saved next to the YouTube or Sheets tokens.

    `--setup` persists them with the tokens so a re-login doesn't re-ask;
    the window pre-fills its fields from the same place.
    """
    path = _common.YOUTUBE_TOKEN_FILE if which == "ytmusic" else _common.GOOGLE_TOKEN_FILE
    tokens = google_auth.load_tokens(path)
    return tokens.get("client_id", "") or "", tokens.get("client_secret", "") or ""


# ── Connect (blocking: browser OAuth round-trip) ───────────────────────


def terms_accepted_on_disk() -> bool:
    """Whether `config.json` records the current terms version (#324).

    What the window's terms box starts as; an unreadable file reads as not
    accepted, which only means the box starts unticked.
    """
    return _common.terms_accepted(_common.load_config())


def _record_terms_acceptance_on_disk() -> None:
    """Write the acceptance into `config.json` now, keeping everything else.

    Straight to disk rather than through the window's Save: the record has
    to exist before the browser opens, and the window may be cancelled
    afterwards. `ConfigDocument.save` re-reads the file and only writes the
    fields it owns, so a later Save keeps it. An unreadable file is left
    alone, as the window leaves it, rather than replaced by `{"terms": …}`.
    """
    path = _common.CONFIG_FILE
    cfg: dict = {}
    if path.exists():
        try:
            raw = path.read_text(encoding="utf-8")
            cfg = json.loads(raw) if raw.strip() else {}
        except (OSError, json.JSONDecodeError) as e:
            raise ValueError(
                f"{path.name} is not valid JSON ({e}); fix or remove it, then sign in again"
            ) from e
        if not isinstance(cfg, dict):
            raise ValueError(f"{path.name} does not contain a JSON object")
    if not _common.terms_accepted(cfg):
        _common.record_terms_acceptance(cfg)
        _common.save_config(cfg)


def connect_spotify(client_id: str, features=(), *, accept_terms: bool = False) -> None:
    """Spotify's browser sign-in for the like and `features` (#322), behind
    the end-user terms (#324).

    `accept_terms` is the window's terms box. Ticked, the acceptance is
    stored first; unticked, the sign-in goes ahead only when `config.json`
    already records the current version, and otherwise raises
    `TermsNotAcceptedError` without opening the browser. A re-authorization
    for a feature (`save_with_spotify_grant`) goes through here too, so it
    is held by the same gate and never asks again for terms already
    accepted.
    """
    client_id = client_id.strip()
    if not client_id:
        raise ValueError("enter the Spotify Client ID first")
    if accept_terms:
        _record_terms_acceptance_on_disk()
    elif not terms_accepted_on_disk():
        raise _common.TermsNotAcceptedError()
    _common.make_provider(client_id).authorize(features=features)


def connect_ytmusic(client_id: str, client_secret: str) -> None:
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id or not client_secret:
        raise ValueError("enter the Google OAuth Client ID and Client Secret first")
    _common.make_ytmusic().authorize(client_id=client_id, client_secret=client_secret)


def connect_sheets(client_id: str, client_secret: str) -> None:
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id or not client_secret:
        raise ValueError("enter the Google OAuth Client ID and Client Secret first")
    google_auth.authorize(
        client_id=client_id,
        client_secret=client_secret,
        token_path=_common.GOOGLE_TOKEN_FILE,
    )


# ── Spotify grants (#322) ──────────────────────────────────────────────


def spotify_grant_needed(s: model.Settings) -> tuple[str, ...]:
    """The Spotify features `s` switches on that the stored sign-in lacks a
    scope for. Empty when Spotify is not the music service, when it is not
    signed in yet (the sign-in asks for them), for a sign-in from before
    #322 (it holds every scope), and when the provider cannot be built,
    like `spotify_connected`: saving must not fail on it.
    """
    client_id = s.spotify_client_id.strip()
    if s.provider != "spotify" or not client_id:
        return ()
    try:
        provider = _common.make_provider(client_id)
    except Exception:
        return ()
    return provider.missing_features(model.spotify_features(s))


def grant_needs_terms_message(features, what_to_do: str) -> str:
    """Why `features` stayed off when their re-authorization waited for the
    end-user terms (#324): it is a Spotify sign-in like any other.
    `what_to_do` is the window's or the wizard's own next step."""
    names = " and ".join(
        _spotify.FEATURE_LABELS[f] for f in _spotify.FEATURE_SCOPES if f in set(features)
    )
    one = len(set(features)) == 1
    verb, it = ("stays", "it") if one else ("stay", "them")
    return (
        f"{names} {verb} off: switching {it} on needs a new Spotify sign-in, and "
        f"the Terms of Service have to be accepted first. {what_to_do}"
    )


WINDOW_TERMS_STEP = (
    "Tick “I have read and accept the Terms of Service” under Spotify, then save again."
)


def save_with_spotify_grant(
    s: model.Settings,
    save: Callable[[model.Settings], object],
    *,
    announce: Callable[[str], object] | None = None,
    accept_terms: bool = False,
) -> tuple[model.Settings, str | None]:
    """Save `s`, re-authorizing Spotify first when a feature it switches on
    needs a scope the sign-in lacks.

    Blocking (a browser round-trip), so the window runs it on a worker
    thread. While the consent page is open the waiting features are saved
    off, with every other change in `s` kept, so the tray never runs them
    with a token that cannot. When Spotify grants them `s` is saved as is;
    otherwise they stay off. Returns what was saved last and, when a feature
    stayed off, the message that says why.

    The re-authorization is a Spotify sign-in, so it waits for the end-user
    terms (#324) like `connect_spotify`: `accept_terms` is the window's box
    (or the wizard's yes). With neither that nor a stored acceptance of the
    current version, no browser opens and the features stay off; terms
    already accepted are not asked again.
    """
    missing = spotify_grant_needed(s)
    if not missing:
        save(s)
        return s, None
    held = model.switch_off(s, missing)
    save(held)
    if not accept_terms and not terms_accepted_on_disk():
        return held, grant_needs_terms_message(missing, WINDOW_TERMS_STEP)
    if announce is not None:
        announce(_spotify.grant_waiting_message(missing))
    try:
        connect_spotify(
            s.spotify_client_id, model.spotify_features(s), accept_terms=accept_terms
        )
    except Exception as e:  # declined, timed out, port taken: all leave it off
        return held, _spotify.grant_declined_message(missing, str(e))
    still = spotify_grant_needed(s)
    if still:
        # Spotify grants all or nothing, so this is normally `held` again.
        narrower = model.switch_off(s, still)
        if narrower != held:
            save(narrower)
        return narrower, _spotify.grant_declined_message(
            still, "the sign-in came back without it"
        )
    save(s)
    return s, None


def create_counter_sheet() -> CreatedSpreadsheet:
    """Make the counter spreadsheet in the signed-in account's Drive.

    Blocking like the `connect_*` functions above, for the same reason: one
    HTTP round-trip the window runs on a worker thread. Whether one is
    already configured is the caller's call — the window refuses that, so
    nobody makes a second sheet the counts then split across.
    """
    if not sheets_connected():
        raise ValueError("connect Google first — creating a sheet needs the tokens")
    return create_counter_spreadsheet(
        google_auth.make_token_provider(_common.GOOGLE_TOKEN_FILE)
    )


def describe_create_failure(error: Exception) -> str:
    """The status line for a failed *Create spreadsheet*.

    Lives here rather than in the window so it can be read by a test that
    does not need a toolkit. A project with the Sheets API switched off
    already says exactly what to do, so it is shown on its own; anything
    else keeps the prefix that says which button failed (#165).
    """
    if isinstance(error, SheetsApiDisabledError):
        return str(error)
    return f"Could not create the spreadsheet: {error}"


# ── Spotify disconnect (#323) ──────────────────────────────────────────


def disconnect_spotify() -> str:
    """Sign out of Spotify and delete its data; the status line to show.

    Blocking (it asks Spotify for the user id and clears the sheet rows), so
    the window runs it on a worker thread. Never raises: the window shows
    what happened either way.
    """
    from .. import _spotify_data

    try:
        return _spotify_data.describe(_spotify_data.disconnect_spotify())
    except Exception as e:
        return f"Could not finish disconnecting Spotify: {e}. Press Disconnect again."


def spotify_deletion_pending() -> bool:
    """Whether deleting Spotify data from the counter sheet still waits."""
    from .. import _spotify_data

    return bool(_spotify_data.pending_deletions())


# ── Autostart (Windows only) ───────────────────────────────────────────


def autostart_supported() -> bool:
    return sys.platform == "win32"


def autostart_enabled() -> bool | None:
    """Current state, or None when unsupported / unreadable."""
    if not autostart_supported():
        return None
    try:
        from like_spotify.hosts.windows import autostart

        return autostart._autostart_enabled()
    except Exception:
        return None


def set_autostart(enabled: bool) -> None:
    from like_spotify.hosts.windows import autostart

    autostart._autostart_set(enabled)
