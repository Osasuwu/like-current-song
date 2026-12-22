import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:url_launcher/url_launcher.dart';

import '../../core/app_constants.dart';
import '../../domain/entities/music_service_exceptions.dart';
import '../../domain/entities/spotify_feature.dart';
import '../../domain/entities/track_info.dart';
import 'spotify_models.dart';

class SpotifyClient {
  final http.Client _http;
  static const _timeout = Duration(seconds: 10);

  /// Set once the generic `/me/library` endpoint has proven unavailable to this
  /// client ID *and* the legacy endpoint has answered in its place, so the rest
  /// of the process skips the doomed first request. Static on purpose: the
  /// answer depends on the client ID, not on the [SpotifyClient] instance.
  static bool _useLegacyLibraryEndpoints = false;

  /// Statuses that mean "this client cannot use `/me/library`", so the legacy
  /// endpoint is worth one retry:
  ///
  /// * **404** — the generic path is not routed for this client at all.
  /// * **403** — Spotify's restricted-access model rejects endpoints outside a
  ///   client's granted set with Forbidden, which is what a client ID
  ///   grandfathered onto the entity-specific endpoints sees here.
  ///
  /// Deliberately excluded: **401** (token — must surface so the caller
  /// refreshes), **429** (rate limit — must surface unchanged), **400** (our own
  /// payload; a retry cannot fix it) and **5xx** (transient). A 403 caused by a
  /// missing scope rather than by endpoint access fails on both forms, and
  /// because the fallback is only remembered after the legacy call *succeeds*,
  /// such a 403 never pins the process to the legacy endpoint.
  static bool _libraryEndpointUnavailable(int statusCode) =>
      statusCode == 403 || statusCode == 404;

  /// Spotify's documented maximum for `PUT /me/library`: 40 URIs per request.
  static const int _libraryUriChunkSize = 40;

  /// Builds `PUT /v1/me/library?uris=<comma-separated list>`.
  ///
  /// `uris` is a **query parameter**, not a request body: the reference page
  /// for `PUT /me/library` lists it with Location `Query` and the example
  /// `uris=spotify%3Atrack%3A…,spotify%3Aalbum%3A…`. Sending
  /// `{"uris": [...]}` as a JSON body instead is rejected as malformed with
  /// 400 every single time (#150), so this deliberately percent-encodes each
  /// URI and joins them with a literal comma — do not "simplify" it back into
  /// a body.
  static Uri _libraryUri(List<String> uris) =>
      Uri.parse('${AppConstants.spotifyApiBase}/me/library').replace(
        query: 'uris=${uris.map(Uri.encodeComponent).join(',')}',
      );

  /// Splits [values] into consecutive lists of at most [size] entries.
  static Iterable<List<String>> _chunked(List<String> values, int size) sync* {
    for (var start = 0; start < values.length; start += size) {
      yield values.sublist(start, min(start + size, values.length));
    }
  }

  SpotifyClient(this._http);

  /// Forgets the cached `/me/library` availability decision.
  ///
  /// Only useful in tests: the decision is meant to live for the whole process.
  static void resetLibraryEndpointCacheForTesting() {
    _useLegacyLibraryEndpoints = false;
  }

  String createCodeVerifier({int length = 64}) {
    const chars =
        'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~';
    final random = Random.secure();
    return List<String>.generate(
      length,
      (_) => chars[random.nextInt(chars.length)],
      growable: false,
    ).join();
  }

  String codeChallenge(String verifier) {
    final digest = sha256.convert(utf8.encode(verifier));
    return base64Url.encode(digest.bytes).replaceAll('=', '');
  }

  /// The consent page URL. [scopes] defaults to what liking alone needs, so a
  /// caller that names no feature asks for no more (#322).
  Uri buildAuthorizeUri({
    required String clientId,
    required String redirectUri,
    required String codeChallenge,
    required String state,
    List<String>? scopes,
  }) {
    final requested =
        scopes ?? SpotifyFeature.scopesFor(const <SpotifyFeature>[]);
    return Uri.parse(AppConstants.spotifyAuthorizeUrl).replace(
      queryParameters: <String, String>{
        'client_id': clientId,
        'response_type': 'code',
        'redirect_uri': redirectUri,
        'code_challenge_method': 'S256',
        'code_challenge': codeChallenge,
        'state': state,
        'scope': requested.join(' '),
      },
    );
  }

