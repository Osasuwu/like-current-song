import 'dart:async';
import 'dart:convert';

import 'package:app_links/app_links.dart';
import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:device_info_plus/device_info_plus.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:share_plus/share_plus.dart';

import '../../core/app_constants.dart';
import '../../data/spotify/spotify_disconnect_guard.dart';
import '../../domain/entities/app_log.dart';
import '../../domain/entities/like_result.dart';
import '../../domain/entities/music_provider.dart';
import '../../domain/entities/music_routing.dart';
import '../../domain/entities/music_service_exceptions.dart';
import '../../domain/entities/pending_like.dart';
import '../../domain/entities/rule_config.dart';
import '../../domain/entities/spotify_auth_state.dart';
import '../../domain/entities/spotify_feature.dart';
import '../../domain/entities/like_counter_config.dart';
import '../../domain/entities/track_info.dart';
import '../../domain/entities/trigger_config.dart';
import '../../domain/entities/triple_tap_status.dart';
import '../../domain/entities/undo_window.dart';
import '../../domain/repositories/music_routing_repository.dart';
import '../../domain/repositories/music_service_repository.dart';
import '../../domain/repositories/platform_service_repository.dart';
import '../../domain/repositories/settings_repository.dart';
import 'app_state.dart';

class AppController extends StateNotifier<AppState> {
  AppController({
    required SettingsRepository settingsRepository,
    required PlatformServiceRepository platformServiceRepository,
    required MusicServiceRepository musicServiceRepository,
    required MusicRoutingRepository musicRoutingRepository,
    required AppLinks appLinks,
    required Future<LikeCounterConfig> Function() readLikeCounterConfig,
  })  : _settingsRepository = settingsRepository,
        _platformServiceRepository = platformServiceRepository,
        _musicServiceRepository = musicServiceRepository,
        _musicRoutingRepository = musicRoutingRepository,
        _appLinks = appLinks,
        _readLikeCounterConfig = readLikeCounterConfig,
        super(
          AppState.initial(
            const TriggerConfig(
              pattern: AppConstants.defaultPattern,
              windowMs: AppConstants.defaultWindowMs,
              debounceMs: AppConstants.defaultDebounceMs,
              feedbackVolume: AppConstants.defaultFeedbackVolume,
            ),
          ),
        ) {
    // Logged as the like is routed, so the Logs screen shows the service the
    // like actually went to rather than a second, later guess.
    _musicRoutingRepository.onAutomaticRouting = _onAutomaticRouting;
    _initialize();
  }

  final SettingsRepository _settingsRepository;
  final PlatformServiceRepository _platformServiceRepository;
  final MusicServiceRepository _musicServiceRepository;
  final MusicRoutingRepository _musicRoutingRepository;
  final AppLinks _appLinks;

  /// The shared counter's spreadsheet and sign-in, read at startup rather
  /// than held: they are set up in *Connected services*, so there is nothing
  /// to pass in.
  final Future<LikeCounterConfig> Function() _readLikeCounterConfig;

  StreamSubscription<Map<String, dynamic>>? _nativeEventsSub;
  StreamSubscription<Uri>? _linkSub;
  StreamSubscription<List<ConnectivityResult>>? _connectivitySub;

  /// Hides the Undo button once its window closes; see [_showUndoWindow].
  Timer? _undoWindowTimer;

  /// The rules a Spotify re-authorization is out for (#322), saved once
  /// Spotify grants what they need. Until then they are saved with the
  /// features that wait switched off.
  RuleConfig? _rulesAwaitingGrant;

  /// The features [_rulesAwaitingGrant] switches on that wait for Spotify.
  Set<SpotifyFeature> _grantWaitsFor = const <SpotifyFeature>{};

