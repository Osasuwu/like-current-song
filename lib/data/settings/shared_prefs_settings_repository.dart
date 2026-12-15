import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import '../../core/app_constants.dart';
import '../../domain/entities/app_log.dart';
import '../../domain/entities/music_provider.dart';
import '../../domain/entities/music_routing.dart';
import '../../domain/entities/pending_like.dart';
import '../../domain/entities/rule_config.dart';
import '../../domain/entities/trigger_config.dart';
import '../../domain/repositories/settings_repository.dart';
import '../spotify/spotify_disconnect_guard.dart';

class SharedPrefsSettingsRepository implements SettingsRepository {
  static const _keyPattern = 'trigger_pattern';
  static const _keyWindow = 'trigger_window_ms';
  static const _keyDebounce = 'trigger_debounce_ms';
  static const _keyFeedbackVolume = 'trigger_feedback_volume';
  static const _keyTripleTapEnabled = 'trigger_triple_tap_enabled';
  // Legacy keys — read once for migration into _keyRuleConfig, never written again.
  static const _legacyKeyArchivePlaylistName = 'archive_playlist_name';
  static const _legacyKeyBestPlaylistName = 'best_of_playlist_name';
  static const _keyRuleConfig = 'rule_config';
  static const _keyServiceEnabled = 'service_enabled';
  static const _keyMusicProvider = 'music_provider';
  // Deliberately a separate key from _keyMusicProvider: automatic routing is
  // opt-in, so an install that never wrote this key keeps its picked service.
  static const _keyMusicRoutingMode = 'music_routing_mode';
  static const _keyLogs = 'logs';
  static const _keyPendingLikes = 'pending_likes';
  // Flutter's own store, so it never shares a file with the native
  // `promoted_tracks` the background path keeps; the playlist check before
  // each add is what keeps the two from adding a track twice (#253).
  static const _keyPromotedTracks = 'promoted_tracks';
  // End-user terms acceptance (#324). The time is kept only as a record of
  // when; the version alone decides whether the app asks again.
  static const _keyAcceptedTermsVersion = 'accepted_terms_version';
  static const _keyAcceptedTermsAt = 'accepted_terms_at';

  @override
  Future<TriggerConfig> loadTriggerConfig() async {
    final prefs = await SharedPreferences.getInstance();
    return TriggerConfig(
      pattern: prefs.getString(_keyPattern) ?? AppConstants.defaultPattern,
      windowMs: prefs.getInt(_keyWindow) ?? AppConstants.defaultWindowMs,
      debounceMs: prefs.getInt(_keyDebounce) ?? AppConstants.defaultDebounceMs,
      feedbackVolume:
          prefs.getInt(_keyFeedbackVolume) ?? AppConstants.defaultFeedbackVolume,
      tripleTapEnabled: prefs.getBool(_keyTripleTapEnabled) ?? false,
    );
  }

