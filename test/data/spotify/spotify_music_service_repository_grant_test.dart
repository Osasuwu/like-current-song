import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_client.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_models.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_music_service_repository.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_token_store.dart';
import 'package:like_spotify_mobile_app/domain/entities/rule_config.dart';
import 'package:like_spotify_mobile_app/domain/entities/spotify_feature.dart';
import 'package:like_spotify_mobile_app/domain/repositories/like_count_repository.dart';
import 'package:like_spotify_mobile_app/domain/repositories/platform_service_repository.dart';
import 'package:like_spotify_mobile_app/domain/repositories/settings_repository.dart';
import 'package:mocktail/mocktail.dart';

class MockSpotifyClient extends Mock implements SpotifyClient {}

class MockSpotifyTokenStore extends Mock implements SpotifyTokenStore {}

class MockPlatformServiceRepository extends Mock
    implements PlatformServiceRepository {}

class MockLikeCountRepository extends Mock implements LikeCountRepository {}

class MockSettingsRepository extends Mock implements SettingsRepository {}

/// Which scopes a Spotify sign-in asks for, what it remembers was granted, and
/// what a rule switched on later still waits for (#322).
void main() {
  const likeScopes =
      'user-read-playback-state user-library-modify user-library-read';

  late MockSpotifyClient client;
  late MockSpotifyTokenStore tokens;
  late MockPlatformServiceRepository platform;
  late MockSettingsRepository settings;
  late SpotifyMusicServiceRepository repo;

  /// The named arguments of the last `buildAuthorizeUri` call.
  late Map<Symbol, dynamic> authorizeArgs;

  RuleConfig rules = RuleConfig.defaults();
  Set<String>? granted;

  setUpAll(() {
    registerFallbackValue(<String>[]);
    registerFallbackValue(Uri.parse('https://accounts.spotify.com/authorize'));
  });

  setUp(() {
    client = MockSpotifyClient();
    tokens = MockSpotifyTokenStore();
    platform = MockPlatformServiceRepository();
    settings = MockSettingsRepository();
    rules = RuleConfig.defaults();
    granted = null;
    authorizeArgs = <Symbol, dynamic>{};

    repo = SpotifyMusicServiceRepository(
      spotifyClient: client,
      tokenStore: tokens,
      platformServiceRepository: platform,
      likeCountRepository: MockLikeCountRepository(),
      settingsRepository: settings,
    );

    when(() => settings.loadRuleConfig()).thenAnswer((_) async => rules);
    when(() => tokens.readClientId()).thenAnswer((_) async => 'client-id');
    when(() => tokens.readAccessToken()).thenAnswer((_) async => 'access');
    when(() => tokens.readRefreshToken()).thenAnswer((_) async => 'refresh');
    when(() => tokens.readExpiryEpochSec()).thenAnswer(
      (_) async =>
          DateTime.now().toUtc().add(const Duration(hours: 1)).millisecondsSinceEpoch ~/
          1000,
    );
    when(() => tokens.readGrantedScopes()).thenAnswer((_) async => granted);
    when(() => tokens.save(
          accessToken: any(named: 'accessToken'),
          refreshToken: any(named: 'refreshToken'),
          expiresAtEpochSec: any(named: 'expiresAtEpochSec'),
        )).thenAnswer((_) async {});
    when(() => tokens.saveGrantedScopes(any())).thenAnswer((_) async {});
    when(() => platform.syncSpotifyTokens(
          accessToken: any(named: 'accessToken'),
          refreshToken: any(named: 'refreshToken'),
          expiresAtEpochSec: any(named: 'expiresAtEpochSec'),
          clientId: any(named: 'clientId'),
        )).thenAnswer((_) async {});
    when(() => platform.clearSpotifyUserId()).thenAnswer((_) async {});

    when(() => client.createCodeVerifier()).thenReturn('verifier');
    when(() => client.codeChallenge(any())).thenReturn('challenge');
    when(() => client.buildAuthorizeUri(
          clientId: any(named: 'clientId'),
          redirectUri: any(named: 'redirectUri'),
          codeChallenge: any(named: 'codeChallenge'),
          state: any(named: 'state'),
          scopes: any(named: 'scopes'),
        )).thenAnswer((invocation) {
      authorizeArgs = invocation.namedArguments;
      return Uri.parse('https://accounts.spotify.com/authorize');
    });
    when(() => client.launchAuthPage(any())).thenAnswer((_) async {});
  });

  String requestedScopes() =>
      (authorizeArgs[#scopes] as List<String>).join(' ');

  Uri callback(String query) => Uri.parse(
        'likespotify://auth-callback?$query&state=${authorizeArgs[#state]}',
      );

  void exchangeAnswers({String? scope}) {
    when(() => client.exchangeCode(
          code: any(named: 'code'),
          clientId: any(named: 'clientId'),
          redirectUri: any(named: 'redirectUri'),
          codeVerifier: any(named: 'codeVerifier'),
        )).thenAnswer((_) async => SpotifyTokenResponse(
          accessToken: 'new-access',
          refreshToken: 'new-refresh',
          expiresInSec: 3600,
          scope: scope,
        ));
  }

  group('a sign-in', () {
    test('with every optional feature off asks only for the like scopes',
        () async {
      await repo.beginSpotifyAuthorization();

      expect(requestedScopes(), likeScopes);
    });

    test('asks for the scopes of the features the saved rules switch on',
        () async {
      rules = RuleConfig.defaults().copyWith(followArtistEnabled: true);

      await repo.beginSpotifyAuthorization();

      expect(requestedScopes(), '$likeScopes user-follow-modify');
    });

    test('remembers the scopes the token response says were granted',
        () async {
      exchangeAnswers(scope: 'user-library-modify user-library-read');
      await repo.beginSpotifyAuthorization();

      await repo.completeAuthorization(callback('code=abc'));

      verify(() => tokens.saveGrantedScopes(
            'user-library-modify user-library-read',
          )).called(1);
    });

    test('remembers what it asked for when the response does not say',
        () async {
      exchangeAnswers();
      await repo.beginSpotifyAuthorization();

      await repo.completeAuthorization(callback('code=abc'));

      verify(() => tokens.saveGrantedScopes(likeScopes)).called(1);
    });

    test('declined on the consent page fails and keeps the old tokens',
        () async {
      exchangeAnswers();
      await repo.beginSpotifyAuthorization();

      await expectLater(
        repo.completeAuthorization(callback('error=access_denied')),
        throwsA(predicate((e) => e.toString().contains('access_denied'))),
      );
      verifyNever(() => tokens.save(
            accessToken: any(named: 'accessToken'),
            refreshToken: any(named: 'refreshToken'),
            expiresAtEpochSec: any(named: 'expiresAtEpochSec'),
          ));
      verifyNever(() => tokens.saveGrantedScopes(any()));
    });
  });

  group('featuresAwaitingGrant', () {
    final followOn = RuleConfig.defaults().copyWith(followArtistEnabled: true);

    test('names a switched-on feature the sign-in lacks the scope for',
        () async {
      granted = SpotifyFeature.parseScopes(likeScopes);

      expect(
        await repo.featuresAwaitingGrant(followOn),
        {SpotifyFeature.followArtist},
      );
    });

    test('is empty once the scope was granted', () async {
      granted = SpotifyFeature.parseScopes('$likeScopes user-follow-modify');

      expect(await repo.featuresAwaitingGrant(followOn), isEmpty);
    });

    test('a sign-in from before #322 waits for nothing: no forced re-login',
        () async {
      granted = null;

      expect(
        await repo.featuresAwaitingGrant(
          RuleConfig.legacyDefaults().copyWith(followArtistEnabled: true),
        ),
        isEmpty,
      );
    });

    test('nobody signed in waits for nothing: the sign-in will ask', () async {
      granted = SpotifyFeature.parseScopes(likeScopes);
      when(() => tokens.readRefreshToken()).thenAnswer((_) async => null);
      when(() => tokens.readSignInEnded()).thenAnswer((_) async => false);

      expect(await repo.featuresAwaitingGrant(followOn), isEmpty);
    });
  });

  test('requestGrant opens the consent page for what the rules switch on',
      () async {
    await repo.requestGrant(
      RuleConfig.defaults().copyWith(followArtistEnabled: true),
    );

    // Only what is on: the like scopes and the one follow-artist adds.
    expect(requestedScopes(), '$likeScopes user-follow-modify');
    verify(() => client.launchAuthPage(any())).called(1);
  });

  group('a refresh', () {
    setUp(() {
      when(() => tokens.readExpiryEpochSec()).thenAnswer((_) async => 0);
    });

    test('stores the scopes the refreshed token carries', () async {
      // How a sign-in from before #322 learns its scopes without a re-login.
      when(() => client.refreshToken(
            refreshToken: any(named: 'refreshToken'),
            clientId: any(named: 'clientId'),
          )).thenAnswer((_) async => const SpotifyTokenResponse(
            accessToken: 'a',
            refreshToken: 'r',
            expiresInSec: 3600,
            scope: 'user-library-read user-follow-modify',
          ));

      await repo.refreshIfNeeded();

      verify(() => tokens.saveGrantedScopes(
            'user-library-read user-follow-modify',
          )).called(1);
    });

    test('that does not say keeps what was stored', () async {
      when(() => client.refreshToken(
            refreshToken: any(named: 'refreshToken'),
            clientId: any(named: 'clientId'),
          )).thenAnswer((_) async => const SpotifyTokenResponse(
            accessToken: 'a',
            refreshToken: 'r',
            expiresInSec: 3600,
          ));

      await repo.refreshIfNeeded();

      verifyNever(() => tokens.saveGrantedScopes(any()));
    });
  });
}