  Future<void> _initialize() async {
    state = state.copyWith(loading: true, clearError: true);
    try {
      final config = await _settingsRepository.loadTriggerConfig();
      final musicProvider = await _settingsRepository.loadMusicProvider();
      final routingMode = await _settingsRepository.loadMusicRoutingMode();
      final serviceEnabled = await _platformServiceRepository.isServiceEnabled();
      final auth = await _musicServiceRepository.getAuthState();
      final ruleConfig = await _settingsRepository.loadRuleConfig();
      final batteryIgnored =
          await _platformServiceRepository.isIgnoringBatteryOptimizations();
        final notificationListenerEnabled =
          await _platformServiceRepository.isNotificationListenerEnabled();
      final isMiui = await _platformServiceRepository.isMiuiDevice();
      final musicAppInstalled =
          await _platformServiceRepository.isMusicAppInstalled(musicProvider);
      final acceptedTermsVersion =
          await _settingsRepository.loadAcceptedTermsVersion();
      // Before `loadLogs`, so the background stretch is already on the Logs
      // screen at start-up rather than after a manual refresh.
      await _persistBackgroundLogs();
      final logLines = await _settingsRepository.loadLogs();
      final connected = await _musicRoutingRepository.connectedProviders();

      await _platformServiceRepository.updateMusicProvider(musicProvider);
      await _platformServiceRepository.updateMusicRoutingMode(routingMode);
      await _platformServiceRepository.updateTriggerConfig(config);
      await _platformServiceRepository.updateRuleConfig(ruleConfig);
      final counter = await _readLikeCounterConfig();
      await _platformServiceRepository.syncLikeCounterConfig(
        spreadsheetId: counter.spreadsheetId,
        clientId: counter.clientId,
        clientSecret: counter.clientSecret,
        accessToken: counter.accessToken,
        refreshToken: counter.refreshToken,
        expiresAtEpochMs: counter.expiresAt?.millisecondsSinceEpoch ?? 0,
      );

      state = state.copyWith(
        loading: false,
        triggerConfig: config,
        serviceEnabled: serviceEnabled,
        authState: auth,
        batteryOptimized: !batteryIgnored,
        notificationListenerEnabled: notificationListenerEnabled,
        isMiui: isMiui,
        musicProvider: musicProvider,
        musicRoutingMode: routingMode,
        connectedProviders: connected,
        musicAppInstalled: musicAppInstalled,
        ruleConfig: ruleConfig,
        logs: logLines,
        termsAccepted: acceptedTermsVersion == AppConstants.termsVersion,
      );

      // Load pending likes count
      final pendingLikes = await _settingsRepository.loadPendingLikes();
      if (pendingLikes.isNotEmpty) {
        state = state.copyWith(pendingLikesCount: pendingLikes.length);
      }

      _nativeEventsSub ??=
          _platformServiceRepository.events().listen(_onNativeEvent);
      // After subscribing, so a window that opens in between is not missed.
      await refreshUndoWindow();
      await refreshSpotifyDataDeletion();
      _linkSub ??= _appLinks.uriLinkStream.listen(_onIncomingLink);
      _connectivitySub ??= Connectivity()
          .onConnectivityChanged
          .listen(_onConnectivityChanged);
    } catch (error) {
      state = state.copyWith(
        loading: false,
        lastError: error.toString(),
      );
    }
  }

  /// Moves the events the native side buffered while no Flutter UI was
  /// attached into the stored log, keeping their own timestamps — `addLog`
  /// would stamp them `now` and file a like from last night under this
  /// morning.
  ///
  /// The native call empties the buffer, so this runs exactly once per
  /// start-up. It swallows whatever goes wrong: a throw here costs the
  /// background lines and nothing else, and must not take the rest of
  /// start-up with it (an older native half has no such method at all).
  ///
  /// Lines handed over just before a Spotify disconnect are not written
  /// after it: it deleted them on both sides (#340).
  Future<void> _persistBackgroundLogs() =>
      SpotifyDisconnectGuard.run(_persistDrainedLogs);

  Future<void> _persistDrainedLogs() async {
    try {
      final drained = await _platformServiceRepository.drainBackgroundLogs();
      // Oldest first, as the native side hands them over.
      for (final log in drained) {
        await _settingsRepository.appendLog(log);
      }
    } catch (_) {
      // Nothing to report to the user: the Logs screen just looks the way it
      // did before background logs were kept.
    }
  }

  Future<void> toggleService(bool enabled) async {
    try {
      await ensureRuntimePermissions();
      if (enabled) {
        await _platformServiceRepository.startForegroundListener();
      } else {
        await _platformServiceRepository.stopForegroundListener();
      }
      await _settingsRepository.saveServiceEnabled(enabled);
      state = state.copyWith(serviceEnabled: enabled, clearError: true);
      await addLog(
        actionType: 'service_toggle',
        result: LogResult.success,
        message: 'Service ${enabled ? 'enabled' : 'disabled'}',
      );
      if (enabled) {
        // Switching on is where the grant matters, and it is the moment the
        // user is most likely to have just changed it. Re-read it rather than
        // trusting startup, so the screen cannot say ACTIVE over a service
        // that has no way of hearing anything.
        await refreshNotificationListenerStatus();
      }
    } catch (error) {
      state = state.copyWith(lastError: error.toString());
    }
  }

  Future<void> ensureRuntimePermissions() async {
    final notificationStatus = await Permission.notification.status;
    if (notificationStatus.isGranted) {
      await addLog(
        actionType: 'permission_notification',
        result: LogResult.info,
        message: 'Notification permission already granted',
      );
      return;
    }

    final requested = await Permission.notification.request();
    if (requested.isGranted) {
      await addLog(
        actionType: 'permission_notification',
        result: LogResult.success,
        message: 'Notification permission granted',
      );
    } else if (requested.isPermanentlyDenied) {
      await addLog(
        actionType: 'permission_notification',
        result: LogResult.failure,
        message: 'Notification permission permanently denied; opening app settings',
      );
      await _platformServiceRepository.openNotificationSettings();
    } else {
      await addLog(
        actionType: 'permission_notification',
        result: LogResult.failure,
        message: 'Notification permission denied',
      );
    }
  }

