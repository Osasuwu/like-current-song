"""Spotify MusicProvider — default flavor.

Ported from `tools/spotify_liker.py`. Sync `requests` wrapped in
`asyncio.to_thread` so the extension presents an async surface without
rewriting the I/O. PKCE OAuth, tokens stored under the host config dir.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.server
import json
import secrets
import socketserver
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

import requests

from like_spotify.core.errors import AuthError, RateLimited, SignInEnded, TransientError
from like_spotify.core.music_provider import MusicProvider
from like_spotify.core.types import CurrentTrack, TrackLink

DOMAIN = "spotify"

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"

#: Spotify Developer Policy II.4 (#343): a track's name comes with a link to
#: the track on Spotify. The wording is one of those Spotify's branding
#: guidelines allow; the phone's `SpotifyAttribution` widget uses it too.
TRACK_PAGE = "https://open.spotify.com/track"
LINK_TEXT = "LISTEN ON SPOTIFY"

REDIRECT_PORT = 8793
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback"

# ── Scopes per feature (#322) ─────────────────────────────────────────
#
# Spotify Developer Terms V.3 and Policy I.1.1 allow asking only for what the
# app needs to run. So a sign-in asks for the like path's scopes plus those of
# the features that are switched on, and switching a feature on later signs in
# again for what it adds. This is the one list of Spotify scopes on the
# desktop half: the hosts say which features are on
# (`hosts/settings/model.py::spotify_features`), never which scopes they need.

#: The like itself, always asked for.
LIKE = "like"
#: The like playlist (`like.destination` playlist/both), archive clean-up and
#: its discard hotkey, and the best playlist.
PLAYLISTS = "playlists"
#: Auto-follow an artist past the threshold.
FOLLOW_ARTIST = "follow_artist"

FEATURE_SCOPES: dict[str, tuple[str, ...]] = {
    LIKE: (
        # PUT/DELETE /me/library (legacy /me/tracks): the like, the discard
        # hotkey's dislike and the undo.
        "user-library-modify",
        # GET /me/library/contains (legacy /me/tracks/contains): whether the
        # song was saved before, so an undo keeps a save the user made.
        "user-library-read",
        # GET /me/player/currently-playing: which song to like.
        "user-read-playback-state",
    ),
    PLAYLISTS: (
        # GET /me/playlists (found by name), GET /playlists/{id}/tracks.
        "playlist-read-private",
        # POST /users/{id}/playlists (created private), POST/DELETE
        # /playlists/{id}/tracks on a private playlist.
        "playlist-modify-private",
        # POST/DELETE /playlists/{id}/tracks on a public playlist.
        "playlist-modify-public",
    ),
    FOLLOW_ARTIST: (
        # PUT/DELETE /me/library with an artist URI (legacy /me/following):
        # the follow and its undo.
        "user-follow-modify",
        # GET /me/library/contains (legacy /me/following/contains): whether
        # the artist was followed before, so an undo keeps that follow.
        "user-follow-read",
    ),
}

#: What the user calls each feature, for messages.
FEATURE_LABELS: dict[str, str] = {
    LIKE: "Liking",
    PLAYLISTS: "Playlist actions",
    FOLLOW_ARTIST: "Follow artist",
}


def _ordered(features) -> list[str]:
    wanted = set(features)
    unknown = sorted(wanted - FEATURE_SCOPES.keys())
    if unknown:
        raise ValueError(f"unknown Spotify feature {unknown[0]!r}")
    return [f for f in FEATURE_SCOPES if f in wanted]


def _joined_scopes(features) -> str:
    return " ".join(s for f in _ordered(features) for s in FEATURE_SCOPES[f])


def scopes_for(features) -> str:
    """The `scope` to ask for: the like's plus those of `features`, once
    each, in declaration order, space-separated as OAuth wants it."""
    return _joined_scopes({LIKE, *features})


def parse_scopes(text: str) -> frozenset[str]:
    """Read the space-separated `scope` field of a token response."""
    return frozenset(s for s in str(text).split(" ") if s)


def missing_from(granted: frozenset[str] | None, features) -> tuple[str, ...]:
    """Of `features`, those whose scopes `granted` lacks, in declaration order.

    `granted=None` is a sign-in from before #322 that has not been refreshed
    since. Those asked for every scope, so nothing is missing and nobody is
    sent to sign in again.
    """
    if granted is None:
        return ()
    return tuple(
        f for f in _ordered(features) if not set(FEATURE_SCOPES[f]) <= granted
    )


def grant_waiting_message(features) -> str:
    """Shown while Spotify's consent page for `features` is open."""
    order = _ordered(features)
    names = " and ".join(FEATURE_LABELS[f] for f in order)
    scopes = _joined_scopes(order)
    if len(order) == 1:
        return (
            f"{names} needs a Spotify permission this sign-in does not have "
            f"yet ({scopes}). Approve it on the Spotify page that opens; until "
            "then it stays off."
        )
    return (
        f"{names} need Spotify permissions this sign-in does not have yet "
        f"({scopes}). Approve them on the Spotify page that opens; until then "
        "they stay off."
    )