  Future<void> launchAuthPage(Uri uri) async {
    final launched = await launchUrl(uri, mode: LaunchMode.externalApplication);
    if (!launched) {
      throw Exception('Failed to open Spotify authentication page');
    }
  }

  Future<SpotifyTokenResponse> exchangeCode({
    required String code,
    required String clientId,
    required String redirectUri,
    required String codeVerifier,
  }) async {
    final response = await _http.post(
      Uri.parse(AppConstants.spotifyTokenUrl),
      headers: <String, String>{
        'Content-Type': 'application/x-www-form-urlencoded',
      },
      body: <String, String>{
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': redirectUri,
        'client_id': clientId,
        'code_verifier': codeVerifier,
      },
    ).timeout(_timeout);

    if (response.statusCode < 200 || response.statusCode > 299) {
      throw SpotifyApiException(response.statusCode, 'Spotify token exchange failed');
    }

    final json = jsonDecode(response.body) as Map<String, dynamic>;
    return SpotifyTokenResponse(
      accessToken: json['access_token'] as String,
      refreshToken: json['refresh_token'] as String? ?? '',
      expiresInSec: json['expires_in'] as int,
      scope: json['scope'] as String?,
    );
  }

  Future<SpotifyTokenResponse> refreshToken({
    required String refreshToken,
    required String clientId,
  }) async {
    final response = await _http.post(
      Uri.parse(AppConstants.spotifyTokenUrl),
      headers: <String, String>{
        'Content-Type': 'application/x-www-form-urlencoded',
      },
      body: <String, String>{
        'grant_type': 'refresh_token',
        'refresh_token': refreshToken,
        'client_id': clientId,
      },
    ).timeout(_timeout);

    if (response.statusCode < 200 || response.statusCode > 299) {
      if (response.statusCode == 400 &&
          _oauthError(response.body) == 'invalid_grant') {
        throw SpotifyRefreshRefusedException();
      }
      throw SpotifyApiException(response.statusCode, 'Spotify token refresh failed');
    }

    final json = jsonDecode(response.body) as Map<String, dynamic>;
    return SpotifyTokenResponse(
      accessToken: json['access_token'] as String,
      refreshToken: json['refresh_token'] as String? ?? refreshToken,
      expiresInSec: json['expires_in'] as int,
      scope: json['scope'] as String?,
    );
  }

  /// The OAuth `error` code of a refused token request, if it has one.
  static String? _oauthError(String body) {
    try {
      final json = jsonDecode(body);
      final error = json is Map<String, dynamic> ? json['error'] : null;
      return error is String ? error : null;
    } on FormatException {
      return null;
    }
  }

  Future<String?> currentTrackId(String accessToken) async {
    final response = await _http.get(
      Uri.parse('${AppConstants.spotifyApiBase}/me/player/currently-playing'),
      headers: <String, String>{'Authorization': 'Bearer $accessToken'},
    ).timeout(_timeout);

    if (response.statusCode == 204) {
      return null;
    }

    if (response.statusCode < 200 || response.statusCode > 299) {
      throw SpotifyApiException(
        response.statusCode,
        'Spotify current track failed: ${response.body}',
      );
    }

    final json = jsonDecode(response.body) as Map<String, dynamic>;
    final item = json['item'] as Map<String, dynamic>?;
    return item?['id'] as String?;
  }

  /// PUT /me/library?uris=`spotify:track:<id>` — saves the track to the user's
  /// library, falling back to the legacy `PUT /me/tracks?ids=` for client IDs
  /// that are still on the entity-specific endpoints.
  Future<void> likeTrack({
    required String trackId,
    required String accessToken,
  }) async {
    await _saveToLibrary(
      accessToken: accessToken,
      uris: <String>['spotify:track:$trackId'],
      legacyRequest: () => _http.put(
        Uri.parse('${AppConstants.spotifyApiBase}/me/tracks?ids=$trackId'),
        headers: <String, String>{'Authorization': 'Bearer $accessToken'},
      ),
      failureMessage: 'Spotify like track failed',
    );
  }