  /// Switches the music service that likes go to, both here and in the
  /// native listener, and refreshes the connection state shown for it.
  ///
  /// Picking a service explicitly also leaves automatic routing, which is why
  /// re-picking the service already shown is not a no-op while automatic is on.
  Future<void> selectMusicProvider(MusicProvider provider) async {
    final wasAutomatic = state.musicRoutingMode == MusicRoutingMode.automatic;
    if (provider == state.musicProvider && !wasAutomatic) return;
    try {
      if (wasAutomatic) {
        await _persistRoutingMode(MusicRoutingMode.picker);
      }
      await _settingsRepository.saveMusicProvider(provider);
      await _platformServiceRepository.updateMusicProvider(provider);
      final auth = await _musicServiceRepository.getAuthState();
      final installed =
          await _platformServiceRepository.isMusicAppInstalled(provider);
      state = state.copyWith(
        musicProvider: provider,
        musicRoutingMode: MusicRoutingMode.picker,
        authState: auth,
        musicAppInstalled: installed,
        clearError: true,
        clearLikeResult: true,
      );
      await addLog(
        actionType: 'music_provider',
        result: LogResult.success,
        message: 'Music service set to ${provider.displayName}'
            '${auth.connected ? '' : ' (not connected)'}',
      );
    } catch (error) {
      state = state.copyWith(lastError: error.toString());
    }
  }

  /// Stores the routing mode on both sides at once: the trigger reads the
  /// native copy while Flutter is detached, so the two must never drift.
  Future<void> _persistRoutingMode(MusicRoutingMode mode) async {
    await _settingsRepository.saveMusicRoutingMode(mode);
    await _platformServiceRepository.updateMusicRoutingMode(mode);
  }

  /// Turns on automatic routing: likes follow whichever connected service is
  /// playing. Opt-in, and only offered while [AppState.canRouteAutomatically]
  /// holds — a request made without it is ignored rather than stored, so the
  /// app never sits in a mode it cannot honour.
  Future<void> selectAutomaticRouting() async {
    if (state.musicRoutingMode == MusicRoutingMode.automatic) return;
    if (!state.canRouteAutomatically) return;
    try {
      await _persistRoutingMode(MusicRoutingMode.automatic);
      state = state.copyWith(
        musicRoutingMode: MusicRoutingMode.automatic,
        clearError: true,
        clearLikeResult: true,
      );
      await addLog(
        actionType: 'music_provider',
        result: LogResult.success,
        message: 'Music service set to Automatic '
            '(follows whichever connected service is playing)',
      );
    } catch (error) {
      state = state.copyWith(lastError: error.toString());
    }
  }

  /// Records which service an automatic like went to, and why.
  void _onAutomaticRouting(MusicRoutingDecision decision) {
    if (!mounted) return;
    unawaited(addLog(
      actionType: 'music_routing',
      result: LogResult.info,
      message: decision.logLine,
    ));
  }

  /// Re-reads which services are signed in; automatic routing is only on
  /// offer while at least two are.
  Future<void> refreshConnectedProviders() async {
    try {
      final connected = await _musicRoutingRepository.connectedProviders();
      if (!mounted) return;
      state = state.copyWith(connectedProviders: connected);
      await _dropAutomaticIfUnavailable();
    } catch (_) {
      // Leaving the previous set in place beats emptying it on a transient
      // failure: the picker keeps working either way.
    }
  }

  /// Falls back to the picker when automatic can no longer be honoured (a
  /// service signed out, or notification access was revoked), so the stored
  /// mode never disagrees with what the UI offers.
  Future<void> _dropAutomaticIfUnavailable() async {
    if (state.musicRoutingMode != MusicRoutingMode.automatic) return;
    if (state.canRouteAutomatically) return;
    await _persistRoutingMode(MusicRoutingMode.picker);
    if (!mounted) return;
    state = state.copyWith(musicRoutingMode: MusicRoutingMode.picker);
    await addLog(
      actionType: 'music_provider',
      result: LogResult.info,
      message: 'Automatic routing is unavailable; '
          'likes go to ${state.musicProvider.displayName}',
    );
  }

