import 'dart:async';

import 'package:flutter/services.dart';

import '../../core/app_constants.dart';
import '../../domain/entities/app_log.dart';
import '../../domain/entities/music_provider.dart';
import '../../domain/entities/music_routing.dart';
import '../../domain/entities/rule_config.dart';
import '../../domain/entities/trigger_config.dart';
import '../../domain/entities/triple_tap_status.dart';
import '../../domain/entities/undo_window.dart';
import '../../domain/repositories/platform_service_repository.dart';
import '../spotify/spotify_disconnect_guard.dart';

class AndroidPlatformServiceRepository implements PlatformServiceRepository {
  final MethodChannel _methodChannel =
      const MethodChannel(AppConstants.serviceMethodChannel);
  final EventChannel _eventChannel =
      const EventChannel(AppConstants.serviceEventChannel);

  @override
  Future<void> startForegroundListener() async {
    await _methodChannel.invokeMethod<void>('startService');
  }

  @override
  Future<void> stopForegroundListener() async {
    await _methodChannel.invokeMethod<void>('stopService');
  }

  @override
  Future<bool> isServiceEnabled() async {
    final enabled = await _methodChannel.invokeMethod<bool>('isServiceEnabled');
    return enabled ?? false;
  }

  @override
  Future<void> updateTriggerConfig(TriggerConfig config) async {
    await _methodChannel.invokeMethod<void>('setTriggerConfig', <String, dynamic>{
      'pattern': config.pattern,
      'windowMs': config.windowMs,
      'debounceMs': config.debounceMs,
      'feedbackVolume': config.feedbackVolume,
      'tripleTapEnabled': config.tripleTapEnabled,
    });
  }

  @override
  Future<bool> isIgnoringBatteryOptimizations() async {
    final result = await _methodChannel
        .invokeMethod<bool>('isIgnoringBatteryOptimizations');
    return result ?? false;
  }

  @override
  Future<void> openIgnoreBatteryOptimizationSettings() async {
    await _methodChannel
        .invokeMethod<void>('openIgnoreBatteryOptimizationsSettings');
  }

  @override
  Future<void> openBatteryOptimizationSettings() async {
    await _methodChannel.invokeMethod<void>('openBatteryOptimizationSettings');
  }

  @override
  Future<void> openNotificationSettings() async {
    await _methodChannel.invokeMethod<void>('openNotificationSettings');
  }

  @override
  Future<bool> isNotificationListenerEnabled() async {
    final result =
        await _methodChannel.invokeMethod<bool>('isNotificationListenerEnabled');
    return result ?? false;
  }

  @override
  Future<void> openNotificationListenerSettings() async {
    await _methodChannel.invokeMethod<void>('openNotificationListenerSettings');
  }

  @override
  Future<bool> isMiuiDevice() async {
    final result = await _methodChannel.invokeMethod<bool>('isMiuiDevice');
    return result ?? false;
  }

  @override
  Future<void> openMiuiAutostartSettings() async {
    await _methodChannel.invokeMethod<void>('openMiuiAutostartSettings');
  }

  @override
  Future<bool> isMusicAppInstalled(MusicProvider provider) async {
    final result = await _methodChannel.invokeMethod<bool>(
      'isMusicAppInstalled',
      <String, dynamic>{'provider': provider.id},
    );
    return result ?? false;
  }

  @override
  Future<bool> openMusicApp(MusicProvider provider) async {
    final result = await _methodChannel.invokeMethod<bool>(
      'openMusicApp',
      <String, dynamic>{'provider': provider.id},
    );
    return result ?? false;
  }

  @override
  Future<void> updateMusicProvider(MusicProvider provider) async {
    await _methodChannel.invokeMethod<void>(
      'setMusicProvider',
      <String, dynamic>{'provider': provider.id},
    );
  }

  @override
  Future<void> updateMusicRoutingMode(MusicRoutingMode mode) async {
    await _methodChannel.invokeMethod<void>(
      'setMusicRoutingMode',
      <String, dynamic>{'mode': mode.id},
    );
  }

