import 'dart:async';

/// Keeps Spotify work that was already running at a disconnect from writing
/// Spotify data back afterwards (#340, Terms V.8).
///
/// A disconnect deletes the user's Spotify data (#323), but a like, an undo
/// or a token refresh running in the app at that moment has its own copies
/// in hand: a refreshed token, a track id, a count. Each piece of such work
/// runs in [run], which notes how many disconnects this process had seen
/// when it began; [allowsWrites] answers false inside it once another one
/// has happened. Every store that persists Spotify data checks
/// [allowsWrites] right before its write and drops the write when it is
/// false, so nothing the old session still does lands after the deletion.
///
/// Dart runs one isolate, so the check and the write it guards cannot be
/// split by the disconnect: [disconnected] runs before any of the
/// disconnect's deletions are sent, and a write sent before it is sent, and
/// so applied, before them. Work started after the disconnect sees the new
/// count and writes as usual: a reconnected session is new data.
///
/// Writes made outside any [run] are not checked: a sign-in that completes,
/// a setting saved. The disconnect's own deletions run in [exempt].
class SpotifyDisconnectGuard {
  SpotifyDisconnectGuard._();

  static int _disconnects = 0;

  static final Object _seenKey = Object();
  static final Object _exemptMark = Object();

  /// Runs [work] as one piece of Spotify work. Inside work already running,
  /// [work] belongs to it and keeps the count it began with, so a step
  /// reached after the disconnect is still the old session's.
  static Future<T> run<T>(Future<T> Function() work) {
    if (Zone.current[_seenKey] != null) return work();
    return runZoned(work, zoneValues: <Object?, Object?>{_seenKey: _disconnects});
  }

  /// Runs [work], which writes whatever it needs: the disconnect's own steps.
  static Future<T> exempt<T>(Future<T> Function() work) =>
      runZoned(work, zoneValues: <Object?, Object?>{_seenKey: _exemptMark});

  /// Spotify was disconnected: work already running writes nothing more.
  static void disconnected() => _disconnects++;

  /// Whether the code running now may persist Spotify data.
  static bool get allowsWrites {
    final seen = Zone.current[_seenKey];
    return seen == null || identical(seen, _exemptMark) || seen == _disconnects;
  }
}
