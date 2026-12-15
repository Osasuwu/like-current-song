import 'like_destination.dart';
import 'rule_config.dart';

/// What the app does on Spotify, grouped by the OAuth scopes each part needs
/// (#322: Spotify Developer Terms V.3 and Policy I.1.1 allow asking only for
/// what the app needs to run).
///
/// The one list of Spotify scopes on the Android half. The Kotlin side never
/// signs in; it uses the token this side obtained. A sign-in asks for
/// [scopesFor] the features the rules switch on, and switching a feature on
/// later signs in again for what it adds.
enum SpotifyFeature {
  /// The like itself, always on.
  like(
    label: 'Liking',
    scopes: <String>[
      // GET /me/player/currently-playing: which song to like.
      'user-read-playback-state',
      // PUT /me/library (legacy PUT /me/tracks): the like; DELETE for undo.
      'user-library-modify',
      // GET /me/library/contains (legacy /me/tracks/contains): whether the
      // song was saved before the like, so an undo keeps a save the user made.
      'user-library-read',
    ],
  ),

  /// The like playlist, archive clean-up and the best playlist.
  playlists(
    label: 'Playlist actions',
    scopes: <String>[
      // GET /me/playlists (the playlist is found by name) and
      // GET /playlists/{id}/tracks on a private playlist.
      'playlist-read-private',
      // GET /me/playlists listing collaborative playlists too.
      'playlist-read-collaborative',
      // POST /users/{id}/playlists (created private) and POST/DELETE
      // /playlists/{id}/tracks on a private playlist.
      'playlist-modify-private',
      // POST/DELETE /playlists/{id}/tracks on a public playlist.
      'playlist-modify-public',
    ],
  ),

  /// Auto-follow an artist past the threshold.
  followArtist(
    label: 'Follow artist',
    scopes: <String>[
      // PUT /me/library with an artist URI (legacy PUT /me/following); DELETE
      // for undo.
      'user-follow-modify',
    ],
  );

  const SpotifyFeature({required this.label, required this.scopes});

  /// What the user calls it, for messages.
  final String label;

  /// The scopes this feature's API calls need, beyond nothing.
  final List<String> scopes;

  /// The features [config] switches on, [like] always among them.
  ///
  /// Mirrors what actually runs: a playlist action with no playlist name does
  /// nothing, so it needs no playlist scope either.
  static Set<SpotifyFeature> enabledBy(RuleConfig config) {
    final usesPlaylists = LikeDestination.resolve(
          config.likeDestination,
          config.likePlaylistName,
        ).addsToPlaylist ||
        (config.archiveRemoveEnabled &&
            config.archivePlaylistName.trim().isNotEmpty) ||
        (config.bestEnabled && config.bestPlaylistName.trim().isNotEmpty);
    return <SpotifyFeature>{
      like,
      if (usesPlaylists) playlists,
      if (config.followArtistEnabled) followArtist,
    };
  }

  /// [config] with every switch that [features] covers turned off. [like]
  /// cannot be turned off and is ignored.
  static RuleConfig switchOff(RuleConfig config, Set<SpotifyFeature> features) {
    var result = config;
    if (features.contains(playlists)) {
      result = result.copyWith(
        likeDestination: LikeDestination.native,
        archiveRemoveEnabled: false,
        bestEnabled: false,
      );
    }
    if (features.contains(followArtist)) {
      result = result.copyWith(followArtistEnabled: false);
    }
    return result;
  }

  /// [config] with every switch that [features] covers taken from [from],
  /// the rest left as [config] has them. The counterpart of [switchOff]: it
  /// switches back on what waited for a grant without undoing anything saved
  /// since. [like] has no switch and is ignored.
  static RuleConfig switchOn(
    RuleConfig config,
    Set<SpotifyFeature> features, {
    required RuleConfig from,
  }) {
    var result = config;
    if (features.contains(playlists)) {
      result = result.copyWith(
        likeDestination: from.likeDestination,
        likePlaylistName: from.likePlaylistName,
        archiveRemoveEnabled: from.archiveRemoveEnabled,
        archivePlaylistName: from.archivePlaylistName,
        bestEnabled: from.bestEnabled,
        bestPlaylistName: from.bestPlaylistName,
      );
    }
    if (features.contains(followArtist)) {
      result = result.copyWith(followArtistEnabled: from.followArtistEnabled);
    }
    return result;
  }

  /// The scopes to ask for: [like]'s and those of [features], once each, in
  /// declaration order.
  static List<String> scopesFor(Iterable<SpotifyFeature> features) {
    final wanted = <SpotifyFeature>{like, ...features};
    return <String>[
      for (final feature in values)
        if (wanted.contains(feature)) ...feature.scopes,
    ];
  }

  /// Reads the space-separated `scope` field of Spotify's token response.
  static Set<String> parseScopes(String scope) =>
      scope.split(' ').where((s) => s.isNotEmpty).toSet();

  /// Of [features], those whose scopes [granted] lacks.
  ///
  /// A null [granted] is a sign-in from before #322 that has not been
  /// refreshed since. Those sign-ins asked for every scope, so nothing is
  /// missing and nobody is sent to sign in again.
  static Set<SpotifyFeature> missingFrom(
    Set<String>? granted,
    Iterable<SpotifyFeature> features,
  ) {
    if (granted == null) return const <SpotifyFeature>{};
    return <SpotifyFeature>{
      for (final feature in features)
        if (!feature.scopes.every(granted.contains)) feature,
    };
  }
}
