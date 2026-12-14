import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/core/app_constants.dart';
import 'package:like_spotify_mobile_app/domain/entities/app_log.dart';
import 'package:like_spotify_mobile_app/domain/entities/music_provider.dart';
import 'package:like_spotify_mobile_app/domain/entities/spotify_auth_state.dart';
import 'package:like_spotify_mobile_app/presentation/state/app_controller.dart';
import 'package:mocktail/mocktail.dart';

import '../../helpers/app_controller_harness.dart';
import '../../helpers/mocks.dart';

/// The end-user terms gate in front of the Spotify sign-in (#324, Spotify
/// Developer Terms V.11): no sign-in starts before the current version of
/// `docs/terms.html` is accepted, and a version change asks again.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late AppControllerHarness harness;
  late AppController controller;

  setUpAll(registerAppControllerFallbacks);

  setUp(silenceConnectivityChannel);

  tearDown(() => controller.dispose());

  /// Builds the controller on [selected] with [accepted] as the stored terms
  /// version (null: never accepted), and lets its start-up finish.
  Future<void> start({
    required String? accepted,
    MusicProvider selected = MusicProvider.spotify,
  }) async {
    harness = AppControllerHarness(selected: selected)
      ..acceptedTermsVersion = accepted;
    for (final repository in <MockMusicServiceRepository>[
      harness.spotify,
      harness.ytmusic,
    ]) {
      when(() => repository.connect())
          .thenAnswer((_) async => const SpotifyAuthState.disconnected());
    }
    controller = harness.build();
    await pumpEventQueue();
  }

  test('a fresh install has not accepted the terms', () async {
    await start(accepted: null);

    expect(controller.state.termsAccepted, isFalse);
  });

  test('Spotify sign-in does not start before the terms are accepted',
      () async {
    await start(accepted: null);

    await controller.connectMusicService();

    verifyNever(() => harness.spotify.connect());
    final logged = verify(() => harness.settings.appendLog(captureAny()))
        .captured
        .cast<AppLog>();
    expect(
      logged.where(
        (log) =>
            log.actionType == 'service_connect' &&
            log.result == LogResult.failure,
      ),
      hasLength(1),
      reason: 'the user has to see why nothing happened',
    );
  });

  test('accepting stores the current version and lets sign-in start',
      () async {
    await start(accepted: null);

    await controller.acceptTerms();

    verify(
      () => harness.settings.saveAcceptedTermsVersion(AppConstants.termsVersion),
    ).called(1);
    expect(controller.state.termsAccepted, isTrue);

    await controller.connectMusicService();

    verify(() => harness.spotify.connect()).called(1);
  });

  test('a version accepted before the terms changed asks again', () async {
    await start(accepted: '2020-01-01');

    expect(controller.state.termsAccepted, isFalse);
    await controller.connectMusicService();

    verifyNever(() => harness.spotify.connect());
  });

  test('the current version, once accepted, is not asked for again',
      () async {
    await start(accepted: AppConstants.termsVersion);

    expect(controller.state.termsAccepted, isTrue);
    await controller.connectMusicService();

    verify(() => harness.spotify.connect()).called(1);
    verifyNever(() => harness.settings.saveAcceptedTermsVersion(any()));
  });

  test('YouTube Music sign-in is not held by the Spotify terms', () async {
    await start(accepted: null, selected: MusicProvider.ytmusic);

    await controller.connectMusicService();

    verify(() => harness.ytmusic.connect()).called(1);
    verifyNever(() => harness.spotify.connect());
  });
}
