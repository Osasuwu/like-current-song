import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_disconnect_guard.dart';

/// Work running at a Spotify disconnect writes no Spotify data afterwards
/// (#340, Terms V.8): what every guarded store asks before it writes.
void main() {
  test('work that began before a disconnect may write until it, not after',
      () async {
    final answers = <bool>[];
    final gate = Completer<void>();

    final work = SpotifyDisconnectGuard.run(() async {
      answers.add(SpotifyDisconnectGuard.allowsWrites);
      await gate.future;
      answers.add(SpotifyDisconnectGuard.allowsWrites);
    });
    await pumpEventQueue();
    SpotifyDisconnectGuard.disconnected();
    gate.complete();
    await work;

    expect(answers, <bool>[true, false]);
  });

  test('work that began after the disconnect writes: it is a new session',
      () async {
    SpotifyDisconnectGuard.disconnected();

    final allowed =
        await SpotifyDisconnectGuard.run(() async => SpotifyDisconnectGuard.allowsWrites);

    expect(allowed, isTrue);
  });

  test('a step the old work reaches after the disconnect is still the old work',
      () async {
    final gate = Completer<void>();
    late bool nested;

    final work = SpotifyDisconnectGuard.run(() async {
      await gate.future;
      // A refresh, a count or a log line that the like calls on its way.
      nested = await SpotifyDisconnectGuard.run(
        () async => SpotifyDisconnectGuard.allowsWrites,
      );
    });
    await pumpEventQueue();
    SpotifyDisconnectGuard.disconnected();
    gate.complete();
    await work;

    expect(nested, isFalse);
  });

  test('the disconnect\'s own deletions write even from inside old work',
      () async {
    late bool exempt;

    await SpotifyDisconnectGuard.run(() async {
      SpotifyDisconnectGuard.disconnected();
      exempt = await SpotifyDisconnectGuard.exempt(
        () async => SpotifyDisconnectGuard.allowsWrites,
      );
    });

    expect(exempt, isTrue);
  });

  test('a write outside any Spotify work is not held back', () {
    SpotifyDisconnectGuard.disconnected();

    expect(SpotifyDisconnectGuard.allowsWrites, isTrue);
  });
}