  /// Records that the user accepted the current end-user terms (#324), which
  /// is what lets [connectMusicService] start Spotify's sign-in.
  Future<void> acceptTerms() async {
    try {
      await _settingsRepository
          .saveAcceptedTermsVersion(AppConstants.termsVersion);
      state = state.copyWith(termsAccepted: true, clearError: true);
      await addLog(
        actionType: 'terms_accepted',
        result: LogResult.success,
        message: 'Terms of Service accepted '
            '(version ${AppConstants.termsVersion})',
      );
    } catch (error) {
      state = state.copyWith(lastError: error.toString());
    }
  }

  Future<void> connectMusicService() async {
    final name = state.musicProvider.displayName;
    // Spotify Developer Terms V.11: the user accepts the end-user terms
    // before signing in. The screen keeps Connect off until then; this is
    // the same rule for any other caller.
    if (state.musicProvider == MusicProvider.spotify && !state.termsAccepted) {
      await addLog(
        actionType: 'service_connect',
        result: LogResult.failure,
        message: 'Accept the Terms of Service before signing in to $name.',
      );
      return;
    }
    try {
      if (!state.musicAppInstalled) {
        await addLog(
          actionType: 'service_connect',
          result: LogResult.failure,
          message: '$name app is not installed.',
        );
      }
      await _musicServiceRepository.connect();
      await addLog(
        actionType: 'service_connect',
        result: LogResult.info,
        message: 'Waiting for $name sign-in...',
      );
    } catch (error) {
      state = state.copyWith(lastError: error.toString());
    }
  }

  /// Called after a sign-in completed outside [connectMusicService] (e.g.
  /// YouTube Music's device code approved on another device).
  Future<void> onMusicServiceSignedIn() async {
    try {
      final auth = await _musicServiceRepository.getAuthState();
      state = state.copyWith(authState: auth, clearError: true);
      await refreshConnectedProviders();
      await addLog(
        actionType: 'service_connect',
        result: LogResult.success,
        message: '${state.musicProvider.displayName} connected successfully',
      );
    } catch (error) {
      state = state.copyWith(lastError: error.toString());
    }
  }

  /// Re-reads the sign-in of the picked service: it can end without the user
  /// doing anything (#344), and the screens say so.
  ///
  /// Which services Automatic can choose from is left alone, so an ended
  /// sign-in does not switch the user's Automatic off for good.
  Future<void> refreshSignInState() async {
    try {
      final auth = await _musicServiceRepository.getAuthState();
      if (!mounted) return;
      state = state.copyWith(authState: auth);
    } catch (error) {
      if (!mounted) return;
      state = state.copyWith(lastError: error.toString());
    }
  }

  Future<void> disconnectMusicService() async {
    await _musicServiceRepository.disconnect();
    state = state.copyWith(
      authState: const SpotifyAuthState.disconnected(),
      clearError: true,
    );
    await refreshConnectedProviders();
    // A Spotify disconnect may leave the counter sheet's rows pending (#323).
    await refreshSpotifyDataDeletion();
    await addLog(
      actionType: 'service_disconnect',
      result: LogResult.success,
      message: '${state.musicProvider.displayName} disconnected',
    );
  }

  Future<void> saveTriggerConfig(TriggerConfig config) async {
    final errors = config.validate();
    if (errors.isNotEmpty) {
      state = state.copyWith(lastError: errors.join(' '));
      return;
    }
    await _settingsRepository.saveTriggerConfig(config);
    await _platformServiceRepository.updateTriggerConfig(config);
    state = state.copyWith(triggerConfig: config, clearError: true);
    await addLog(
      actionType: 'trigger_config',
      result: LogResult.success,
      message: 'Trigger config updated to ${config.pattern} (${config.windowMs}ms)',
    );
  }

  /// What the native listener says stands in the way of the triple-tap like
  /// (#158). Read on demand rather than kept in [AppState]: the answer moves
  /// with things the app never hears about (an adb grant, earbuds pairing).
  Future<TripleTapStatus> readTripleTapStatus() =>
      _platformServiceRepository.tripleTapStatus();

  Future<void> saveRuleConfig(RuleConfig config) async {
    final normalized = config.copyWith(
      archivePlaylistName: config.archivePlaylistName.trim(),
      bestPlaylistName: config.bestPlaylistName.trim(),
      likePlaylistName: config.likePlaylistName.trim(),
    );
    final errors = normalized.validate();
    if (errors.isNotEmpty) {
      state = state.copyWith(lastError: errors.join(' '));
      return;
    }
    final waiting =
        await _musicServiceRepository.featuresAwaitingGrant(normalized);
    if (waiting.isEmpty) {
      // A grant still out stays out: the screen shows its feature off, so
      // this save says nothing about it. When Spotify answers, only that
      // feature's switches are put on top of these rules (_finishGrant).
      await _applyRuleConfig(normalized);
      return;
    }

    // A feature switched on that the sign-in was not granted the scope for
    // (#322): it stays off, everywhere, until Spotify says yes.
    await _applyRuleConfig(SpotifyFeature.switchOff(normalized, waiting));
    // The re-authorization is a Spotify sign-in, so it waits for the
    // end-user terms like Connect does (#324). Terms already accepted are
    // not asked again.
    if (!state.termsAccepted) {
      _rulesAwaitingGrant = null;
      final message = _grantNeedsTermsMessage(waiting);
      state = state.copyWith(lastError: message);
      await addLog(
        actionType: 'spotify_grant',
        result: LogResult.failure,
        message: message,
      );
      return;
    }
    _rulesAwaitingGrant = normalized;
    _grantWaitsFor = waiting;
    state = state.copyWith(lastError: _awaitingGrantMessage(waiting));
    await addLog(
      actionType: 'spotify_grant',
      result: LogResult.info,
      message: _awaitingGrantMessage(waiting),
    );
    try {
      await _musicServiceRepository.requestGrant(normalized);
    } catch (error) {
      await _refuseGrant(waiting, error);
    }
  }