def grant_declined_message(features, reason: str) -> str:
    """Why `features` stayed off after a re-authorization did not grant them."""
    order = _ordered(features)
    names = " and ".join(FEATURE_LABELS[f] for f in order)
    scopes = _joined_scopes(order)
    if len(order) == 1:
        return (
            f"{names} stays off: Spotify did not grant the permission it needs "
            f"({scopes}) — {reason}. Switch it on again to retry."
        )
    return (
        f"{names} stay off: Spotify did not grant the permissions they need "
        f"({scopes}) — {reason}. Switch them on again to retry."
    )

# Statuses that mean "this client ID cannot use the generic `/me/library`
# endpoints", so the entity-specific endpoint they replaced is worth one retry:
#
#   404 — the generic path is not routed for this client at all.
#   403 — Spotify's restricted-access model answers endpoints outside a
#         client's granted set with Forbidden, which is what a client ID
#         grandfathered onto the entity-specific endpoints sees here.
#
# Deliberately excluded: 401 (token — must surface so the caller refreshes),
# 429 (rate limit — must surface unchanged), 400 (our own payload; a retry
# cannot fix it) and 5xx (transient). A 403 caused by a missing scope rather
# than by endpoint access fails on both forms, and since the fallback is only
# remembered once the legacy call *succeeds*, such a 403 never pins the process
# to the legacy endpoints.
LIBRARY_FALLBACK_STATUSES = frozenset({403, 404})

#: The key that takes the tokens' place in the token file once Spotify has
#: ended the sign-in (#344). The file stays: one that is gone reads as a
#: disconnect, which deletes the user's data.
SIGN_IN_ENDED = "sign_in_ended"

#: Spotify ends every sign-in six months after it was made (since 2026-07-20),
#: and one whose access the user removed on their Spotify account page.
SIGN_IN_ENDED_MESSAGE = (
    "Spotify has ended your sign-in, as it does six months after each one. "
    "Sign in again: Settings, then Connect. Your like counts are kept."
)

#: Next to the token file: how many times Spotify was disconnected here, as a
#: bare integer (#340). Holds no Spotify data. A provider, a tray or a one-shot
#: like that saw another count when it began belongs to an earlier session,
#: even when a reconnect has put a token file back since.
DISCONNECTS_FILE_NAME = "spotify_disconnects"


def disconnects(config_dir: Path) -> int | None:
    """The disconnects counted in *config_dir*: 0 with no file, None when the
    file cannot be read as a count (another process is writing it)."""
    path = Path(config_dir) / DISCONNECTS_FILE_NAME
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except FileNotFoundError:
        return 0
    except (OSError, ValueError):
        return None


def count_disconnect(config_dir: Path) -> None:
    """Counts one disconnect in *config_dir*, before its deletions run."""
    path = Path(config_dir) / DISCONNECTS_FILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(str((disconnects(config_dir) or 0) + 1), encoding="utf-8")
    # Atomic, so a reader never sees half a number.
    tmp.replace(path)


