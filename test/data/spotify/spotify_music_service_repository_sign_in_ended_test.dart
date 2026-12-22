import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_client.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_disconnect_guard.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_models.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_music_service_repository.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_token_store.dart';
import 'package:like_spotify_mobile_app/domain/entities/music_service_exceptions.dart';
import 'package:mocktail/mocktail.dart';

import '../../helpers/mocks.dart';

/// Spotify ends a sign-in by itself, six months after it was made (#344). The
/// token store is the real one, over the plugin's in-memory storage, since
/// what is left in it is the point.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late MockSpotifyClient client;
  late MockPlatformServiceRepository platform;
  late SpotifyTokenStore store;
  late SpotifyMusicServiceRepository repo;

  /// The refresh tokens Spotify was sent, in order.
  late List<String> sent;

  int epochSecIn(Duration left) =>
      DateTime.now().add(left).millisecondsSinceEpoch ~/ 1000;

  /// Spotify refuses the refresh tokens in [refused] and renews any other.
  void spotifyRefuses(Set<String> refused, {void Function()? meanwhile}) {
    when(() => client.refreshToken(
          refreshToken: any(named: 'refreshToken'),
          clientId: any(named: 'clientId'),
        )).thenAnswer((invocation) async {
      final token = invocation.namedArguments[#refreshToken] as String;
      sent.add(token);
      meanwhile?.call();
      if (refused.contains(token)) throw SpotifyRefreshRefusedException();
      return SpotifyTokenResponse(
        accessToken: 'renewed-from-$token',
        refreshToken: token,
        expiresInSec: 3600,
      );
    });
  }

  setUp(() async {
    FlutterSecureStorage.setMockInitialValues(<String, String>{});
    client = MockSpotifyClient();
    platform = MockPlatformServiceRepository();
    store = SpotifyTokenStore(const FlutterSecureStorage());
    sent = <String>[];
    repo = SpotifyMusicServiceRepository(
      spotifyClient: client,
      tokenStore: store,
      platformServiceRepository: platform,
      likeCountRepository: MockLikeCountRepository(),
      settingsRepository: MockSettingsRepository(),
    );
    when(() => platform.readSpotifyTokens()).thenAnswer((_) async => null);
    when(() => platform.endSpotifySignIn()).thenAnswer((_) async {});
    when(() => platform.syncSpotifyTokens(
          accessToken: any(named: 'accessToken'),
          refreshToken: any(named: 'refreshToken'),
          expiresAtEpochSec: any(named: 'expiresAtEpochSec'),
          clientId: any(named: 'clientId'),
        )).thenAnswer((_) async {});
    await store.saveClientId('client-id');
    await store.save(
      accessToken: 'old-access',
      refreshToken: 'old-refresh',
      expiresAtEpochSec: epochSecIn(const Duration(hours: -1)),
    );
  });

  test('a refused refresh ends the sign-in on both halves and deletes '
      'nothing else', () async {
    spotifyRefuses({'old-refresh'});

    final state = await repo.getAuthState();

    expect(state.signInEnded, isTrue);
    expect(state.connected, isFalse);
    expect(await store.readRefreshToken(), isNull);
    verify(() => platform.endSpotifySignIn()).called(1);
    verifyNever(() => platform.purgeSpotifyData(userId: any(named: 'userId')));

    // The next look says the same without asking Spotify again.
    expect((await repo.getAuthState()).signInEnded, isTrue);
    expect(sent, ['old-refresh']);
  });

  test('a like after that says the sign-in ended', () async {
    spotifyRefuses({'old-refresh'});
    await repo.getAuthState();

    await expectLater(
      repo.likeCurrentTrack(),
      throwsA(isA<MusicServiceSignInEndedException>()),
    );
  });

  test('a server error does not end the sign-in', () async {
    when(() => client.refreshToken(
          refreshToken: any(named: 'refreshToken'),
          clientId: any(named: 'clientId'),
        )).thenThrow(SpotifyApiException(503, 'busy'));

    final state = await repo.getAuthState();

    expect(state.connected, isTrue);
    expect(await store.readRefreshToken(), 'old-refresh');
    verifyNever(() => platform.endSpotifySignIn());
  });

  test('tokens the background half renewed meanwhile are taken over', () async {
    spotifyRefuses({'old-refresh'});
    when(() => platform.readSpotifyTokens()).thenAnswer((_) async => (
          accessToken: 'native-access',
          refreshToken: 'native-refresh',
          expiresAtEpochSec: epochSecIn(const Duration(hours: 1)),
        ));

    final state = await repo.getAuthState();

    expect(state.connected, isTrue);
    expect(state.accessToken, 'native-access');
    expect(await store.readRefreshToken(), 'native-refresh');
    verifyNever(() => platform.endSpotifySignIn());
  });

  test('taken-over tokens that are refused too end the sign-in', () async {
    spotifyRefuses({'old-refresh', 'native-refresh'});
    when(() => platform.readSpotifyTokens()).thenAnswer((_) async => (
          accessToken: 'native-access',
          refreshToken: 'native-refresh',
          expiresAtEpochSec: 0,
        ));

    expect((await repo.getAuthState()).signInEnded, isTrue);
    expect(sent, ['old-refresh', 'native-refresh']);
  });

  test('a disconnect during the refused refresh leaves no ended sign-in '
      'behind', () async {
    spotifyRefuses(
      {'old-refresh'},
      meanwhile: SpotifyDisconnectGuard.disconnected,
    );

    await repo.getAuthState();

    expect(await store.readSignInEnded(), isFalse);
  });

  test('signing in again clears it', () async {
    await store.markSignInEnded();
    expect((await repo.getAuthState()).signInEnded, isTrue);

    await store.save(
      accessToken: 'new-access',
      refreshToken: 'new-refresh',
      expiresAtEpochSec: epochSecIn(const Duration(hours: 1)),
    );

    final state = await repo.getAuthState();
    expect(state.connected, isTrue);
    expect(await store.readSignInEnded(), isFalse);
  });
}