  Future<void> _applyRuleConfig(RuleConfig config) async {
    await _settingsRepository.saveRuleConfig(config);
    await _platformServiceRepository.updateRuleConfig(config);
    state = state.copyWith(ruleConfig: config, clearError: true);
    await addLog(
      actionType: 'rule_config',
      result: LogResult.success,
      message: 'Rule config updated',
    );
  }

  /// Switches on what a re-authorization was out for, once the sign-in that
  /// just completed covers it; otherwise it stays off and the user is told.
  /// Only the waiting features' switches come from the rules saved at the
  /// time: everything else stays as saved since.
  Future<void> _finishGrant() async {
    final pending = _rulesAwaitingGrant;
    if (pending == null) return;
    _rulesAwaitingGrant = null;
    final merged = SpotifyFeature.switchOn(
      state.ruleConfig,
      _grantWaitsFor,
      from: pending,
    );
    final stillWaiting =
        await _musicServiceRepository.featuresAwaitingGrant(merged);
    if (stillWaiting.isNotEmpty) {
      await _refuseGrant(stillWaiting, null);
      return;
    }
    await _applyRuleConfig(merged);
  }

  Future<void> _refuseGrant(Set<SpotifyFeature> features, Object? error) async {
    _rulesAwaitingGrant = null;
    final message = _grantRefusedMessage(features, error);
    state = state.copyWith(lastError: message);
    await addLog(
      actionType: 'spotify_grant',
      result: LogResult.failure,
      message: message,
    );
  }

  static String _featureNames(Set<SpotifyFeature> features) => features
      .where((feature) => feature != SpotifyFeature.like)
      .map((feature) => feature.label)
      .join(' and ');

  static String _scopeNames(Set<SpotifyFeature> features) =>
      SpotifyFeature.values
          .where((feature) =>
              feature != SpotifyFeature.like && features.contains(feature))
          .expand((feature) => feature.scopes)
          .join(', ');

  static String _awaitingGrantMessage(Set<SpotifyFeature> features) =>
      '${_featureNames(features)} needs a Spotify permission this sign-in '
      'does not have yet '
      '(${_scopeNames(features)}). Approve it on the Spotify page that just '
      'opened; until then it stays off.';

  static String _grantRefusedMessage(
    Set<SpotifyFeature> features,
    Object? error,
  ) =>
      '${_featureNames(features)} stays off: Spotify did not grant the '
      'permission it needs (${_scopeNames(features)})'
      '${error == null ? '' : ' — $error'}. '
      'Switch it on again to retry.';

  static String _grantNeedsTermsMessage(Set<SpotifyFeature> features) =>
      '${_featureNames(features)} stays off: switching it on needs a new '
      'Spotify sign-in, and the Terms of Service have to be accepted first. '
      'Accept them in Connected services, then switch it on again.';

  Future<void> requestBatteryOptimizationExemption() async {
    await _platformServiceRepository.openIgnoreBatteryOptimizationSettings();
    await refreshBatteryOptimizationStatus();
  }

  Future<void> openBatteryOptimizationSettings() async {
    await _platformServiceRepository.openBatteryOptimizationSettings();
  }

  Future<void> openMiuiAutostartSettings() async {
    await _platformServiceRepository.openMiuiAutostartSettings();
  }

  Future<void> openNotificationSettings() async {
    await _platformServiceRepository.openNotificationSettings();
  }

  Future<void> openNotificationListenerSettings() async {
    await _platformServiceRepository.openNotificationListenerSettings();
    await addLog(
      actionType: 'notification_listener',
      result: LogResult.info,
      message: 'Opened notification access settings; enable access and tap refresh',
    );
  }

