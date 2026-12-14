import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/domain/entities/music_provider.dart';
import 'package:like_spotify_mobile_app/presentation/state/app_controller.dart';
import 'package:mocktail/mocktail.dart';

import '../../helpers/app_controller_harness.dart';

/// A Spotify disconnect leaves the counter sheet's rows pending until the
/// sheet answers (#323), and the UI has to say so: these tests hold the
/// controller to reading that state at the moments it can change.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late AppControllerHarness harness;
  late AppController controller;

  setUpAll(registerAppControllerFallbacks);

  setUp(() {
    silenceConnectivityChannel();
    harness = AppControllerHarness(selected: MusicProvider.spotify);
  });

  tearDown(() => controller.dispose());

  test('a deletion still pending at start-up is shown', () async {
    harness.spotifySheetPurgePending = true;

    controller = harness.build();
    await pumpEventQueue();

    expect(controller.state.spotifySheetDeletionPending, isTrue);
  });

  test('a disconnect that leaves the sheet pending shows it', () async {
    controller = harness.build();
    await pumpEventQueue();
    expect(controller.state.spotifySheetDeletionPending, isFalse);
    when(() => harness.spotify.disconnect()).thenAnswer((_) async {
      harness.spotifySheetPurgePending = true;
    });

    await controller.disconnectMusicService();

    expect(controller.state.spotifySheetDeletionPending, isTrue);
  });

  test('a refresh after the sheet answered clears it', () async {
    harness.spotifySheetPurgePending = true;
    controller = harness.build();
    await pumpEventQueue();
    harness.spotifySheetPurgePending = false;

    await controller.refreshSpotifyDataDeletion();

    expect(controller.state.spotifySheetDeletionPending, isFalse);
  });
}
