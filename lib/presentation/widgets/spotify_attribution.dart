import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/entities/music_provider.dart';
import '../state/app_providers.dart';
import 'open_external_url.dart';

/// Spotify's logo and a link to the track, shown wherever the app shows the
/// name of a Spotify track (#343, Spotify Developer Policy II.4).
///
/// The logo files are Spotify's own and come with their own terms, so they
/// are added by hand; `assets/spotify/README.md` says which ones. Until they
/// are there the word "Spotify" stands in.
class SpotifyAttribution extends ConsumerWidget {
  const SpotifyAttribution({super.key, required this.trackUrl});

  /// The track's page, [TrackInfo.trackUrl].
  final String trackUrl;

  // Spotify's design guidelines: the full logo at least 70 px wide (24 high
  // makes about 80), with half the icon's height kept clear around it.
  static const double _logoHeight = 24;
  static const double _clearZone = _logoHeight / 2;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // `musicAppInstalled` is about the picked service. With YouTube Music
    // picked, a like went to Spotify because Spotify was playing.
    final installed = ref.watch(
      appControllerProvider.select(
        (s) => s.musicProvider != MusicProvider.spotify || s.musicAppInstalled,
      ),
    );
    final theme = Theme.of(context);
    // The one-colour logos: the green one is only for black or white.
    final logo = theme.brightness == Brightness.dark
        ? 'assets/spotify/logo-white.png'
        : 'assets/spotify/logo-black.png';

    return Wrap(
      crossAxisAlignment: WrapCrossAlignment.center,
      children: <Widget>[
        Padding(
          padding: const EdgeInsets.all(_clearZone),
          child: Image.asset(
            logo,
            height: _logoHeight,
            semanticLabel: 'Spotify',
            errorBuilder: (context, error, stackTrace) =>
                Text('Spotify', style: theme.textTheme.titleSmall),
          ),
        ),
        TextButton(
          onPressed: () => openExternalUrl(context, trackUrl),
          // Two of the wordings Spotify's guidelines allow.
          child: Text(installed ? 'LISTEN ON SPOTIFY' : 'GET SPOTIFY FREE'),
        ),
      ],
    );
  }
}