  /// Saves/follows [uris] through the generic `PUT /me/library` endpoint that
  /// replaced `PUT /me/tracks`, `PUT /me/following` and friends in Spotify's
  /// February 2026 API migration.
  ///
  /// The URIs travel in the query string ([_libraryUri]) and are split into
  /// requests of at most [_libraryUriChunkSize] — the documented maximum. A
  /// chunk that fails fails the whole call; the remaining chunks are not sent.
  ///
  /// Client IDs registered before 2026-02-11 were grandfathered onto the
  /// entity-specific endpoints, so when `/me/library` is not available to this
  /// client ([_libraryEndpointUnavailable]) the [legacyRequest] runs once
  /// instead. A successful legacy call is remembered for the process lifetime,
  /// so only the first write of a session pays two round trips.
  Future<void> _saveToLibrary({
    required String accessToken,
    required List<String> uris,
    required Future<http.Response> Function() legacyRequest,
    required String failureMessage,
  }) async {
    if (!_useLegacyLibraryEndpoints) {
      var fallBackToLegacy = false;
      for (final chunk in _chunked(uris, _libraryUriChunkSize)) {
        // No body and no Content-Type: `uris` is a query parameter. See
        // [_libraryUri].
        final response = await _http.put(
          _libraryUri(chunk),
          headers: <String, String>{'Authorization': 'Bearer $accessToken'},
        ).timeout(_timeout);

        if (response.statusCode >= 200 && response.statusCode <= 299) {
          continue;
        }
        if (!_libraryEndpointUnavailable(response.statusCode)) {
          throw SpotifyApiException(
            response.statusCode,
            '$failureMessage: ${response.body}',
          );
        }
        // This client ID has no access to `/me/library` at all, so stop
        // chunking and let the endpoint it replaced take the whole call.
        fallBackToLegacy = true;
        break;
      }
      if (!fallBackToLegacy) {
        return;
      }
    }

    final legacy = await legacyRequest().timeout(_timeout);
    if (legacy.statusCode < 200 || legacy.statusCode > 299) {
      throw SpotifyApiException(
        legacy.statusCode,
        '$failureMessage: ${legacy.body}',
      );
    }
    _useLegacyLibraryEndpoints = true;
  }

  /// Returns full track info (id, name, artists) for the currently playing track.
  Future<TrackInfo?> getCurrentlyPlayingFull(String accessToken) async {
    final response = await _http.get(
      Uri.parse('${AppConstants.spotifyApiBase}/me/player/currently-playing'),
      headers: <String, String>{'Authorization': 'Bearer $accessToken'},
    ).timeout(_timeout);

    if (response.statusCode == 204) return null;

    if (response.statusCode == 401) {
      throw SpotifyAuthException('Token expired');
    }

    if (response.statusCode < 200 || response.statusCode > 299) {
      throw SpotifyApiException(response.statusCode, 'Spotify current track failed');
    }

    final json = jsonDecode(response.body) as Map<String, dynamic>;
    final item = json['item'] as Map<String, dynamic>?;
    if (item == null) return null;

    final id = item['id'] as String?;
    if (id == null || id.isEmpty) return null;

    final name = item['name'] as String? ?? '';
    final artists = item['artists'] as List<dynamic>? ?? <dynamic>[];
    final artistIds = <String>[];
    final artistNames = <String>[];
    for (final artist in artists) {
      final a = artist as Map<String, dynamic>;
      final aid = a['id'] as String?;
      if (aid != null && aid.isNotEmpty) {
        artistIds.add(aid);
        artistNames.add(a['name'] as String? ?? '');
      }
    }

    return TrackInfo(
      trackId: id,
      trackName: name,
      artistIds: artistIds,
      artistNames: artistNames,
    );
  }

  /// GET /me — returns the current user's Spotify ID.
  Future<String?> getCurrentUserId(String accessToken) async {
    final response = await _http.get(
      Uri.parse('${AppConstants.spotifyApiBase}/me'),
      headers: <String, String>{'Authorization': 'Bearer $accessToken'},
    ).timeout(_timeout);
    if (response.statusCode < 200 || response.statusCode > 299) return null;
    final json = jsonDecode(response.body) as Map<String, dynamic>;
    final id = json['id'] as String?;
    return (id != null && id.isNotEmpty) ? id : null;
  }

