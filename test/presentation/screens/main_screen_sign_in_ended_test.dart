import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/domain/entities/spotify_auth_state.dart';
import 'package:like_spotify_mobile_app/presentation/screens/main_screen.dart';
import 'package:like_spotify_mobile_app/presentation/state/app_providers.dart';
import 'package:mocktail/mocktail.dart';

import '../../helpers/app_controller_harness.dart';
import '../../helpers/screen_harness.dart';

void main() {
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
}
