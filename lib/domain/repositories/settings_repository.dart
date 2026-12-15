import '../entities/app_log.dart';
import '../entities/music_provider.dart';
import '../entities/music_routing.dart';
import '../entities/pending_like.dart';
import '../entities/rule_config.dart';
import '../entities/trigger_config.dart';

abstract class SettingsRepository {
  Future<TriggerConfig> loadTriggerConfig();
  Future<void> saveTriggerConfig(TriggerConfig config);
  Future<RuleConfig> loadRuleConfig();
  Future<void> saveRuleConfig(RuleConfig config);
  /// The selected music service; [MusicProvider.defaultProvider] when unset.
  Future<MusicProvider> loadMusicProvider();
  Future<void> saveMusicProvider(MusicProvider provider);

  /// How likes are routed; [MusicRoutingMode.defaultMode] when unset, so an
  /// install upgraded from a build without automatic routing keeps using the
  /// service it had picked.
  Future<MusicRoutingMode> loadMusicRoutingMode();
  Future<void> saveMusicRoutingMode(MusicRoutingMode mode);
  Future<bool> loadServiceEnabled();
  Future<void> saveServiceEnabled(bool enabled);
  Future<List<AppLog>> loadLogs();
  Future<void> appendLog(AppLog log);
  Future<void> clearLogs();
  Future<List<PendingLike>> loadPendingLikes();
  Future<void> savePendingLikes(List<PendingLike> likes);
  Future<void> addPendingLike(PendingLike like);
  Future<void> removePendingLike(String trackId);

  /// Tracks the in-app like has put in the best playlist (or found there),
  /// so that rule fires once per track however far past the threshold its
  /// count goes (#253).
  Future<Set<String>> loadPromotedTracks();
  Future<void> markTrackPromoted(String trackId);

  /// Deletes what this store holds of Spotify (#323, Terms V.8): the queued
  /// Spotify likes, the promoted-track set, and the log, whose lines carry
  /// track ids and names. YouTube Music's queued likes stay.
  Future<void> forgetSpotifyData();

  /// The version of the end-user terms (`docs/terms.html`) the user accepted
  /// before signing in to Spotify, or null when none was (#324).
  Future<String?> loadAcceptedTermsVersion();

  /// Records that [version] of the terms was accepted, and when.
  Future<void> saveAcceptedTermsVersion(String version);
}