  @override
  Future<MusicSessionSnapshot> readMusicSessions() async {
    final result =
        await _methodChannel.invokeMapMethod<String, dynamic>('getMusicSessions');
    if (result == null) return const MusicSessionSnapshot();
    return MusicSessionSnapshot.fromChannel(result);
  }

  @override
  Future<void> updateRuleConfig(RuleConfig config) async {
    await _methodChannel.invokeMethod<void>('setRuleConfig', config.toJson());
  }

  @override
  Future<List<AppLog>> drainBackgroundLogs() async {
    final List<dynamic>? entries;
    try {
      entries = await _methodChannel.invokeMethod<List<dynamic>>(
        'drainBackgroundLogs',
      );
    } on PlatformException {
      // A device running an older native half has no such method, and a
      // channel failure here is not worth breaking start-up over: the Logs
      // screen simply misses the background stretch, as it did before.
      return const <AppLog>[];
    } on MissingPluginException {
      return const <AppLog>[];
    }
    if (entries == null) return const <AppLog>[];

    final logs = <AppLog>[];
    for (final entry in entries) {
      if (entry is! Map) continue;
      final atMs = entry['atMs'];
      final message = entry['message'];
      // Without a timestamp the line cannot be placed on the Logs screen, so
      // one bad entry is dropped rather than taking the whole batch with it.
      if (atMs is! int || message is! String) continue;
      final actionType = entry['actionType'];
      final targetId = entry['targetId'];
      final result = entry['result'];
      final httpCode = entry['httpCode'];
      logs.add(AppLog(
        at: DateTime.fromMillisecondsSinceEpoch(atMs, isUtc: true),
        actionType: actionType is String ? actionType : 'legacy',
        targetId: targetId is String ? targetId : null,
        result: LogResult.fromName(result is String ? result : null),
        httpCode: httpCode is int ? httpCode : null,
        message: message,
      ));
    }
    return logs;
  }

  @override
  Future<UndoWindow?> undoWindow() async {
    try {
      return UndoWindow.fromChannel(
        await _methodChannel.invokeMethod<Object?>('getUndoWindow'),
      );
    } on PlatformException {
      // No window is the safe reading: the button stays hidden, and the
      // gesture and the notification action still undo.
      return null;
    } on MissingPluginException {
      return null;
    }
  }

  @override
  Future<TripleTapStatus> tripleTapStatus() async {
    try {
      return TripleTapStatus.fromWire(
        await _methodChannel.invokeMethod<Object?>('getTripleTapStatus'),
      );
    } on PlatformException {
      return TripleTapStatus.unavailable;
    } on MissingPluginException {
      return TripleTapStatus.unavailable;
    }
  }

  @override
  Future<UndoTapResult> undoLike(String pressId) async {
    final result = await _methodChannel.invokeMethod<String>(
      'undoLike',
      <String, dynamic>{'pressId': pressId},
    );
    return switch (result) {
      'UNDO' => UndoTapResult.undo,
      'ALREADY_UNDOING' => UndoTapResult.alreadyUndoing,
      _ => UndoTapResult.tooLate,
    };
  }

  @override
  Future<Set<String>> loadFollowedArtists() async {
    final ids = await _methodChannel.invokeMethod<List<dynamic>>(
      'loadFollowedArtists',
    );
    if (ids == null) return const <String>{};
    return ids.whereType<String>().toSet();
  }

  @override
  Future<void> markArtistFollowed(String artistId) async {
    // A follow still running at a Spotify disconnect records nothing (#340).
    if (!SpotifyDisconnectGuard.allowsWrites) return;
    await _methodChannel.invokeMethod<void>(
      'markArtistFollowed',
      <String, dynamic>{'id': artistId},
    );
  }

  @override
  Stream<Map<String, dynamic>> events() {
    return _eventChannel
        .receiveBroadcastStream()
        .where((event) => event is Map)
        .map((event) => Map<String, dynamic>.from(event as Map));
  }

