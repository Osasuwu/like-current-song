import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/domain/entities/app_log.dart';
import 'package:like_spotify_mobile_app/presentation/screens/logs_screen.dart';

import '../../helpers/launched_urls.dart';
import '../../helpers/screen_harness.dart';

void main() {
  group('formatLogTime', () {
    test('shows only the clock for something from today', () {
      final now = DateTime(2026, 9, 22, 20, 5);
      final at = DateTime(2026, 9, 22, 18, 34).toUtc();
      expect(formatLogTime(at, now: now), '18:34');
    });

    test('adds the day once the event is not from today', () {
      // The point of the whole screen once background events are kept: an
      // entry from last night must not read like one from a minute ago.
      final now = DateTime(2026, 9, 22, 9, 0);
      final at = DateTime(2026, 9, 21, 23, 58).toUtc();
      expect(formatLogTime(at, now: now), '21 Sep 23:58');
    });

    test('adds the year once that differs too', () {
      final now = DateTime(2026, 1, 2, 9, 0);
      final at = DateTime(2025, 12, 31, 23, 58).toUtc();
      expect(formatLogTime(at, now: now), '31 Dec 2025 23:58');
    });

    test('pads a single-digit hour and minute', () {
      final now = DateTime(2026, 9, 22, 20, 5);
      final at = DateTime(2026, 9, 22, 7, 4).toUtc();
      expect(formatLogTime(at, now: now), '07:04');
    });
  });

  group('LogsScreen', () {
    testWidgets('puts the time in front of every entry', (tester) async {
      // A couple of hours back, so the rendered clock differs from the
      // current one and the assertion cannot pass by accident.
      final at = DateTime.now().subtract(const Duration(hours: 2));
      await tester.pumpWidget(
        hostScreen(
          const LogsScreen(),
          logs: <AppLog>[
            AppLog(
              at: at.toUtc(),
              actionType: 'like_track',
              targetId: 'SyntheticTrackId000001',
              result: LogResult.success,
              httpCode: 200,
              message: 'Liked track',
            ),
          ],
        ),
      );
      await tester.pumpAndSettle();

      String two(int value) => value.toString().padLeft(2, '0');
      // `textContaining`, so a date prefix around midnight does not matter.
      expect(
        find.textContaining(
          '${two(at.hour)}:${two(at.minute)} · like_track · '
          'SyntheticTrackId000001 · HTTP 200',
        ),
        findsOneWidget,
      );
    });

    testWidgets('shows the logo and link on the lines that name a Spotify '
        'track, white on a dark theme (#343)', (tester) async {
      final launched = captureLaunchedUrls();
      final at = DateTime.utc(2026, 9, 22, 10);
      await tester.pumpWidget(
        hostScreen(
          Theme(
            data: ThemeData(brightness: Brightness.dark),
            child: const LogsScreen(),
          ),
          logs: <AppLog>[
            AppLog(
              at: at,
              actionType: 'like_track',
              targetId: 'Test Song',
              trackUrl: 'https://example.test/trk-42',
              result: LogResult.success,
              message: 'Liked: Test Song',
            ),
            AppLog(at: at, actionType: 'service_toggle', message: 'Service on'),
          ],
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Service on'), findsOneWidget);
      expect(
        find.image(const AssetImage('assets/spotify/logo-white.png')),
        findsOneWidget,
      );
      await tester.tap(find.text('LISTEN ON SPOTIFY'));
      await tester.pumpAndSettle();
      expect(launched, <String>['https://example.test/trk-42']);
    });
  });
}
