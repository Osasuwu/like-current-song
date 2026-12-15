import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/domain/entities/rule_config.dart';
import 'package:like_spotify_mobile_app/domain/entities/spotify_feature.dart';
import 'package:like_spotify_mobile_app/presentation/state/app_controller.dart';
import 'package:mocktail/mocktail.dart';

import '../../helpers/app_controller_harness.dart';

/// Switching on a rule whose Spotify scope the sign-in was not granted (#322):
/// it waits, switched off, for a re-authorization, and stays off when the user
/// declines.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late AppControllerHarness harness;
  late AppController controller;
  late StreamController<Uri> links;

  final followOn = RuleConfig.defaults().copyWith(followArtistEnabled: true);
  final callback = Uri.parse('likespotify://auth-callback?code=abc&state=1');

  setUpAll(() {
    registerAppControllerFallbacks();
    registerFallbackValue(Uri());
  });
  setUp(silenceConnectivityChannel);
  tearDown(() async {
    controller.dispose();
    await links.close();
  });

  Future<void> start() async {
    harness = AppControllerHarness();
    links = StreamController<Uri>.broadcast();
    when(() => harness.appLinks.uriLinkStream).thenAnswer((_) => links.stream);
    when(() => harness.ytmusic.handleAuthCallback(any()))
        .thenAnswer((_) async => false);
    when(() => harness.spotify.requestGrant(any())).thenAnswer((_) async {});
    controller = harness.build();
    await pumpEventQueue();
    clearInteractions(harness.settings);
    clearInteractions(harness.platform);
  }

  void spotifyLacks(Set<SpotifyFeature> features) {
    when(() => harness.spotify.featuresAwaitingGrant(any()))
        .thenAnswer((_) async => features);
  }

  List<RuleConfig> savedRules() =>
      verify(() => harness.settings.saveRuleConfig(captureAny()))
          .captured
          .cast<RuleConfig>();

  test('a rule the sign-in already covers is saved on, with no sign-in',
      () async {
    await start();

    await controller.saveRuleConfig(followOn);

    expect(savedRules().single.followArtistEnabled, isTrue);
    verifyNever(() => harness.spotify.requestGrant(any()));
    expect(controller.state.lastError, isNull);
  });

  test('a rule waiting for its scope is saved off and asks Spotify for it',
      () async {
    await start();
    spotifyLacks({SpotifyFeature.followArtist});

    await controller.saveRuleConfig(followOn);

    expect(savedRules().single.followArtistEnabled, isFalse);
    // The native side must not follow anyone on a token that cannot.
    final native = verify(() => harness.platform.updateRuleConfig(captureAny()))
        .captured
        .single as RuleConfig;
    expect(native.followArtistEnabled, isFalse);
    final asked = verify(() => harness.spotify.requestGrant(captureAny()))
        .captured
        .single as RuleConfig;
    expect(asked.followArtistEnabled, isTrue);
    expect(controller.state.ruleConfig.followArtistEnabled, isFalse);
    expect(controller.state.lastError, contains('user-follow-modify'));
  });

  test('the grant coming back switches the rule on', () async {
    await start();
    spotifyLacks({SpotifyFeature.followArtist});
    await controller.saveRuleConfig(followOn);

    spotifyLacks(const <SpotifyFeature>{});
    when(() => harness.spotify.handleAuthCallback(any()))
        .thenAnswer((_) async => true);
    links.add(callback);
    await pumpEventQueue();

    final saved = savedRules();
    expect(saved, hasLength(2));
    expect(saved.last.followArtistEnabled, isTrue);
    expect(controller.state.ruleConfig.followArtistEnabled, isTrue);
    expect(controller.state.lastError, isNull);
  });

  test(
      'a rule saved while the grant is out is kept when the grant switches '
      'the waiting rule on', () async {
    await start();
    // Only a config that switches follow-artist on lacks a scope.
    when(() => harness.spotify.featuresAwaitingGrant(any())).thenAnswer(
      (invocation) async {
        final config = invocation.positionalArguments.first as RuleConfig;
        return config.followArtistEnabled
            ? {SpotifyFeature.followArtist}
            : const <SpotifyFeature>{};
      },
    );
    await controller.saveRuleConfig(followOn);
    // While Spotify's consent page is open, another setting is saved, from
    // the screen, which shows follow-artist off.
    final cooldownChanged = controller.state.ruleConfig.copyWith(
      likeCooldownMinutes: followOn.likeCooldownMinutes + 7,
    );
    await controller.saveRuleConfig(cooldownChanged);

    spotifyLacks(const <SpotifyFeature>{});
    when(() => harness.spotify.handleAuthCallback(any()))
        .thenAnswer((_) async => true);
    links.add(callback);
    await pumpEventQueue();

    final last = savedRules().last;
    expect(last.followArtistEnabled, isTrue);
    expect(last.likeCooldownMinutes, cooldownChanged.likeCooldownMinutes);
    expect(controller.state.ruleConfig.likeCooldownMinutes,
        cooldownChanged.likeCooldownMinutes);
    expect(controller.state.ruleConfig.followArtistEnabled, isTrue);
  });

  test('declining leaves the rule off and says why', () async {
    await start();
    spotifyLacks({SpotifyFeature.followArtist});
    await controller.saveRuleConfig(followOn);

    when(() => harness.spotify.handleAuthCallback(any())).thenThrow(
      Exception('Spotify sign-in was not completed (access_denied)'),
    );
    links.add(callback);
    await pumpEventQueue();

    expect(savedRules(), hasLength(1));
    expect(controller.state.ruleConfig.followArtistEnabled, isFalse);
    final error = controller.state.lastError!;
    expect(error, startsWith('Follow artist stays off'));
    expect(error, contains('user-follow-modify'));
    expect(error, contains('access_denied'));
  });

  test('a sign-in that comes back without the scope leaves the rule off',
      () async {
    await start();
    spotifyLacks({SpotifyFeature.followArtist});
    await controller.saveRuleConfig(followOn);

    when(() => harness.spotify.handleAuthCallback(any()))
        .thenAnswer((_) async => true);
    links.add(callback);
    await pumpEventQueue();

    expect(savedRules(), hasLength(1));
    expect(controller.state.ruleConfig.followArtistEnabled, isFalse);
    expect(controller.state.lastError, startsWith('Follow artist stays off'));
  });
}
