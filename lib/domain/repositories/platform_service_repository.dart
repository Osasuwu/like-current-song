import '../entities/app_log.dart';
import '../entities/music_provider.dart';
import '../entities/music_routing.dart';
import '../entities/rule_config.dart';
import '../entities/trigger_config.dart';
import '../entities/triple_tap_status.dart';
import '../entities/undo_window.dart';

/// What `readSpotifyTokens` answers.
typedef NativeSpotifyTokens = ({
  String accessToken,
  String refreshToken,
  int expiresAtEpochSec,
});

abstract class PlatformServiceRepository {
  Future<void> startForegroundListener();
  Future<void> stopForegroundListener();
  Future<bool> isServiceEnabled();
  Future<void> updateTriggerConfig(TriggerConfig config);
  Future<bool> isIgnoringBatteryOptimizations();
  Future<void> openIgnoreBatteryOptimizationSettings();
  Future<void> openBatteryOptimizationSettings();
  Future<void> openNotificationSettings();
  Future<bool> isNotificationListenerEnabled();
  Future<void> openNotificationListenerSettings();
  Future<bool> isMiuiDevice();
  Future<void> openMiuiAutostartSettings();
  /// Whether [provider]'s Android app is installed.
  Future<bool> isMusicAppInstalled(MusicProvider provider);

  /// Launches [provider]'s Android app; false when it is not installed.
  Future<bool> openMusicApp(MusicProvider provider);

  /// Tells the native listener which service a pause-play should like on.
  Future<void> updateMusicProvider(MusicProvider provider);

  /// Tells the native listener whether to route a like to the picked service
  /// or to whichever connected service is playing.
  Future<void> updateMusicRoutingMode(MusicRoutingMode mode);

  /// What the native side sees on the device's media sessions right now:
  /// which providers own a playing session, and which one played last.
  ///
  /// Reading sessions needs notification access; without it the snapshot is
  /// empty rather than an error, because that is a legitimate state — Spotify
  /// likes work without it.
  Future<MusicSessionSnapshot> readMusicSessions();
  Future<void> updateRuleConfig(RuleConfig config);

  /// Takes the log events the native side recorded while no Flutter UI was
  /// attached, oldest first, and empties the native buffer in the same call.
  ///
  /// It drains rather than reads because the buffer is bounded and has no
  /// cursor: the native side cannot know which entries have already been
  /// persisted, so handing them over and forgetting them is the only way not
  /// to duplicate them. The flip side is that the caller owns them from that
  /// moment — call it exactly once per app start and persist every entry, or
  /// those background likes are gone for good.
  Future<List<AppLog>> drainBackgroundLogs();

  /// The last like's undo window as the native journal sees it now, null
  /// when nothing can be undone (#268). Later changes arrive as
  /// `undo_window` events on [events].
  Future<UndoWindow?> undoWindow();

  /// What stands in the way of the triple-tap like (#158), as the native
  /// service sees it now; [TripleTapStatus.active] when nothing does. A
  /// native half that cannot answer reads as [TripleTapStatus.unavailable].
  Future<TripleTapStatus> tripleTapStatus();

  /// Undoes the like [pressId] names, exactly as the trigger gesture would:
  /// the native side reverts it and plays the undo tone, or the error tone
  /// when it is too late.
  Future<UndoTapResult> undoLike(String pressId);

  /// The artists this device has already auto-followed, by id.
  ///
  /// The follow rule fires once a count reaches its threshold and the count
  /// only ever goes up, so without a record of who has been followed the rule
  /// would fire again on every later like. It lives on the native side next
  /// to the counters, for the same reason they do: both halves of the app
  /// must agree on it.
  Future<Set<String>> loadFollowedArtists();

  /// Adds [artistId] to that set, after the follow actually went through.
  Future<void> markArtistFollowed(String artistId);

  Stream<Map<String, dynamic>> events();
  Future<void> syncSpotifyTokens({
    required String accessToken,
    required String refreshToken,
    required int expiresAtEpochSec,
    required String clientId,
  });

  /// The Spotify tokens the native side holds, or null when it has none (or
  /// cannot say). It refreshes them in the background, and Spotify may hand
  /// out a new refresh token each time, so they can be newer than Dart's.
  Future<NativeSpotifyTokens?> readSpotifyTokens();

  /// Tells the native side that Spotify ended the sign-in (#344): its tokens
  /// go and its notification asks to sign in again. Nothing else is deleted;
  /// that is [purgeSpotifyData], for a disconnect the user asked for.
  Future<void> endSpotifySignIn();

  /// Drops the Spotify user id the native side remembers.
  ///
  /// That id keys the shared like counter's rows and is cached indefinitely,
  /// so it has to be dropped whenever the account can have changed — otherwise
  /// a second account's likes are filed under the first account's name.
  Future<void> clearSpotifyUserId();

  /// Deletes every record the native side keeps that holds a Spotify id, and
  /// queues the deletion of the user's rows on the counter sheet (#323,
  /// Terms V.8). [userId] is the signed-in account when Dart knows it; the
  /// native side falls back on the id it cached. Answers whether that sheet
  /// deletion is pending: it runs once the sheet answers, and is retried
  /// until it does.
  Future<bool> purgeSpotifyData({String? userId});

  /// Whether a Spotify disconnect's counter-sheet deletion is still waiting
  /// for the sheet to answer (#323). A native half that cannot say answers
  /// false.
  Future<bool> spotifySheetPurgePending();

  /// Hands YouTube Music's Google tokens to the native side, which uses and
  /// refreshes them in the background (writing refreshed tokens back itself).
  Future<void> syncYouTubeMusicTokens({
    required String accessToken,
    required String refreshToken,
    required int expiresAtEpochMs,
    required String clientId,
    required String clientSecret,
    String? userSub,
  });

  /// Removes YouTube Music's tokens from the native side (sign-out).
  Future<void> clearYouTubeMusicTokens();

  /// Hands the shared like counter's spreadsheet and Google sign-in to the
  /// native side, which counts the likes that happen with no Flutter UI
  /// running and refreshes the access token itself.
  ///
  /// An empty spreadsheet id or an empty refresh token turns the shared
  /// counter off: likes are then counted on this device only.
  Future<void> syncLikeCounterConfig({
    required String spreadsheetId,
    required String clientId,
    required String clientSecret,
    required String accessToken,
    required String refreshToken,
    required int expiresAtEpochMs,
  });
  Future<void> playFeedbackTone({required bool success});

  /// Likes the song playing in the YouTube Music app, natively: the media
  /// session's thumbs-up first, the YouTube Data API as fallback.
  ///
  /// Returns `outcome` (`liked` | `already_liked` | `cooldown` | `failed`),
  /// `trackName`, and on failure `message` and optionally `httpCode`.
  Future<Map<String, dynamic>> likeYouTubeMusicCurrentTrack();
}