class SpotifyMusicProvider(MusicProvider):
    # Set once the generic `/me/library` endpoints have proven unavailable to
    # this client ID *and* an entity-specific endpoint has answered in their
    # place, so the rest of the process skips the doomed first request. Class
    # level on purpose: the answer depends on the client ID, not on the
    # instance.
    _use_legacy_library_endpoints = False

    def __init__(self, client_id: str, token_path: Path) -> None:
        if not client_id:
            raise ValueError("spotify client_id is required")
        self._client_id = client_id
        self._token_path = token_path
        self._tokens: dict = _load_tokens(token_path)
        # #323 — a token file this provider was loaded from, and that is gone
        # now, was deleted by a disconnect (the CLI or the Settings window,
        # another process): the copy in memory must not be used, nor
        # refreshed and written back.
        self._loaded_from_file = token_path.exists()
        # #340 — a disconnect counted since then is one even if a reconnect has
        # put a token file back: those are the next session's tokens.
        self._disconnects_seen = disconnects(token_path.parent)
        self._lock = threading.Lock()
        self._user_id_cache: str | None = None
        # Unlike the cache, kept when a disconnect is noticed (#323): a host
        # whose work was still running then owes that user's sheet rows again.
        # In memory only.
        self._served_user_id: str | None = None

    @property
    def served_user_id(self) -> str | None:
        """The Spotify user id this provider last answered, if any (#323)."""
        return self._served_user_id

    # ── MusicProvider ─────────────────────────────────────────────────

    async def get_currently_playing(self) -> CurrentTrack | None:
        return await asyncio.to_thread(self._get_currently_playing_sync)

    async def like(self, track: CurrentTrack) -> None:
        await asyncio.to_thread(self._like_sync, track.provider_track_id)

    async def is_liked(self, track: CurrentTrack) -> bool:
        return await asyncio.to_thread(self._is_liked_sync, track.provider_track_id)

    async def user_id(self) -> str:
        if self._user_id_cache:
            return self._user_id_cache
        self._user_id_cache = await asyncio.to_thread(self._fetch_user_id_sync)
        return self._user_id_cache

    # ── Playlist API (used by Spotify-flavored Actions — NOT on the abstract base) ──

    async def find_playlist_by_name(self, name: str) -> str | None:
        """Case-insensitive lookup over the user's library playlists (owned
        + followed; the `/me/playlists` endpoint returns both). None if absent."""
        return await asyncio.to_thread(self._find_playlist_by_name_sync, name)

    async def get_playlist_track_ids(self, playlist_id: str) -> set[str]:
        """Snapshot of track IDs in the playlist. One paged fetch."""
        return await asyncio.to_thread(self._get_playlist_track_ids_sync, playlist_id)

    async def remove_track_from_playlist(self, track_id: str, playlist_id: str) -> None:
        await asyncio.to_thread(
            self._remove_track_from_playlist_sync, track_id, playlist_id
        )

    async def add_track_to_playlist(self, track_id: str, playlist_id: str) -> None:
        await asyncio.to_thread(
            self._add_track_to_playlist_sync, track_id, playlist_id
        )

    async def find_or_create_playlist(self, name: str) -> str:
        """Return the id of the playlist with `name`, creating a private
        one under the current user if absent. Idempotent."""
        return await asyncio.to_thread(self._find_or_create_playlist_sync, name)

    async def follow_artist(self, artist_id: str) -> None:
        await asyncio.to_thread(self._follow_artist_sync, artist_id)

    # ── UnlikeCapableProvider / UnfollowCapableProvider (#270) ────────

    async def unlike(self, track: CurrentTrack) -> None:
        """Take back a like: the track leaves the library, as `dislike` does
        on Spotify. Idempotent."""
        await asyncio.to_thread(self._dislike_sync, track.provider_track_id)

    async def is_following_artist(self, artist_id: str) -> bool:
        return await asyncio.to_thread(self._is_following_artist_sync, artist_id)

    async def unfollow_artist(self, artist_id: str) -> None:
        await asyncio.to_thread(self._unfollow_artist_sync, artist_id)

    # ── DislikeCapableProvider ────────────────────────────────────────

    async def dislike(self, track: CurrentTrack) -> None:
        """Take the track back out of the user's library — the strongest
        negative signal Spotify's Web API offers.

        Spotify has **no dislike endpoint**. The "hide this song" X in the
        official clients is client-side only and is not exposed to third
        parties, so this is deliberately not a thumbs-down: it is the exact
        inverse of `like`, undoing a save and nothing more. It does not tell
        the recommender anything. YouTube Music's `dislike` really does (see
        `DislikeCapableProvider`), and the docs say so per service rather
        than pretending the two are equivalent.

        Idempotent: removing a track that was never saved returns 200.
        """
        await asyncio.to_thread(self._dislike_sync, track.provider_track_id)

    # ── Auth (sync, called from setup; safe outside event loop) ───────

    @property
    def has_tokens(self) -> bool:
        return bool(self._tokens.get("access_token"))

    @property
    def sign_in_ended(self) -> bool:
        """Whether Spotify ended this sign-in, and none has been made since."""
        return bool(self._tokens.get(SIGN_IN_ENDED))

    @property
    def granted_scopes(self) -> frozenset[str] | None:
        """The scopes this sign-in holds, or None for one from before #322
        that has not been refreshed since (it holds the old full set)."""
        if "scope" not in self._tokens:
            return None
        return parse_scopes(self._tokens["scope"])

    def missing_features(self, features) -> tuple[str, ...]:
        """Of `features`, those this sign-in lacks a scope for. Signed out
        there is no stored scope, so nothing: the next sign-in asks for them
        anyway."""
        return missing_from(self.granted_scopes, features)

    def authorize(self, features=()) -> None:
        """PKCE flow: open browser, wait for callback, persist tokens.

        Asks for the like's scopes plus those of `features` (#322). The stored
        sign-in is replaced only when Spotify grants them; declining on the
        consent page raises `AuthError` and keeps the old one.
        """
        requested = scopes_for(features)
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        state = secrets.token_hex(8)
        params = {
            "client_id": self._client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
            "state": state,
            "scope": requested,
        }
        url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"

        captured: dict[str, str | None] = {"code": None, "state": None, "error": None}
        event = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                captured["code"] = qs.get("code", [None])[0]
                captured["state"] = qs.get("state", [None])[0]
                # Spotify's answer to Cancel on the consent page.
                captured["error"] = qs.get("error", [None])[0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(
                    b"<h2 style='font-family:sans-serif;margin:40px'>"
                    b"Authorized! You can close this tab.</h2>"
                )
                event.set()

            def log_message(self, *_args):
                pass

        server = socketserver.TCPServer(("127.0.0.1", REDIRECT_PORT), Handler)
        threading.Thread(target=server.handle_request, daemon=True).start()
        webbrowser.open(url)
        event.wait(timeout=120)
        server.server_close()

        if captured["error"]:
            raise AuthError(f"Spotify sign-in was declined ({captured['error']})")
        if not captured["code"]:
            raise AuthError("authorization timed out (120s)")
        if captured["state"] != state:
            raise AuthError("state mismatch in OAuth callback")

        r = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": captured["code"],
                "redirect_uri": REDIRECT_URI,
                "client_id": self._client_id,
                "code_verifier": verifier,
            },
            timeout=10,
        )
        if r.status_code >= 400:
            raise AuthError(f"token exchange failed ({r.status_code}): {r.text}")
        tokens = _augment_tokens(r.json())
        # Spotify grants all or nothing, so a response that leaves `scope`
        # out was granted what was asked for.
        tokens.setdefault("scope", requested)
        self._tokens = tokens
        _save_tokens(self._token_path, self._tokens)
        self._loaded_from_file = True
        self._disconnects_seen = disconnects(self._token_path.parent)

    # ── Internals ─────────────────────────────────────────────────────

    def _disconnected_locked(self) -> bool:
        if self._loaded_from_file and not self._token_path.exists():
            return True
        now = disconnects(self._token_path.parent)
        seen = self._disconnects_seen
        return now is not None and seen is not None and now != seen

    def _drop_session_locked(self) -> AuthError:
        self._tokens = {}
        self._user_id_cache = None
        return AuthError("Spotify was disconnected; connect it again in Settings")

    def _access_token(self) -> str:
        with self._lock:
            if self._disconnected_locked():
                raise self._drop_session_locked()
            if self.sign_in_ended:
                # Signed in again since, in the Settings window or another
                # process: its tokens are in the file by now. Maybe to another
                # account, so the user id is asked again.
                self._tokens = _load_tokens(self._token_path)
                self._user_id_cache = None
            if self.sign_in_ended:
                raise SignInEnded(SIGN_IN_ENDED_MESSAGE)
            if not self._tokens.get("refresh_token") and not self._tokens.get("access_token"):
                raise AuthError("not authenticated; run `like-current-song --setup` first")
            if time.time() > self._tokens.get("expires_at", 0) - 60:
                self._refresh_locked()
            return self._tokens["access_token"]

    def _refresh_locked(self) -> None:
        refused = self._tokens["refresh_token"]
        r = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refused,
                "client_id": self._client_id,
            },
            timeout=10,
        )
        if r.status_code == 400 and _oauth_error(r) == "invalid_grant":
            self._refresh_refused_locked(refused)
            return
        if r.status_code in (400, 401):
            raise AuthError(f"refresh rejected ({r.status_code}): {r.text}")
        if r.status_code >= 500:
            raise TransientError(f"token endpoint 5xx: {r.status_code}")
        if r.status_code >= 400:
            raise AuthError(f"token refresh failed: {r.status_code} {r.text}")
        fresh = r.json()
        self._tokens["access_token"] = fresh["access_token"]
        self._tokens["expires_at"] = time.time() + fresh["expires_in"]
        if "refresh_token" in fresh:
            self._tokens["refresh_token"] = fresh["refresh_token"]
        # A pre-#322 sign-in learns its real grant here; a response that
        # leaves `scope` out keeps the stored one.
        if "scope" in fresh:
            self._tokens["scope"] = fresh["scope"]
        if self._disconnected_locked():
            # Disconnected while the refresh was on the wire, and maybe
            # connected again: the file, if any, is the next session's (#340).
            raise self._drop_session_locked()
        try:
            # Never re-creates the file: a disconnect may have deleted it while
            # the refresh was on the wire (#323), and the tokens must stay gone.
            _save_tokens(self._token_path, self._tokens, must_exist=self._loaded_from_file)
        except FileNotFoundError:
            raise self._drop_session_locked() from None

    def _refresh_refused_locked(self, refused: str) -> None:
        """Spotify says the refresh token *refused* is no longer good (#344).

        Another process (the Settings window, a one-shot like) may have
        replaced it: Spotify can hand out a new one on every refresh. Then the
        file holds the newer one, and that is used. Otherwise the sign-in is
        over: the tokens go, here and in the file, and nothing else does.
        """
        if self._disconnected_locked():
            raise self._drop_session_locked()
        stored = _load_tokens(self._token_path)
        if stored.get("refresh_token") not in (None, refused):
            self._tokens = stored
            if time.time() > stored.get("expires_at", 0) - 60:
                self._refresh_locked()
            return
        self._tokens = {SIGN_IN_ENDED: True}
        try:
            _save_tokens(self._token_path, self._tokens, must_exist=self._loaded_from_file)
        except FileNotFoundError:
            raise self._drop_session_locked() from None
        raise SignInEnded(SIGN_IN_ENDED_MESSAGE)

    def _get_currently_playing_sync(self) -> CurrentTrack | None:
        token = self._access_token()
        r = requests.get(
            f"{API_BASE}/me/player/currently-playing",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5,
        )
        if r.status_code == 204:
            return None
        _raise_for_status(r)
        item = r.json().get("item")
        if not item:
            return None
        duration_ms = item.get("duration_ms")
        return CurrentTrack(
            provider=DOMAIN,
            provider_track_id=item["id"],
            title=item.get("name", ""),
            artists=tuple(a["name"] for a in item.get("artists", []) if a.get("name")),
            artist_ids=tuple(a["id"] for a in item.get("artists", []) if a.get("id")),
            link=TrackLink(url=f"{TRACK_PAGE}/{item['id']}", text=LINK_TEXT),
            album=(item.get("album") or {}).get("name"),
            duration_ms=duration_ms if isinstance(duration_ms, int) else None,
        )

    def _write_library(self, request, uri: str, legacy_call) -> None:
        """Write `uri` through the generic `/me/library` endpoint that replaced
        `PUT /me/tracks`, `DELETE /me/tracks`, `PUT /me/following` and friends
        in Spotify's February 2026 API migration. `request` is the verb to use
        — `requests.put` to save, `requests.delete` to take back out.

        `uris` is a *query* parameter — a comma-separated list, maximum 40 —
        not a request body, which is why this passes `params=` and sends no
        body and no `Content-Type` at all. The JSON-body form is rejected as
        malformed with 400 every time (#150); don't "simplify" it back. Only
        one URI is ever written per call here, so the 40 maximum is out of
        reach and nothing needs chunking.

        Client IDs registered before 2026-02-11 were grandfathered onto the
        entity-specific endpoints, so when `/me/library` is unavailable to this
        client (see `LIBRARY_FALLBACK_STATUSES`) `legacy_call(token)` runs once
        instead. A successful legacy call is remembered for the process
        lifetime, so only the first write of a session pays two round trips.
        """
        token = self._access_token()
        if not SpotifyMusicProvider._use_legacy_library_endpoints:
            r = request(
                f"{API_BASE}/me/library",
                headers={"Authorization": f"Bearer {token}"},
                params={"uris": uri},
                timeout=5,
            )
            if 200 <= r.status_code < 300:
                return
            if r.status_code not in LIBRARY_FALLBACK_STATUSES:
                _raise_for_status(r)

        _raise_for_status(legacy_call(token))
        SpotifyMusicProvider._use_legacy_library_endpoints = True

    def _save_to_library(self, uri: str, legacy_call) -> None:
        self._write_library(requests.put, uri, legacy_call)

    def _remove_from_library(self, uri: str, legacy_call) -> None:
        self._write_library(requests.delete, uri, legacy_call)

    def _like_sync(self, track_id: str) -> None:
        def legacy(token: str):
            return requests.put(
                f"{API_BASE}/me/tracks",
                headers={"Authorization": f"Bearer {token}"},
                params={"ids": track_id},
                timeout=5,
            )

        self._save_to_library(f"spotify:track:{track_id}", legacy)

    def _dislike_sync(self, track_id: str) -> None:
        def legacy(token: str):
            return requests.delete(
                f"{API_BASE}/me/tracks",
                headers={"Authorization": f"Bearer {token}"},
                params={"ids": track_id},
                timeout=5,
            )

        self._remove_from_library(f"spotify:track:{track_id}", legacy)

    def _is_liked_sync(self, track_id: str) -> bool:
        """`GET /me/library/contains`, falling back to `GET /me/tracks/contains`
        under the same rule as `_save_to_library`."""
        return self._library_contains(
            f"spotify:track:{track_id}", "/me/tracks/contains", {"ids": track_id}
        )

    def _is_following_artist_sync(self, artist_id: str) -> bool:
        return self._library_contains(
            f"spotify:artist:{artist_id}",
            "/me/following/contains",
            {"type": "artist", "ids": artist_id},
        )

    def _library_contains(self, uri: str, legacy_path: str, legacy_params) -> bool:
        """`GET /me/library/contains` for `uri`, falling back to the legacy
        `legacy_path` under the same rule as `_write_library`."""
        token = self._access_token()
        if not SpotifyMusicProvider._use_legacy_library_endpoints:
            r = requests.get(
                f"{API_BASE}/me/library/contains",
                headers={"Authorization": f"Bearer {token}"},
                params={"uris": uri},
                timeout=5,
            )
            if 200 <= r.status_code < 300:
                return _contains_flag(r.json(), uri)
            if r.status_code not in LIBRARY_FALLBACK_STATUSES:
                _raise_for_status(r)

        r = requests.get(
            f"{API_BASE}{legacy_path}",
            headers={"Authorization": f"Bearer {token}"},
            params=legacy_params,
            timeout=5,
        )
        _raise_for_status(r)
        SpotifyMusicProvider._use_legacy_library_endpoints = True
        return _contains_flag(r.json(), uri)

    def _find_playlist_by_name_sync(self, name: str) -> str | None:
        needle = name.strip().lower()
        offset = 0
        while True:
            token = self._access_token()
            r = requests.get(
                f"{API_BASE}/me/playlists",
                headers={"Authorization": f"Bearer {token}"},
                params={"limit": 50, "offset": offset},
                timeout=5,
            )
            _raise_for_status(r)
            data = r.json()
            items = data.get("items", [])
            for p in items:
                if (p.get("name") or "").strip().lower() == needle:
                    return p.get("id")
            if len(items) < 50:
                return None
            offset += 50

    def _get_playlist_track_ids_sync(self, playlist_id: str) -> set[str]:
        ids: set[str] = set()
        offset = 0
        while True:
            token = self._access_token()
            r = requests.get(
                f"{API_BASE}/playlists/{playlist_id}/tracks",
                headers={"Authorization": f"Bearer {token}"},
                params={
                    "limit": 100,
                    "offset": offset,
                    "fields": "items(track(id)),next",
                },
                timeout=10,
            )
            _raise_for_status(r)
            data = r.json()
            for item in data.get("items", []):
                tid = (item.get("track") or {}).get("id")
                if tid:
                    ids.add(tid)
            if not data.get("next"):
                return ids
            offset += 100

    def _remove_track_from_playlist_sync(self, track_id: str, playlist_id: str) -> None:
        token = self._access_token()
        r = requests.delete(
            f"{API_BASE}/playlists/{playlist_id}/tracks",
            headers={"Authorization": f"Bearer {token}"},
            json={"tracks": [{"uri": f"spotify:track:{track_id}"}]},
            timeout=5,
        )
        _raise_for_status(r)

    def _add_track_to_playlist_sync(self, track_id: str, playlist_id: str) -> None:
        token = self._access_token()
        r = requests.post(
            f"{API_BASE}/playlists/{playlist_id}/tracks",
            headers={"Authorization": f"Bearer {token}"},
            json={"uris": [f"spotify:track:{track_id}"]},
            timeout=5,
        )
        _raise_for_status(r)

    def _find_or_create_playlist_sync(self, name: str) -> str:
        existing = self._find_playlist_by_name_sync(name)
        if existing:
            return existing
        # Create under the authenticated user.
        token = self._access_token()
        # _fetch_user_id_sync caches; reusing keeps the create path 1 extra call.
        uid = self._user_id_cache or self._fetch_user_id_sync()
        self._user_id_cache = uid
        r = requests.post(
            f"{API_BASE}/users/{uid}/playlists",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "name": name,
                "public": False,
                "description": "Managed by Like Current Song",
            },
            timeout=5,
        )
        _raise_for_status(r)
        pid = r.json().get("id")
        if not pid:
            raise RuntimeError("playlist create returned no id")
        return pid

    def _follow_artist_sync(self, artist_id: str) -> None:
        def legacy(token: str):
            return requests.put(
                f"{API_BASE}/me/following",
                headers={"Authorization": f"Bearer {token}"},
                params={"type": "artist", "ids": artist_id},
                timeout=5,
            )

        self._save_to_library(f"spotify:artist:{artist_id}", legacy)

    def _unfollow_artist_sync(self, artist_id: str) -> None:
        def legacy(token: str):
            return requests.delete(
                f"{API_BASE}/me/following",
                headers={"Authorization": f"Bearer {token}"},
                params={"type": "artist", "ids": artist_id},
                timeout=5,
            )

        self._remove_from_library(f"spotify:artist:{artist_id}", legacy)

    def _fetch_user_id_sync(self) -> str:
        token = self._access_token()
        r = requests.get(
            f"{API_BASE}/me",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5,
        )
        _raise_for_status(r)
        uid = r.json().get("id")
        if not uid:
            raise AuthError("/me did not return an id")
        self._served_user_id = uid
        return uid


