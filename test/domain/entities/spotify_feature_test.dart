import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/domain/entities/like_destination.dart';
import 'package:like_spotify_mobile_app/domain/entities/rule_config.dart';
import 'package:like_spotify_mobile_app/domain/entities/spotify_feature.dart';

/// Which Spotify scopes the Android half asks for, and when (#322).
void main() {
  // The scopes the like path calls, written out: the contract the issue sets.
  const likeScopes = <String>[
    'user-read-playback-state',
    'user-library-modify',
    'user-library-read',
  ];

  RuleConfig allOff() => RuleConfig.defaults();

  group('enabledBy', () {
    test('a fresh install switches on the like alone', () {
      expect(SpotifyFeature.enabledBy(allOff()), {SpotifyFeature.like});
    });

    test('follow-artist adds its feature', () {
      expect(
        SpotifyFeature.enabledBy(allOff().copyWith(followArtistEnabled: true)),
        {SpotifyFeature.like, SpotifyFeature.followArtist},
      );
    });

    test('each playlist action adds the playlist feature', () {
      final configs = <String, RuleConfig>{
        'like playlist': allOff().copyWith(
          likeDestination: LikeDestination.both,
          likePlaylistName: 'Trigger likes',
        ),
        'archive clean-up': allOff().copyWith(
          archiveRemoveEnabled: true,
          archivePlaylistName: 'Archive',
        ),
        'best playlist': allOff().copyWith(
          bestEnabled: true,
          bestPlaylistName: 'Best',
        ),
      };
      configs.forEach((name, config) {
        expect(
          SpotifyFeature.enabledBy(config),
          {SpotifyFeature.like, SpotifyFeature.playlists},
          reason: name,
        );
      });
    });

    test('a playlist action with no playlist name needs no playlist scope', () {
      // It does nothing when it runs, so asking for the scope would be asking
      // for more than the app uses.
      expect(
        SpotifyFeature.enabledBy(
          allOff().copyWith(archiveRemoveEnabled: true, bestEnabled: true),
        ),
        {SpotifyFeature.like},
      );
    });
  });

  group('scopesFor', () {
    test('every optional feature off asks only for the like scopes', () {
      expect(
        SpotifyFeature.scopesFor(SpotifyFeature.enabledBy(allOff())),
        likeScopes,
      );
    });

    test('follow-artist adds only the follow scope', () {
      expect(
        SpotifyFeature.scopesFor({SpotifyFeature.followArtist}),
        <String>[...likeScopes, 'user-follow-modify'],
      );
    });

    test('the playlist actions add only the playlist scopes', () {
      expect(
        SpotifyFeature.scopesFor({SpotifyFeature.playlists}),
        <String>[
          ...likeScopes,
          'playlist-read-private',
          'playlist-read-collaborative',
          'playlist-modify-private',
          'playlist-modify-public',
        ],
      );
    });
  });

  group('missingFrom', () {
    test('a sign-in from before #322 that never said is missing nothing', () {
      expect(
        SpotifyFeature.missingFrom(null, SpotifyFeature.values),
        isEmpty,
      );
    });

    test('the scope set every sign-in asked for before #322 covers all', () {
      // The literal the app sent until #322: a user signed in with it keeps
      // every feature without signing in again.
      final preIssue = SpotifyFeature.parseScopes(
        'user-library-modify user-library-read user-read-playback-state '
        'user-follow-modify playlist-read-private playlist-read-collaborative '
        'playlist-modify-private playlist-modify-public',
      );

      expect(
        SpotifyFeature.missingFrom(preIssue, SpotifyFeature.values),
        isEmpty,
      );
    });

    test('names the feature whose scope the sign-in lacks', () {
      expect(
        SpotifyFeature.missingFrom(
          likeScopes.toSet(),
          {SpotifyFeature.like, SpotifyFeature.followArtist},
        ),
        {SpotifyFeature.followArtist},
      );
    });

    test('one missing scope of several is enough to be missing', () {
      final granted = <String>{
        ...likeScopes,
        'playlist-read-private',
        'playlist-modify-private',
      };

      expect(
        SpotifyFeature.missingFrom(granted, {SpotifyFeature.playlists}),
        {SpotifyFeature.playlists},
      );
    });
  });

  group('switchOff', () {
    final everythingOn = RuleConfig.legacyDefaults().copyWith(
      likeDestination: LikeDestination.both,
      likePlaylistName: 'Trigger likes',
    );

    test('the playlist feature turns off every playlist action, and only them',
        () {
      final off = SpotifyFeature.switchOff(
        everythingOn,
        {SpotifyFeature.playlists},
      );

      expect(off.likeDestination, LikeDestination.native);
      expect(off.archiveRemoveEnabled, isFalse);
      expect(off.bestEnabled, isFalse);
      expect(off.followArtistEnabled, isTrue);
      // The names stay, so switching back on needs no retyping.
      expect(off.likePlaylistName, 'Trigger likes');
      expect(SpotifyFeature.enabledBy(off),
          {SpotifyFeature.like, SpotifyFeature.followArtist});
    });

    test('follow-artist turns off follow-artist, and only it', () {
      final off = SpotifyFeature.switchOff(
        everythingOn,
        {SpotifyFeature.followArtist},
      );

      expect(off.followArtistEnabled, isFalse);
      expect(off.likeDestination, LikeDestination.both);
      expect(off.archiveRemoveEnabled, isTrue);
      expect(off.bestEnabled, isTrue);
    });
  });

  group('switchOn', () {
    final wanted = RuleConfig.legacyDefaults().copyWith(
      likeDestination: LikeDestination.both,
      likePlaylistName: 'Trigger likes',
      followArtistEnabled: true,
    );
    final current = SpotifyFeature.switchOff(
      wanted,
      {SpotifyFeature.playlists, SpotifyFeature.followArtist},
    ).copyWith(likeCooldownMinutes: wanted.likeCooldownMinutes + 3);

    test('takes only the covered switches from the wanted rules', () {
      final on = SpotifyFeature.switchOn(
        current,
        {SpotifyFeature.followArtist},
        from: wanted,
      );

      expect(on.followArtistEnabled, isTrue);
      expect(on.likeDestination, LikeDestination.native);
      expect(on.archiveRemoveEnabled, isFalse);
      expect(on.likeCooldownMinutes, current.likeCooldownMinutes);
    });

    test('the playlist feature brings back every playlist switch', () {
      final on = SpotifyFeature.switchOn(
        current,
        {SpotifyFeature.playlists},
        from: wanted,
      );

      expect(on.likeDestination, LikeDestination.both);
      expect(on.likePlaylistName, 'Trigger likes');
      expect(on.archiveRemoveEnabled, wanted.archiveRemoveEnabled);
      expect(on.bestEnabled, wanted.bestEnabled);
      expect(on.followArtistEnabled, isFalse);
      expect(on.likeCooldownMinutes, current.likeCooldownMinutes);
    });
  });

  test('parseScopes reads Spotify\'s space-separated field', () {
    expect(
      SpotifyFeature.parseScopes('user-library-read  user-follow-modify '),
      {'user-library-read', 'user-follow-modify'},
    );
  });
}
