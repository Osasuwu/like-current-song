import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/core/app_constants.dart';
import 'package:like_spotify_mobile_app/data/platform/android_platform_service_repository.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_disconnect_guard.dart';

/// A Spotify disconnect deletes the user's Spotify data on the native side
/// (#323): these tests stand in for that half of the channel. A call sent
/// under the wrong name, or without the user id, leaves the counter sheet's
/// rows behind.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel(AppConstants.serviceMethodChannel);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  late AndroidPlatformServiceRepository repository;
  late List<MethodCall> calls;

  void nativeAnswers(Object? Function(MethodCall call) answer) {
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return answer(call);
    });
  }

  setUp(() {
    calls = <MethodCall>[];
    repository = AndroidPlatformServiceRepository();
  });

  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  group('purgeSpotifyData', () {
    test('hands the user id over and answers whether the sheet is pending',
        () async {
      nativeAnswers((_) => true);

      final pending = await repository.purgeSpotifyData(userId: 'user-1');

      expect(calls.single.method, 'purgeSpotifyData');
      expect(calls.single.arguments, <String, dynamic>{'userId': 'user-1'});
      expect(pending, isTrue);
    });

    test('nothing pending comes back as false', () async {
      nativeAnswers((_) => false);

      expect(await repository.purgeSpotifyData(), isFalse);
      expect(calls.single.arguments, <String, dynamic>{'userId': null});
    });
  });

  group('spotifySheetPurgePending', () {
    test('reads the native answer', () async {
      nativeAnswers((_) => true);

      expect(await repository.spotifySheetPurgePending(), isTrue);
      expect(calls.single.method, 'isSpotifySheetPurgePending');
    });

    test('a native half without the method means nothing pending', () async {
      nativeAnswers((_) => throw PlatformException(code: 'notImplemented'));

      expect(await repository.spotifySheetPurgePending(), isFalse);
    });
  });

  test('work still running at a disconnect puts no tokens or follows back on '
      'the native side (#340)', () async {
    nativeAnswers((_) => null);

    await SpotifyDisconnectGuard.run(() async {
      SpotifyDisconnectGuard.disconnected();
      await repository.syncSpotifyTokens(
        accessToken: 'late-access',
        refreshToken: 'late-refresh',
        expiresAtEpochSec: 1700000000,
        clientId: 'client-1',
      );
      await repository.markArtistFollowed('artist-1');
    });

    expect(calls, isEmpty);
  });
}
