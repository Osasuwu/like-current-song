import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_disconnect_guard.dart';
import 'package:like_spotify_mobile_app/domain/entities/app_log.dart';
import 'package:like_spotify_mobile_app/domain/entities/like_result.dart';
import 'package:like_spotify_mobile_app/domain/entities/music_provider.dart';
import 'package:like_spotify_mobile_app/presentation/state/app_controller.dart';
import 'package:mocktail/mocktail.dart';

import '../../helpers/app_controller_harness.dart';

/// A like running in the app when the user disconnects Spotify writes no log
/// line naming its track afterwards (#340): the disconnect emptied the log,
/// and a line written after it would put a track back (Terms V.8).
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

  /// Whether each log line was allowed to be written when it was.
  List<bool> watchLogWrites() {
    final writable = <bool>[];
    when(() => harness.settings.appendLog(any())).thenAnswer(
      (_) async => writable.add(SpotifyDisconnectGuard.allowsWrites),
    );
    return writable;
  }

  test('a like that finishes after the disconnect logs nothing about it',
      () async {
    controller = harness.build();
    await pumpEventQueue();
    final liking = Completer<LikeResult>();
    when(() => harness.spotify.likeCurrentTrack())
        .thenAnswer((_) => liking.future);
    final writable = watchLogWrites();

    final running = controller.likeCurrentTrackNow();
    await pumpEventQueue();
    SpotifyDisconnectGuard.disconnected();
    liking.complete(const LikeResult(
      trackId: 'track-1',
      trackName: 'Song One',
      trackLiked: true,
      likedNatively: true,
    ));
    await running;

    expect(writable, <bool>[false]);
  });

  test('background lines handed over just before a disconnect are not '
      'written after it', () async {
    final handing = Completer<List<AppLog>>();
    when(() => harness.platform.drainBackgroundLogs())
        .thenAnswer((_) => handing.future);
    final writable = watchLogWrites();

    controller = harness.build();
    await pumpEventQueue();
    SpotifyDisconnectGuard.disconnected();
    handing.complete(<AppLog>[
      AppLog(at: DateTime.utc(2026, 12, 14), message: 'Liked: Song One'),
    ]);
    await pumpEventQueue();

    expect(writable, <bool>[false]);
  });
}