# ── Module-level helpers ──────────────────────────────────────────────


def _load_tokens(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_tokens(path: Path, tokens: dict, *, must_exist: bool = False) -> None:
    """Write *tokens* to *path*. With *must_exist*, only over a file that is
    still there: opening it for update fails when it is gone, so a deletion
    that lands first wins (FileNotFoundError)."""
    data = json.dumps(tokens, indent=2)
    if must_exist:
        with path.open("r+", encoding="utf-8") as f:
            f.write(data)
            f.truncate()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _oauth_error(r: requests.Response) -> str | None:
    """The OAuth `error` code of a refused token request, if it has one."""
    try:
        body = r.json()
    except ValueError:
        return None
    return body.get("error") if isinstance(body, dict) else None


def _augment_tokens(payload: dict) -> dict:
    tokens = dict(payload)
    tokens["expires_at"] = time.time() + tokens.get("expires_in", 3600)
    return tokens


def _contains_flag(body, uri: str) -> bool:
    """Read the saved/not-saved answer for `uri` out of a contains response.

    The legacy `/me/tracks/contains` answers with one boolean per requested id,
    in order. The migration guide documents only the *input* change for
    `/me/library/contains`, so the same list is expected there; a mapping keyed
    by URI is accepted as well rather than trusting one undocumented shape.
    """
    if isinstance(body, dict):
        return bool(body.get(uri))
    return bool(body) and bool(body[0])


def _raise_for_status(r: requests.Response) -> None:
    if 200 <= r.status_code < 300:
        return
    if r.status_code in (401, 403):
        raise AuthError(f"{r.status_code} {r.text}")
    if r.status_code == 429:
        raise RateLimited(r.headers.get("Retry-After", "1"))
    if r.status_code >= 500:
        raise TransientError(f"{r.status_code} {r.text}")
    raise RuntimeError(f"spotify API {r.status_code}: {r.text}")


# ── Factory export (filesystem-convention sentinel) ───────────────────


def MUSIC_PROVIDER(client_id: str, token_path: Path) -> SpotifyMusicProvider:
    """Factory called by the host. Signature widens in #28 (manifest deps)."""
    return SpotifyMusicProvider(client_id=client_id, token_path=token_path)