  Future<void> refreshNotificationListenerStatus() async {
    final enabled = await _platformServiceRepository.isNotificationListenerEnabled();
    state = state.copyWith(notificationListenerEnabled: enabled);
    await _dropAutomaticIfUnavailable();
    if (!enabled) {
      await addLog(
        actionType: 'notification_listener',
        result: LogResult.failure,
        message: 'Notification access is off — the trigger cannot see '
            'pause/play, so it will never fire',
      );
    }
  }

  /// Re-reads whether a Spotify disconnect's counter-sheet deletion is still
  /// pending (#323). A failed read leaves the last answer in place.
  Future<void> refreshSpotifyDataDeletion() async {
    try {
      final pending =
          await _platformServiceRepository.spotifySheetPurgePending();
      if (!mounted) return;
      state = state.copyWith(spotifySheetDeletionPending: pending);
    } catch (_) {
      // The flag only informs; nothing else depends on it.
    }
  }

  Future<void> refreshBatteryOptimizationStatus() async {
    final ignored = await _platformServiceRepository.isIgnoringBatteryOptimizations();
    state = state.copyWith(batteryOptimized: !ignored);
  }

  /// A like still running when Spotify is disconnected logs nothing about
  /// its track afterwards (#340).
  Future<void> likeCurrentTrackNow() =>
      SpotifyDisconnectGuard.run(_likeCurrentTrackNow);

  Future<void> _likeCurrentTrackNow() async {
    try {
      state = state.copyWith(clearError: true, clearLikeResult: true, liking: true);
      final result = await _musicServiceRepository.likeCurrentTrack();
      state = state.copyWith(lastLikeResult: result, liking: false);
      if (result.skippedCooldown) {
        await addLog(
          actionType: 'like_track',
          targetId: result.trackName,
          trackUrl: result.trackUrl,
          result: LogResult.info,
          message: 'Skipped — ${result.trackName} was liked recently (cooldown)',
        );
        return;
      }
      await addLog(
        actionType: 'like_track',
        targetId: result.trackName,
        trackUrl: result.trackUrl,
        result: LogResult.success,
        message: _likedMessage(result),
      );
      if (result.removedFromArchive) {
        await addLog(
          actionType: 'archive_remove',
          result: LogResult.success,
          message: 'Removed from archive playlist',
        );
      }
      if (result.addedToLikePlaylist) {
        await addLog(
          actionType: 'like_playlist_add',
          targetId: result.trackName,
          trackUrl: result.trackUrl,
          result: LogResult.success,
          message: 'Added to like playlist',
        );
      }
      if (result.partialFailureMessage != null) {
        // Half of a "both" like did not go through. The like still counted,
        // so this is a separate line rather than a failed like.
        await addLog(
          actionType: 'like_playlist_add',
          targetId: result.trackName,
          trackUrl: result.trackUrl,
          result: LogResult.failure,
          message: result.partialFailureMessage!,
        );
      }
      if (result.addedToBest) {
        await addLog(
          actionType: 'best_add',
          result: LogResult.success,
          message: 'Added to best playlist',
        );
      }
      if (result.followedArtistNames.isNotEmpty) {
        await addLog(
          actionType: 'follow_artist',
          trackUrl: result.trackUrl,
          result: LogResult.success,
          message: 'Auto-followed: ${result.followedArtistNames.join(", ")}',
        );
      }
    } on MusicServiceSignInEndedException catch (error) {
      // The screen asks to sign in again, so there is no error to repeat.
      state = state.copyWith(liking: false);
      await refreshSignInState();
      await _logNotConnected(error);
    } on MusicServiceNotConnectedException catch (error) {
      state = state.copyWith(lastError: error.toString(), liking: false);
      await _logNotConnected(error);
    } catch (error) {
      state = state.copyWith(lastError: error.toString(), liking: false);
      await addLog(
        actionType: 'like_track',
        result: LogResult.failure,
        httpCode: error is MusicServiceHttpException ? error.statusCode : null,
        message: 'Like command failed: $error',
      );
      // Try to queue for offline retry — we need the track info.
      // If we can still reach Spotify to get current track, queue it.
      await _tryQueueCurrentTrack();
    }
  }

  /// Log line for a like that went through. The "(xN)" counter is shown only
  /// when the like was counted (YouTube Music counts only while signed in
  /// with a shared counter configured).
  static String _likedMessage(LikeResult result) {
    if (result.alreadyLiked) return 'Already liked: ${result.trackName}';
    if (result.trackLikeCount > 0) {
      return 'Liked: ${result.trackName} (x${result.trackLikeCount})';
    }
    return 'Liked: ${result.trackName}';
  }

  /// Nothing was sent: the selected service has no sign-in. Not queued for
  /// retry, since coming back online won't fix it.
  Future<void> _logNotConnected(MusicServiceNotConnectedException error) {
    return addLog(
      actionType: 'like_track',
      result: LogResult.failure,
      message: 'Like skipped: $error. Connect it under Connected services.',
    );
  }