  @override
  Future<void> syncSpotifyTokens({
    required String accessToken,
    required String refreshToken,
    required int expiresAtEpochSec,
    required String clientId,
  }) async {
    // A refresh still running at a disconnect puts no tokens back (#340).
    if (!SpotifyDisconnectGuard.allowsWrites) return;
    await _methodChannel.invokeMethod<void>('syncSpotifyTokens', <String, dynamic>{
      'accessToken': accessToken,
      'refreshToken': refreshToken,
      'expiresAtEpochSec': expiresAtEpochSec,
      'clientId': clientId,
    });
  }

  @override
  Future<NativeSpotifyTokens?> readSpotifyTokens() async {
    try {
      final tokens = await _methodChannel
          .invokeMapMethod<String, dynamic>('readSpotifyTokens');
      if (tokens == null) return null;
      return (
        accessToken: tokens['accessToken'] as String,
        refreshToken: tokens['refreshToken'] as String,
        expiresAtEpochSec: tokens['expiresAtEpochSec'] as int,
      );
    } on PlatformException {
      return null;
    } on MissingPluginException {
      return null;
    }
  }

  @override
  Future<void> endSpotifySignIn() async {
    // The disconnect that came meanwhile has already dropped the tokens (#340).
    if (!SpotifyDisconnectGuard.allowsWrites) return;
    await _methodChannel.invokeMethod<void>('endSpotifySignIn');
  }

  @override
  Future<void> clearSpotifyUserId() async {
    await _methodChannel.invokeMethod<void>('clearSpotifyUserId');
  }

  @override
  Future<bool> purgeSpotifyData({String? userId}) async {
    final pending = await _methodChannel.invokeMethod<bool>(
      'purgeSpotifyData',
      <String, dynamic>{'userId': userId},
    );
    return pending ?? false;
  }

  @override
  Future<bool> spotifySheetPurgePending() async {
    try {
      return await _methodChannel
              .invokeMethod<bool>('isSpotifySheetPurgePending') ??
          false;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  @override
  Future<void> syncYouTubeMusicTokens({
    required String accessToken,
    required String refreshToken,
    required int expiresAtEpochMs,
    required String clientId,
    required String clientSecret,
    String? userSub,
  }) async {
    await _methodChannel
        .invokeMethod<void>('syncYouTubeMusicTokens', <String, dynamic>{
      'accessToken': accessToken,
      'refreshToken': refreshToken,
      'expiresAtEpochMs': expiresAtEpochMs,
      'clientId': clientId,
      'clientSecret': clientSecret,
      'userSub': userSub,
    });
  }

  @override
  Future<void> clearYouTubeMusicTokens() async {
    await _methodChannel.invokeMethod<void>('clearYouTubeMusicTokens');
  }

  @override
  Future<void> syncLikeCounterConfig({
    required String spreadsheetId,
    required String clientId,
    required String clientSecret,
    required String accessToken,
    required String refreshToken,
    required int expiresAtEpochMs,
  }) async {
    await _methodChannel
        .invokeMethod<void>('setLikeCounterConfig', <String, dynamic>{
      'spreadsheetId': spreadsheetId,
      'clientId': clientId,
      'clientSecret': clientSecret,
      'accessToken': accessToken,
      'refreshToken': refreshToken,
      'expiresAtEpochMs': expiresAtEpochMs,
    });
  }

  @override
  Future<void> playFeedbackTone({required bool success}) async {
    await _methodChannel.invokeMethod<void>('playFeedbackTone', <String, dynamic>{
      'success': success,
    });
  }

  @override
  Future<Map<String, dynamic>> likeYouTubeMusicCurrentTrack() async {
    final result =
        await _methodChannel.invokeMapMethod<String, dynamic>('likeYouTubeMusic');
    return result ?? const <String, dynamic>{'outcome': 'failed'};
  }
}