  /// GET /me/playlists — paginated.
  Future<SpotifyPlaylistPage> getUserPlaylists(
    String accessToken, {
    int offset = 0,
    int limit = 50,
  }) async {
    final response = await _http.get(
      Uri.parse('${AppConstants.spotifyApiBase}/me/playlists?limit=$limit&offset=$offset'),
      headers: <String, String>{'Authorization': 'Bearer $accessToken'},
    ).timeout(_timeout);
    if (response.statusCode < 200 || response.statusCode > 299) {
      throw SpotifyApiException(response.statusCode, 'Spotify get playlists failed');
    }
    final json = jsonDecode(response.body) as Map<String, dynamic>;
    final items = json['items'] as List<dynamic>? ?? <dynamic>[];
    final total = json['total'] as int? ?? 0;
    return SpotifyPlaylistPage(
      items: items.map((e) {
        final p = e as Map<String, dynamic>;
        return SpotifyPlaylistItem(
          id: p['id'] as String? ?? '',
          name: p['name'] as String? ?? '',
        );
      }).toList(growable: false),
      total: total,
    );
  }

  /// POST /users/{userId}/playlists — create a new playlist, returns its ID.
  Future<String> createPlaylist(
    String accessToken, {
    required String userId,
    required String name,
    bool public = false,
    String description = 'Managed by Like Current Song',
  }) async {
    final response = await _http.post(
      Uri.parse('${AppConstants.spotifyApiBase}/users/$userId/playlists'),
      headers: <String, String>{
        'Authorization': 'Bearer $accessToken',
        'Content-Type': 'application/json',
      },
      body: jsonEncode(<String, dynamic>{
        'name': name,
        'public': public,
        'description': description,
      }),
    ).timeout(_timeout);
    if (response.statusCode < 200 || response.statusCode > 299) {
      throw SpotifyApiException(response.statusCode, 'Spotify create playlist failed');
    }
    final json = jsonDecode(response.body) as Map<String, dynamic>;
    return json['id'] as String;
  }

  /// POST /playlists/{playlistId}/tracks — add tracks by URI.
  Future<void> addTracksToPlaylist(
    String accessToken, {
    required String playlistId,
    required List<String> trackUris,
  }) async {
    final response = await _http.post(
      Uri.parse('${AppConstants.spotifyApiBase}/playlists/$playlistId/tracks'),
      headers: <String, String>{
        'Authorization': 'Bearer $accessToken',
        'Content-Type': 'application/json',
      },
      body: jsonEncode(<String, dynamic>{'uris': trackUris}),
    ).timeout(_timeout);
    if (response.statusCode < 200 || response.statusCode > 299) {
      throw SpotifyApiException(response.statusCode, 'Spotify add to playlist failed');
    }
  }

  /// GET /playlists/{playlistId}/tracks — whether [trackId] is in the
  /// playlist, paging through all of it.
  ///
  /// A `next` link is followed only on the Spotify API host, because the
  /// token goes with every page request. Items without a track id (local
  /// files, removed tracks) are skipped. Throws [SpotifyApiException] when
  /// Spotify refuses a page, so the caller can tell "not there" from "could
  /// not look".
  Future<bool> playlistContainsTrack(
    String accessToken, {
    required String playlistId,
    required String trackId,
  }) async {
    String? url = '${AppConstants.spotifyApiBase}/playlists/$playlistId/tracks'
        '?limit=100&fields=items(track(id)),next';
    while (url != null) {
      final response = await _http.get(
        Uri.parse(url),
        headers: <String, String>{'Authorization': 'Bearer $accessToken'},
      ).timeout(_timeout);
      if (response.statusCode < 200 || response.statusCode > 299) {
        throw SpotifyApiException(response.statusCode, 'Spotify read playlist failed');
      }
      final json = jsonDecode(response.body) as Map<String, dynamic>;
      final items = json['items'] as List<dynamic>? ?? <dynamic>[];
      for (final item in items) {
        final track = (item as Map<String, dynamic>?)?['track'];
        if (track is Map<String, dynamic> && track['id'] == trackId) {
          return true;
        }
      }
      final next = json['next'];
      url = next is String && next.startsWith('https://api.spotify.com/')
          ? next
          : null;
    }
    return false;
  }