  Future<void> _tryQueueCurrentTrack() async {
    try {
      // Attempt to get current track info for queuing — may also fail if fully offline
      final auth = await _musicServiceRepository.getAuthState();
      if (!auth.connected || auth.accessToken == null) return;

      // If we can't even get track info, nothing to queue
    } catch (_) {
      // Fully offline — can't queue without track info
    }
  }

  Future<void> _onConnectivityChanged(List<ConnectivityResult> result) async {
    if (result.contains(ConnectivityResult.none)) return;

    final pending = await _settingsRepository.loadPendingLikes();
    if (pending.isEmpty) return;

    await addLog(
      actionType: 'process_pending',
      result: LogResult.info,
      message: 'Online — processing ${pending.length} queued like(s)...',
    );
    final processed = await _musicServiceRepository.processPendingLikes(pending);
    if (processed > 0) {
      await addLog(
        actionType: 'process_pending',
        result: LogResult.success,
        message: 'Processed $processed queued like(s)',
      );
      final remaining = await _settingsRepository.loadPendingLikes();
      state = state.copyWith(pendingLikesCount: remaining.length);
    }
  }

  /// Queue a track for offline retry on the currently selected service.
  ///
  /// YouTube Music likes are never queued: its like targets whatever is
  /// playing, so replaying it later would like a different song.
  Future<void> queueTrackForLater(TrackInfo trackInfo) async {
    final provider = await _settingsRepository.loadMusicProvider();
    if (provider == MusicProvider.ytmusic) return;
    final pending = PendingLike(
      trackId: trackInfo.trackId,
      trackName: trackInfo.trackName,
      artistIds: trackInfo.artistIds,
      artistNames: trackInfo.artistNames,
      queuedAt: DateTime.now().toUtc(),
      providerId: provider.id,
    );
    await _settingsRepository.addPendingLike(pending);
    final count = (await _settingsRepository.loadPendingLikes()).length;
    state = state.copyWith(pendingLikesCount: count);
    await addLog(
      actionType: 'queue_pending',
      targetId: trackInfo.trackId,
      trackUrl: trackInfo.trackUrl,
      result: LogResult.info,
      message: 'Queued for later: ${trackInfo.trackName}',
    );
  }

  Future<void> clearLogs() async {
    await _settingsRepository.clearLogs();
    state = state.copyWith(logs: <AppLog>[]);
  }

  Future<void> exportDiagnostics() async {
    try {
      final packageInfo = await PackageInfo.fromPlatform();
      final androidInfo = await DeviceInfoPlugin().androidInfo;
      final likeCounts = await _musicServiceRepository.loadAllLikeCounts();

      final bundle = <String, dynamic>{
        'exportedAt': DateTime.now().toUtc().toIso8601String(),
        'app': <String, dynamic>{
          'packageName': packageInfo.packageName,
          'version': packageInfo.version,
          'buildNumber': packageInfo.buildNumber,
        },
        'device': <String, dynamic>{
          'manufacturer': androidInfo.manufacturer,
          'model': androidInfo.model,
          'androidRelease': androidInfo.version.release,
          'sdkInt': androidInfo.version.sdkInt,
        },
        'service': <String, dynamic>{
          'enabled': state.serviceEnabled,
          'isMiui': state.isMiui,
          'batteryOptimized': state.batteryOptimized,
          'notificationListenerEnabled': state.notificationListenerEnabled,
          'musicProvider': state.musicProvider.id,
          'musicAppInstalled': state.musicAppInstalled,
        },
        // Only non-secret auth fields — never export accessToken/refreshToken.
        'auth': <String, dynamic>{
          'connected': state.authState.connected,
          'isExpired': state.authState.isExpired,
        },
        'triggerConfig': <String, dynamic>{
          'pattern': state.triggerConfig.pattern,
          'windowMs': state.triggerConfig.windowMs,
          'debounceMs': state.triggerConfig.debounceMs,
        },
        'ruleConfig': state.ruleConfig.toJson(),
        'likeCounts': likeCounts,
        'logs': state.logs.map((log) => log.toJson()).toList(),
      };

      final jsonText = const JsonEncoder.withIndent('  ').convert(bundle);
      await SharePlus.instance.share(
        ShareParams(text: jsonText, subject: 'Like Current Song diagnostics export'),
      );
      await addLog(
        actionType: 'export_diagnostics',
        result: LogResult.success,
        message: 'Exported diagnostics bundle (${state.logs.length} log entries)',
      );
    } catch (error) {
      state = state.copyWith(lastError: error.toString());
      await addLog(
        actionType: 'export_diagnostics',
        result: LogResult.failure,
        message: 'Diagnostics export failed: $error',
      );
    }
  }

