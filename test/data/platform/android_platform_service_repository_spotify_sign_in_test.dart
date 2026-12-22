import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/core/app_constants.dart';
import 'package:like_spotify_mobile_app/data/platform/android_platform_service_repository.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_disconnect_guard.dart';

/// The channel calls an ended Spotify sign-in uses (#344).
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel(AppConstants.serviceMethodChannel);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  late List<String> calls;

  void nativeAnswers(Object? answer) {
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call.method);
      return answer;
    });
  }

  setUp(() => calls = <String>[]);
  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  test('readSpotifyTokens reads what the native side holds, or nothing',
      () async {
    final repository = AndroidPlatformServiceRepository();
    nativeAnswers(<String, Object>{
      'accessToken': 'a',
      'refreshToken': 'r',
      'expiresAtEpochSec': 17,
    });
    expect(
      await repository.readSpotifyTokens(),
      (accessToken: 'a', refreshToken: 'r', expiresAtEpochSec: 17),
    );

    nativeAnswers(null);
    expect(await repository.readSpotifyTokens(), isNull);
    expect(calls, ['readSpotifyTokens', 'readSpotifyTokens']);
  });

  test('endSpotifySignIn is not sent once Spotify was disconnected', () async {
    final repository = AndroidPlatformServiceRepository();
    nativeAnswers(true);

    await repository.endSpotifySignIn();
    expect(calls, ['endSpotifySignIn']);

    await SpotifyDisconnectGuard.run(() async {
      SpotifyDisconnectGuard.disconnected();
      await repository.endSpotifySignIn();
    });
    expect(calls, ['endSpotifySignIn']);
  });
}