  @override
  Future<void> saveTriggerConfig(TriggerConfig config) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_keyPattern, config.pattern);
    await prefs.setInt(_keyWindow, config.windowMs);
    await prefs.setInt(_keyDebounce, config.debounceMs);
    await prefs.setInt(_keyFeedbackVolume, config.feedbackVolume);
    await prefs.setBool(_keyTripleTapEnabled, config.tripleTapEnabled);
  }

  @override
  Future<RuleConfig> loadRuleConfig() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_keyRuleConfig);
    if (raw != null && raw.isNotEmpty) {
      try {
        return RuleConfig.fromJson(jsonDecode(raw) as Map<String, dynamic>);
      } catch (_) {
        // fall through to legacy migration / defaults
      }
    }

    final legacyArchive = prefs.getString(_legacyKeyArchivePlaylistName);
    final legacyBest = prefs.getString(_legacyKeyBestPlaylistName);
    if (legacyArchive != null || legacyBest != null) {
      final migrated = RuleConfig.legacyDefaults().copyWith(
        archivePlaylistName: legacyArchive ?? AppConstants.legacyArchivePlaylistName,
        bestPlaylistName: legacyBest ?? AppConstants.legacyBestPlaylistName,
      );
      await saveRuleConfig(migrated);
      return migrated;
    }

    // No rules were ever saved. An install that has been used before ran with
    // the old all-on defaults, so pin those; only a genuinely fresh install
    // gets the opt-in defaults. Either way the choice is persisted, so it is
    // made exactly once and never flips on a later launch.
    final resolved = _hasPriorUsage(prefs)
        ? RuleConfig.legacyDefaults()
        : RuleConfig.defaults();
    await saveRuleConfig(resolved);
    return resolved;
  }

  /// Whether these prefs belong to an install that was used before extra
  /// actions became opt-in. Every real use of the app writes at least one of
  /// these keys (enabling the listener, any log line, a saved trigger, a
  /// queued like).
  bool _hasPriorUsage(SharedPreferences prefs) {
    return prefs.containsKey(_keyServiceEnabled) ||
        prefs.containsKey(_keyLogs) ||
        prefs.containsKey(_keyPattern) ||
        prefs.containsKey(_keyPendingLikes);
  }

  @override
  Future<void> saveRuleConfig(RuleConfig config) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_keyRuleConfig, jsonEncode(config.toJson()));
  }

  @override
  Future<MusicProvider> loadMusicProvider() async {
    final prefs = await SharedPreferences.getInstance();
    return MusicProvider.fromId(prefs.getString(_keyMusicProvider));
  }

  @override
  Future<void> saveMusicProvider(MusicProvider provider) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_keyMusicProvider, provider.id);
  }

  @override
  Future<MusicRoutingMode> loadMusicRoutingMode() async {
    final prefs = await SharedPreferences.getInstance();
    return MusicRoutingMode.fromId(prefs.getString(_keyMusicRoutingMode));
  }

  @override
  Future<void> saveMusicRoutingMode(MusicRoutingMode mode) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_keyMusicRoutingMode, mode.id);
  }

  @override
  Future<bool> loadServiceEnabled() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getBool(_keyServiceEnabled) ?? false;
  }

  @override
  Future<void> saveServiceEnabled(bool enabled) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool(_keyServiceEnabled, enabled);
  }

  @override
  Future<List<AppLog>> loadLogs() async {
    final prefs = await SharedPreferences.getInstance();
    final lines = await _loadRawLogLines(prefs);
    return lines.map(AppLog.fromLine).toList(growable: false);
  }

  Future<List<String>> _loadRawLogLines(SharedPreferences prefs) async {
    final raw = prefs.getStringList(_keyLogs);
    if (raw != null) {
      return raw;
    }
    final json = prefs.getString(_keyLogs);
    if (json == null || json.isEmpty) {
      return <String>[];
    }
    return List<String>.from(jsonDecode(json) as List<dynamic>);
  }

  @override
  Future<void> appendLog(AppLog log) async {
    final prefs = await SharedPreferences.getInstance();
    final lines = await _loadRawLogLines(prefs);
    lines.insert(0, log.toLine());
    final clipped = lines.take(300).toList(growable: false);
    // A line about work still running at a Spotify disconnect names its
    // tracks; the disconnect emptied the log (#340).
    if (!SpotifyDisconnectGuard.allowsWrites) return;
    await prefs.setStringList(_keyLogs, clipped);
  }

  @override
  Future<void> clearLogs() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setStringList(_keyLogs, <String>[]);
  }

  @override
  Future<List<PendingLike>> loadPendingLikes() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_keyPendingLikes);
    if (raw == null || raw.isEmpty) return <PendingLike>[];
    try {
      final list = jsonDecode(raw) as List<dynamic>;
      return list
          .map((e) => PendingLike.fromJson(e as Map<String, dynamic>))
          .toList(growable: false);
    } catch (_) {
      return <PendingLike>[];
    }
  }

  @override
  Future<void> savePendingLikes(List<PendingLike> likes) async {
    final prefs = await SharedPreferences.getInstance();
    // Work still running at a Spotify disconnect read the queue before it;
    // its Spotify entries stay deleted, the other services' are kept (#340).
    final kept = SpotifyDisconnectGuard.allowsWrites
        ? likes
        : likes.where((like) => like.providerId != PendingLike.spotifyProviderId);
    final json = jsonEncode(kept.map((e) => e.toJson()).toList());
    await prefs.setString(_keyPendingLikes, json);
  }

  @override
  Future<void> addPendingLike(PendingLike like) async {
    final likes = await loadPendingLikes();
    // Deduplicate by trackId
    final filtered = likes.where((l) => l.trackId != like.trackId).toList();
    filtered.add(like);
    // Cap at 50
    if (filtered.length > 50) {
      filtered.removeRange(0, filtered.length - 50);
    }
    await savePendingLikes(filtered);
  }

  @override
  Future<void> removePendingLike(String trackId) async {
    final likes = await loadPendingLikes();
    final filtered = likes.where((l) => l.trackId != trackId).toList();
    await savePendingLikes(filtered);
  }

  @override
  Future<Set<String>> loadPromotedTracks() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getStringList(_keyPromotedTracks)?.toSet() ?? <String>{};
  }

  @override
  Future<void> markTrackPromoted(String trackId) async {
    final promoted = await loadPromotedTracks();
    if (!promoted.add(trackId)) return;
    final prefs = await SharedPreferences.getInstance();
    if (!SpotifyDisconnectGuard.allowsWrites) return; // #340
    await prefs.setStringList(_keyPromotedTracks, promoted.toList());
  }

  @override
  Future<void> forgetSpotifyData() => SpotifyDisconnectGuard.exempt(_forgetSpotifyData);

  Future<void> _forgetSpotifyData() async {
    final kept = (await loadPendingLikes())
        .where((like) => like.providerId != PendingLike.spotifyProviderId)
        .toList(growable: false);
    await savePendingLikes(kept);
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_keyPromotedTracks);
    // Emptied rather than removed: an existing key is what tells
    // `_hasPriorUsage` this install was used before.
    await clearLogs();
  }

  @override
  Future<String?> loadAcceptedTermsVersion() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_keyAcceptedTermsVersion);
  }

  @override
  Future<void> saveAcceptedTermsVersion(String version) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_keyAcceptedTermsVersion, version);
    await prefs.setString(
      _keyAcceptedTermsAt,
      DateTime.now().toUtc().toIso8601String(),
    );
  }
}