  /// DELETE /playlists/{playlistId}/tracks — remove tracks by URI.
  Future<void> removeTracksFromPlaylist(
    String accessToken, {
    required String playlistId,
    required List<String> trackUris,
  }) async {
    final request = http.Request(
      'DELETE',
      Uri.parse('${AppConstants.spotifyApiBase}/playlists/$playlistId/tracks'),
    );
    request.headers['Authorization'] = 'Bearer $accessToken';
    request.headers['Content-Type'] = 'application/json';
    request.body = jsonEncode(<String, dynamic>{
      'tracks': trackUris.map((uri) => <String, String>{'uri': uri}).toList(),
    });

    final streamed = await _http.send(request).timeout(_timeout);
    if (streamed.statusCode < 200 || streamed.statusCode > 299) {
      throw SpotifyApiException(streamed.statusCode, 'Spotify remove from playlist failed');
    }
  }

  /// PUT /me/library?uris=`spotify:artist:<id>` — follows artists, in requests
  /// of at most 40 URIs, falling back to the legacy
  /// `PUT /me/following?type=artist` for client IDs that are still on the
  /// entity-specific endpoints.
  Future<void> followArtists(
    String accessToken, {
    required List<String> artistIds,
  }) async {
    await _saveToLibrary(
      accessToken: accessToken,
      uris: artistIds.map((id) => 'spotify:artist:$id').toList(growable: false),
      legacyRequest: () => _http.put(
        Uri.parse(
          '${AppConstants.spotifyApiBase}/me/following?type=artist&ids=${artistIds.join(",")}',
        ),
        headers: <String, String>{'Authorization': 'Bearer $accessToken'},
      ),
      failureMessage: 'Spotify follow artists failed',
    );
  }

  /// GET /me/tracks — paginated saved (liked) tracks. Reading the library is
  /// not among the endpoints replaced by `/me/library`, so this one stays.
  Future<SpotifySavedTrackPage> getSavedTracks(
    String accessToken, {
    int offset = 0,
    int limit = 50,
  }) async {
    final response = await _http.get(
      Uri.parse('${AppConstants.spotifyApiBase}/me/tracks?limit=$limit&offset=$offset'),
      headers: <String, String>{'Authorization': 'Bearer $accessToken'},
    ).timeout(_timeout);
    if (response.statusCode < 200 || response.statusCode > 299) {
      throw SpotifyApiException(response.statusCode, 'Spotify get saved tracks failed');
    }
    final json = jsonDecode(response.body) as Map<String, dynamic>;
    final items = json['items'] as List<dynamic>? ?? <dynamic>[];
    final total = json['total'] as int? ?? 0;
    return SpotifySavedTrackPage(
      items: items.map((e) {
        final saved = e as Map<String, dynamic>;
        final track = saved['track'] as Map<String, dynamic>;
        final artists = track['artists'] as List<dynamic>? ?? <dynamic>[];
        return SpotifySavedTrack(
          id: track['id'] as String? ?? '',
          name: track['name'] as String? ?? '',
          uri: track['uri'] as String? ?? '',
          artists: artists.map((a) {
            final artist = a as Map<String, dynamic>;
            return SpotifySavedTrackArtist(
              id: artist['id'] as String? ?? '',
              name: artist['name'] as String? ?? '',
            );
          }).toList(growable: false),
        );
      }).toList(growable: false),
      total: total,
    );
  }
}

/// Thrown when a Spotify API call returns a non-2xx response, carrying the
/// real HTTP status code so callers/logs can surface it instead of just the
/// message text.
class SpotifyApiException implements MusicServiceHttpException {
  @override
  final int statusCode;
  final String message;
  SpotifyApiException(this.statusCode, this.message);
  @override
  String toString() => 'SpotifyApiException($statusCode): $message';
}

/// Spotify answered a refresh with `invalid_grant`: the refresh token is no
/// longer good. Either a newer one has replaced it, or the sign-in is over,
/// six months after it was made or once the user removed the app's access
/// (#344). A retry with the same token cannot work.
class SpotifyRefreshRefusedException extends SpotifyApiException {
  SpotifyRefreshRefusedException() : super(400, 'the refresh token was refused');
}

/// Thrown when Spotify returns 401, signaling the caller should refresh and retry.
class SpotifyAuthException extends SpotifyApiException {
  SpotifyAuthException(String message) : super(401, message);
  @override
  String toString() => 'SpotifyAuthException: $message';
}
