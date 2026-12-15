import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/core/app_constants.dart';
import 'package:like_spotify_mobile_app/data/settings/shared_prefs_settings_repository.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_disconnect_guard.dart';
import 'package:like_spotify_mobile_app/domain/entities/app_log.dart';
import 'package:like_spotify_mobile_app/domain/entities/pending_like.dart';
import 'package:like_spotify_mobile_app/domain/entities/rule_config.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  late SharedPrefsSettingsRepository repo;

  setUp(() {
    repo = SharedPrefsSettingsRepository();
  });

  Future<Map<String, dynamic>?> savedRuleConfig() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString('rule_config');
    return raw == null ? null : jsonDecode(raw) as Map<String, dynamic>;
  }

  group('loadRuleConfig', () {
    test('fresh install: extra actions off with empty names, and pinned', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});

      final config = await repo.loadRuleConfig();

      expect(config.toJson(), equals(RuleConfig.defaults().toJson()));
      expect(config.archiveRemoveEnabled, isFalse);
      expect(config.bestEnabled, isFalse);
      expect(config.followArtistEnabled, isFalse);
      expect(config.archivePlaylistName, isEmpty);
      expect(config.bestPlaylistName, isEmpty);
      // Persisted so later launches (which will have logs etc.) cannot flip it.
      expect(await savedRuleConfig(), equals(RuleConfig.defaults().toJson()));
    });

    test('fresh install stays off on the next launch once the app has been used', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      await repo.loadRuleConfig();
      await repo.saveServiceEnabled(true);

      final config = await repo.loadRuleConfig();

      expect(config.archiveRemoveEnabled, isFalse);
      expect(config.bestEnabled, isFalse);
      expect(config.followArtistEnabled, isFalse);
    });

    test('upgrade: a v1.0.3 saved payload is kept exactly', () async {
      final saved = <String, dynamic>{
        'archiveRemoveEnabled': true,
        'archivePlaylistName': 'My Archive',
        'bestEnabled': true,
        'bestPlaylistName': 'Top Picks',
        'bestThreshold': 4,
        'followArtistEnabled': false,
        'followArtistThreshold': 7,
        'likeCooldownEnabled': true,
        'likeCooldownMinutes': 15,
      };
      SharedPreferences.setMockInitialValues(<String, Object>{
        'rule_config': jsonEncode(saved),
        'service_enabled': true,
      });

      final config = await repo.loadRuleConfig();

      // Every value the old build wrote survives untouched, and the settings
      // added since land on the behaviour that install already had.
      expect(
        config.toJson(),
        equals(<String, dynamic>{
          ...saved,
          'likeDestination': 'native',
          'likePlaylistName': '',
        }),
      );
    });

    test('upgrade: pre-rule_config legacy keys migrate with the old actions on', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{
        'archive_playlist_name': 'Old Archive',
      });

      final config = await repo.loadRuleConfig();

      expect(config.archiveRemoveEnabled, isTrue);
      expect(config.archivePlaylistName, 'Old Archive');
      expect(config.bestEnabled, isTrue);
      expect(config.bestPlaylistName, AppConstants.legacyBestPlaylistName);
      expect(config.followArtistEnabled, isTrue);
      expect(await savedRuleConfig(), equals(config.toJson()));
    });

    for (final marker in <String, Object>{
      'service_enabled': false,
      'logs': <String>['a log line'],
      'trigger_pattern': 'pause,play',
      'pending_likes': '[]',
    }.entries) {
      test('upgrade: used install without saved rules keeps the old all-on '
          'behaviour (marker: ${marker.key})', () async {
        SharedPreferences.setMockInitialValues(<String, Object>{
          marker.key: marker.value,
        });

        final config = await repo.loadRuleConfig();

        expect(config.toJson(), equals(RuleConfig.legacyDefaults().toJson()));
        expect(await savedRuleConfig(), equals(RuleConfig.legacyDefaults().toJson()));
      });
    }
  });

  group('triple-tap mode', () {
    test('is off on a fresh install', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});

      expect((await repo.loadTriggerConfig()).tripleTapEnabled, isFalse);
    });

    test('a saved choice is read back by a later instance', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      final config = await repo.loadTriggerConfig();

      await repo.saveTriggerConfig(config.copyWith(tripleTapEnabled: true));
      expect(
        (await SharedPrefsSettingsRepository().loadTriggerConfig()).tripleTapEnabled,
        isTrue,
      );

      await repo.saveTriggerConfig(config.copyWith(tripleTapEnabled: false));
      expect(
        (await SharedPrefsSettingsRepository().loadTriggerConfig()).tripleTapEnabled,
        isFalse,
      );
    });
  });

  group('promoted tracks', () {
    test('a fresh install has promoted nothing', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});

      expect(await repo.loadPromotedTracks(), isEmpty);
    });

    test('a promoted track is remembered by a later instance', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});

      await repo.markTrackPromoted('track-a');
      await repo.markTrackPromoted('track-b');
      await repo.markTrackPromoted('track-a');

      expect(await SharedPrefsSettingsRepository().loadPromotedTracks(),
          equals(<String>{'track-a', 'track-b'}));
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getStringList('promoted_tracks'),
          unorderedEquals(<String>['track-a', 'track-b']));
    });
  });

  group('forgetSpotifyData (#323)', () {
    PendingLike queued(String trackId, String provider) => PendingLike(
          trackId: trackId,
          trackName: 'Song $trackId',
          artistIds: const <String>['artist-1'],
          artistNames: const <String>['Artist One'],
          queuedAt: DateTime.utc(2026, 12, 14),
          providerId: provider,
        );

    test('drops Spotify likes from the queue and keeps YouTube Music ones',
        () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      await repo.savePendingLikes(<PendingLike>[
        queued('sp-track', 'spotify'),
        queued('yt-track', 'ytmusic'),
      ]);

      await repo.forgetSpotifyData();

      final left = await SharedPrefsSettingsRepository().loadPendingLikes();
      expect(left.map((like) => like.trackId), <String>['yt-track']);
    });

    test('forgets the promoted tracks and every log line', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      await repo.markTrackPromoted('sp-track');
      await repo.appendLog(AppLog(
        at: DateTime.utc(2026, 12, 14),
        actionType: 'like_track',
        targetId: 'sp-track',
        message: 'Liked Song sp-track',
      ));

      await repo.forgetSpotifyData();

      final later = SharedPrefsSettingsRepository();
      expect(await later.loadPromotedTracks(), isEmpty);
      expect(await later.loadLogs(), isEmpty);
    });

    test('work still running at the disconnect writes none of it back (#340)',
        () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      // The queue as a pending-like retry read it before the disconnect.
      final readBefore = <PendingLike>[
        queued('sp-track', 'spotify'),
        queued('yt-track', 'ytmusic'),
      ];
      await repo.savePendingLikes(readBefore);

      await SpotifyDisconnectGuard.run(() async {
        SpotifyDisconnectGuard.disconnected();
        // The disconnect's own deletion goes through wherever it is called.
        await repo.forgetSpotifyData();
        await repo.savePendingLikes(readBefore);
        await repo.addPendingLike(queued('sp-late', 'spotify'));
        await repo.markTrackPromoted('sp-track');
        await repo.appendLog(AppLog(
          at: DateTime.utc(2026, 12, 14),
          actionType: 'like_track',
          targetId: 'sp-track',
          message: 'Liked: Song sp-track',
        ));
      });

      final later = SharedPrefsSettingsRepository();
      expect(
        (await later.loadPendingLikes()).map((like) => like.trackId),
        <String>['yt-track'],
      );
      expect(await later.loadPromotedTracks(), isEmpty);
      expect(await later.loadLogs(), isEmpty);
    });
  });

  group('accepted terms version (#324)', () {
    test('a fresh install has accepted no version', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});

      expect(await repo.loadAcceptedTermsVersion(), isNull);
    });

    test('an accepted version is read back by a later instance, with when',
        () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});

      await repo.saveAcceptedTermsVersion('2026-12-14');

      expect(
        await SharedPrefsSettingsRepository().loadAcceptedTermsVersion(),
        '2026-12-14',
      );
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('accepted_terms_version'), '2026-12-14');
      // When it was accepted is kept beside the version, as a record.
      final at = DateTime.tryParse(prefs.getString('accepted_terms_at') ?? '');
      expect(at, isNotNull);
      expect(at!.isUtc, isTrue);
    });

    test('accepting a newer version replaces the older one', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{
        'accepted_terms_version': '2020-01-01',
      });

      await repo.saveAcceptedTermsVersion('2026-12-14');

      expect(await repo.loadAcceptedTermsVersion(), '2026-12-14');
    });
  });
}
