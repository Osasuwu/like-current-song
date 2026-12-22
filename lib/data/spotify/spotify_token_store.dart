import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../../domain/entities/spotify_feature.dart';
import 'spotify_disconnect_guard.dart';

/// What a `--dart-define-from-file=.env` build was compiled with. Only ever a
/// seed for [SpotifyTokenStore.seedClientId]; once the store holds a client
/// ID, that wins.
const _envSpotifyClientId = String.fromEnvironment('SPOTIFY_CLIENT_ID');

class SpotifyTokenStore {
  static const _keyAccess = 'spotify_access';
  static const _keyRefresh = 'spotify_refresh';
  static const _keyExpiryEpoch = 'spotify_expiry_epoch';
  static const _keyClientId = 'spotify_client_id';
  static const _keyGrantedScopes = 'spotify_granted_scopes';
  static const _keySignInEnded = 'spotify_sign_in_ended';

  final FlutterSecureStorage _storage;

  SpotifyTokenStore(this._storage);

  Future<void> save({
    required String accessToken,
    required String refreshToken,
    required int expiresAtEpochSec,
  }) async {
    await _write(_keyAccess, accessToken);
    await _write(_keyRefresh, refreshToken);
    await _write(_keyExpiryEpoch, expiresAtEpochSec.toString());
    // Working tokens: whatever sign-in ended, this one has not.
    if (SpotifyDisconnectGuard.allowsWrites) {
      await _storage.delete(key: _keySignInEnded);
    }
  }

  /// Spotify ended the sign-in (#344): the tokens go, and [readSignInEnded]
  /// says why there are none until the next [save] or [clear].
  Future<void> markSignInEnded() async {
    if (!SpotifyDisconnectGuard.allowsWrites) return;
    await clear();
    await _write(_keySignInEnded, 'true');
  }

  Future<bool> readSignInEnded() async =>
      await _storage.read(key: _keySignInEnded) == 'true';

  /// A refresh still running when Spotify was disconnected writes nothing
  /// back (#340): checked before each key, since the disconnect can land
  /// between two of them.
  Future<void> _write(String key, String value) async {
    if (!SpotifyDisconnectGuard.allowsWrites) return;
    await _storage.write(key: key, value: value);
  }

  Future<String?> readAccessToken() => _storage.read(key: _keyAccess);

  Future<String?> readRefreshToken() => _storage.read(key: _keyRefresh);

  Future<int?> readExpiryEpochSec() async {
    final raw = await _storage.read(key: _keyExpiryEpoch);
    return int.tryParse(raw ?? '');
  }

  /// The `scope` field of the last token response, as Spotify sent it.
  Future<void> saveGrantedScopes(String scope) => _write(_keyGrantedScopes, scope);

  /// The scopes the current sign-in was granted, or null when no token
  /// response since #322 has said: a sign-in from before it, which asked for
  /// every scope.
  Future<Set<String>?> readGrantedScopes() async {
    final raw = await _storage.read(key: _keyGrantedScopes);
    return raw == null ? null : SpotifyFeature.parseScopes(raw);
  }

  /// Disconnects; the client ID stays, so reconnecting needs no retyping —
  /// the same bargain `YouTubeMusicTokenStore.clearTokens` makes.
  Future<void> clear() async {
    await _storage.delete(key: _keyAccess);
    await _storage.delete(key: _keyRefresh);
    await _storage.delete(key: _keyExpiryEpoch);
    await _storage.delete(key: _keyGrantedScopes);
    await _storage.delete(key: _keySignInEnded);
  }

  /// The Spotify app's client ID, typed into *Connected services*. PKCE means
  /// there is no client secret to go with it.
  Future<void> saveClientId(String clientId) =>
      _storage.write(key: _keyClientId, value: clientId);

  Future<String?> readClientId() => _storage.read(key: _keyClientId);

  /// Carries a build-time `--dart-define` client ID into the store, once, so
  /// an install built from `.env` stays connected without retyping it.
  ///
  /// Only a store that has never been written is seeded: after that what the
  /// user typed wins, including a deliberately cleared value.
  Future<void> seedClientId({String clientId = _envSpotifyClientId}) async {
    if (clientId.isEmpty) return;
    if (await _storage.read(key: _keyClientId) != null) return;
    await saveClientId(clientId);
  }
}
