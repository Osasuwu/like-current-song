import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/core/app_constants.dart';
import 'package:like_spotify_mobile_app/domain/entities/music_provider.dart';
import 'package:like_spotify_mobile_app/domain/entities/music_routing.dart';
import 'package:like_spotify_mobile_app/domain/entities/music_service_exceptions.dart';
import 'package:like_spotify_mobile_app/domain/entities/spotify_auth_state.dart';
import 'package:like_spotify_mobile_app/presentation/state/app_controller.dart';
import 'package:mocktail/mocktail.dart';

import '../../helpers/app_controller_harness.dart';

/// Spotify can end a sign-in while the app is open (#344); the state the
/// screens read has to follow.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late AppControllerHarness harness;
  late AppController controller;

  const signedIn = SpotifyAuthState(
    accessToken: 'a',
    refreshToken: 'r',
    expiresAt: null,
    connected: true,
  );

  void spotifySignIn(SpotifyAuthState state) =>
      when(() => harness.spotify.getAuthState()).thenAnswer((_) async => state);

  setUpAll(registerAppControllerFallbacks);

  setUp(() async {
    silenceConnectivityChannel();
    harness = AppControllerHarness(selected: MusicProvider.spotify);
    spotifySignIn(signedIn);
    controller = harness.build();
    await pumpEventQueue();
    expect(controller.state.authState.connected, isTrue);
  });

  tearDown(() => controller.dispose());

  test('a like that finds it ended shows the prompt, not an error', () async {
    when(() => harness.spotify.likeCurrentTrack()).thenAnswer((_) async {
      spotifySignIn(const SpotifyAuthState.ended());
      throw const MusicServiceSignInEndedException(MusicProvider.spotify);
    });

    await controller.likeCurrentTrackNow();

    expect(controller.state.authState.signInEnded, isTrue);
    expect(controller.state.lastError, isNull);
    expect(controller.state.liking, isFalse);
  });

  test('a background like that finds it ended shows it too', () async {
    spotifySignIn(const SpotifyAuthState.ended());

    harness.nativeEvents.add(<String, dynamic>{
      'type': 'log',
      'value': 'Spotify has ended your sign-in',
      'actionType': AppConstants.spotifySignInEndedAction,
      'result': 'failure',
    });
    await pumpEventQueue();

    expect(controller.state.authState.signInEnded, isTrue);
  });

  test('it leaves the stored Automatic choice alone', () async {
    await harness.settings.saveMusicRoutingMode(MusicRoutingMode.automatic);
    spotifySignIn(const SpotifyAuthState.ended());

    await controller.refreshSignInState();

    expect(harness.routingMode, MusicRoutingMode.automatic);
  });
}