  Future<void> addLog({
    required String actionType,
    String? targetId,
    String? trackUrl,
    LogResult result = LogResult.info,
    int? httpCode,
    required String message,
  }) async {
    await _settingsRepository.appendLog(AppLog(
      at: DateTime.now().toUtc(),
      actionType: actionType,
      targetId: targetId,
      trackUrl: trackUrl,
      result: result,
      httpCode: httpCode,
      message: message,
    ));
    final logs = await _settingsRepository.loadLogs();
    state = state.copyWith(logs: logs);
  }

  Future<void> _onIncomingLink(Uri uri) async {
    try {
      final handled = await _musicServiceRepository.handleAuthCallback(uri);
      if (handled) {
        final auth = await _musicServiceRepository.getAuthState();
        state = state.copyWith(authState: auth, clearError: true);
        await addLog(
          actionType: 'oauth_callback',
          result: LogResult.success,
          message: '${state.musicProvider.displayName} connected successfully',
        );
        await _finishGrant();
      }
    } catch (error) {
      if (_rulesAwaitingGrant != null) {
        // Declined on the consent page: what waited stays off, and says why.
        await _refuseGrant(_grantWaitsFor, error);
        return;
      }
      state = state.copyWith(lastError: 'OAuth callback failed: $error');
    }
  }

  void _onNativeEvent(Map<String, dynamic> event) {
    final type = event['type'] as String?;
    final value = event['value'];

    if (type == 'state' && value is bool) {
      state = state.copyWith(serviceEnabled: value);
      return;
    }

    if (type == 'log' && value is String) {
      unawaited(addLog(
        actionType: event['actionType'] as String? ?? 'native',
        targetId: event['targetId'] as String?,
        result: LogResult.fromName(event['result'] as String?),
        httpCode: event['httpCode'] as int?,
        message: value,
      ));
      if (event['actionType'] == AppConstants.spotifySignInEndedAction) {
        unawaited(refreshSignInState());
      }
      return;
    }

    if (type == 'media' && value is String) {
      unawaited(addLog(
        actionType: 'media_event',
        result: LogResult.info,
        message: 'Media event: $value',
      ));
      return;
    }

    if (type == 'undo_window') {
      _showUndoWindow(UndoWindow.fromChannel(value));
      return;
    }
  }

  /// Asks the native journal for the current undo window and shows it.
  ///
  /// Called at start-up so a like made while the app was closed can be undone
  /// from the button once it opens (#268); later changes arrive as
  /// `undo_window` events. A failure only hides the button: the gesture and
  /// the notification action still undo.
  Future<void> refreshUndoWindow() async {
    try {
      _showUndoWindow(await _platformServiceRepository.undoWindow());
    } catch (_) {
      _showUndoWindow(null);
    }
  }

  /// Shows [window] until it closes, or hides the button for null. The
  /// journal sends no event when a window simply runs out, so a timer hides
  /// it just past its close time (the close itself is inclusive). A window
  /// that has already closed is hidden on the timer's first turn.
  void _showUndoWindow(UndoWindow? window) {
    _undoWindowTimer?.cancel();
    _undoWindowTimer = null;
    if (window == null) {
      state = state.copyWith(clearUndoWindow: true);
      return;
    }
    state = state.copyWith(undoWindow: window);
    _undoWindowTimer = Timer(
      window.closesAt.difference(DateTime.now()) +
          const Duration(milliseconds: 1),
      () => state = state.copyWith(clearUndoWindow: true),
    );
  }

  /// The main screen's Undo button: undoes the like the window offers,
  /// through the same native path as the gesture, so it plays the same tone
  /// and vibration (#268). The button hides at once; the journal's own event
  /// then confirms that.
  Future<void> undoLastLike() async {
    final window = state.undoWindow;
    if (window == null) return;
    _showUndoWindow(null);
    try {
      final result = await _platformServiceRepository.undoLike(window.pressId);
      await addLog(
        actionType: 'undo',
        result: LogResult.info,
        message: switch (result) {
          UndoTapResult.undo => 'Undo tapped in the app: undoing the last like',
          UndoTapResult.alreadyUndoing =>
            'Undo tapped while the undo is already under way',
          UndoTapResult.tooLate =>
            'Undo tapped, but that like can no longer be undone: nothing undone',
        },
      );
    } catch (error) {
      await addLog(
        actionType: 'undo',
        result: LogResult.failure,
        message: 'Undo from the app failed: $error',
      );
      // Nothing was undone: offer the like again while it still can be.
      await refreshUndoWindow();
    }
  }

  @override
  void dispose() {
    _musicRoutingRepository.onAutomaticRouting = null;
    _nativeEventsSub?.cancel();
    _linkSub?.cancel();
    _connectivitySub?.cancel();
    _undoWindowTimer?.cancel();
    super.dispose();
  }
}
