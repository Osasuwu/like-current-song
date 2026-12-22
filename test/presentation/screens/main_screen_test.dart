import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/domain/entities/music_provider.dart';
import 'package:like_spotify_mobile_app/domain/entities/spotify_auth_state.dart';
import 'package:like_spotify_mobile_app/domain/entities/undo_window.dart';
import 'package:like_spotify_mobile_app/presentation/screens/main_screen.dart';
import 'package:like_spotify_mobile_app/presentation/state/app_providers.dart';
import 'package:mocktail/mocktail.dart';

import '../../helpers/app_controller_harness.dart';
import '../../helpers/screen_harness.dart';

void main() {
  group('Undo button (#268)', () {
    late AppControllerHarness harness;

    setUp(() {
      FlutterSecureStorage.setMockInitialValues(
        <String, String>{'spotify_client_id': 'test-client-id'},
      );
      registerAppControllerFallbacks();
      harness = AppControllerHarness()..notificationAccess = true;
      when(() => harness.platform.undoLike(any()))
          .thenAnswer((_) async => UndoTapResult.undo);
    });

    void lastLikeUndoableFor(Duration left) {
      harness.undoWindow = UndoWindow(
        pressId: 'press-1',
        closesAt: DateTime.now().add(left),
      );
    }

    testWidgets('is not there while no like can be undone', (tester) async {
      await tester.pumpWidget(harness.host(const MainScreen()));
      await tester.pumpAndSettle();

      expect(find.text('Undo last like'), findsNothing);
    });

    testWidgets('is there while the last like can be undone, and goes once '
        'the window closes', (tester) async {
      lastLikeUndoableFor(const Duration(seconds: 10));
      await tester.pumpWidget(harness.host(const MainScreen()));
      await tester.pumpAndSettle();

      expect(find.text('Undo last like'), findsOneWidget);

      // Still there a second before the window closes.
      await tester.pump(const Duration(seconds: 9));
      expect(find.text('Undo last like'), findsOneWidget);

      await tester.pump(const Duration(seconds: 2));
      expect(find.text('Undo last like'), findsNothing);
    });

    testWidgets('asks again on resume, so it does not outlive a window that '
        'closed while the phone slept', (tester) async {
      lastLikeUndoableFor(const Duration(seconds: 10));
      await tester.pumpWidget(harness.host(const MainScreen()));
      await tester.pumpAndSettle();
      expect(find.text('Undo last like'), findsOneWidget);

      // Timers stall while the phone sleeps; the journal has no window now.
      harness.undoWindow = null;
      for (final step in <AppLifecycleState>[
        AppLifecycleState.inactive,
        AppLifecycleState.hidden,
        AppLifecycleState.paused,
        AppLifecycleState.hidden,
        AppLifecycleState.inactive,
        AppLifecycleState.resumed,
      ]) {
        tester.binding.handleAppLifecycleStateChanged(step);
      }
      await tester.pumpAndSettle();

      expect(find.text('Undo last like'), findsNothing);
    });

    testWidgets('undoes that like when tapped, and goes', (tester) async {
      lastLikeUndoableFor(const Duration(seconds: 10));
      await tester.pumpWidget(harness.host(const MainScreen()));
      await tester.pumpAndSettle();

      await tester.tap(find.text('Undo last like'));
      await tester.pumpAndSettle();

      verify(() => harness.platform.undoLike('press-1')).called(1);
      expect(find.text('Undo last like'), findsNothing);
    });
  });

  testWidgets('asks to sign in again once the service ended the sign-in '
      '(#344), and leads there', (tester) async {
    FlutterSecureStorage.setMockInitialValues(
      <String, String>{'spotify_client_id': 'test-client-id'},
    );
    registerAppControllerFallbacks();
    final harness = AppControllerHarness()..notificationAccess = true;
    when(() => harness.spotify.getAuthState())
        .thenAnswer((_) async => const SpotifyAuthState.ended());
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          ...harness.overrides,
          appControllerProvider.overrideWith((ref) => harness.build()),
        ],
        child: MaterialApp(
          home: const MainScreen(),
          routes: <String, WidgetBuilder>{
            '/connected-services': (_) => const Text('connected services'),
          },
        ),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('Sign in again'));
    await tester.pumpAndSettle();

    expect(find.text('connected services'), findsOneWidget);
  });

  testWidgets('says nothing about signing in while signed out by choice',
      (tester) async {
    await tester.pumpWidget(hostScreen(const MainScreen()));
    await tester.pumpAndSettle();

    expect(find.text('Sign in again'), findsNothing);
  });

  testWidgets('says nothing about a queue while there is none', (tester) async {
    await tester.pumpWidget(hostScreen(const MainScreen()));
    await tester.pumpAndSettle();

    expect(find.textContaining('queued'), findsNothing);
  });

  testWidgets('promises an online retry for a queue on Spotify', (tester) async {
    await tester.pumpWidget(
      hostScreen(const MainScreen(), pendingLikes: 2),
    );
    await tester.pumpAndSettle();

    expect(
      find.text('2 like(s) queued — will retry when online'),
      findsOneWidget,
    );
  });

  testWidgets('points a queue at Spotify while YouTube Music is selected',
      (tester) async {
    await tester.pumpWidget(
      hostScreen(
        const MainScreen(),
        provider: MusicProvider.ytmusic,
        pendingLikes: 2,
      ),
    );
    await tester.pumpAndSettle();

    // YouTube Music never queues and never replays the queue, so promising a
    // retry "when online" here would be a retry that cannot happen.
    expect(find.textContaining('will retry when online'), findsNothing);
    expect(
      find.text(
        '2 Spotify like(s) queued — will retry when Spotify is selected',
      ),
      findsOneWidget,
    );
  });

  testWidgets('does not say ACTIVE while nothing can reach the trigger',
      (tester) async {
    await tester.pumpWidget(
      hostScreen(
        const MainScreen(),
        serviceEnabled: true,
        notificationAccess: false,
      ),
    );
    await tester.pumpAndSettle();

    // The service is running, but without notification access a pause-play
    // produces nothing at all — the silence #153 was filed about.
    expect(find.text('ACTIVE'), findsNothing);
    expect(find.text('NOT LISTENING'), findsOneWidget);
    expect(find.text('Notification access is off'), findsOneWidget);
    expect(find.text('Grant notification access'), findsOneWidget);
  });

  testWidgets('warns about the missing grant before the service is even on',
      (tester) async {
    await tester.pumpWidget(
      hostScreen(const MainScreen(), notificationAccess: false),
    );
    await tester.pumpAndSettle();

    expect(find.text('INACTIVE'), findsOneWidget);
    expect(find.text('Notification access is off'), findsOneWidget);
  });

  testWidgets('says ACTIVE, and warns about nothing, once the grant is there',
      (tester) async {
    await tester.pumpWidget(
      hostScreen(const MainScreen(), serviceEnabled: true),
    );
    await tester.pumpAndSettle();

    expect(find.text('ACTIVE'), findsOneWidget);
    expect(find.text('Notification access is off'), findsNothing);
  });
}
