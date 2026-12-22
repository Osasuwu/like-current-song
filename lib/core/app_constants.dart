class AppConstants {
  static const spotifyAuthorizeUrl = 'https://accounts.spotify.com/authorize';
  static const spotifyTokenUrl = 'https://accounts.spotify.com/api/token';
  static const spotifyApiBase = 'https://api.spotify.com/v1';

  /// Where Spotify sends the OAuth callback. Not configurable: it is the
  /// intent filter the manifest declares (`likespotify://auth-callback`), so
  /// anything else would simply never reach the app. It is shown on
  /// *Connected services* because it has to be pasted into the Spotify
  /// dashboard.
  static const spotifyRedirectUri = 'likespotify://auth-callback';

  /// The action type of the background half's log line that Spotify ended the
  /// sign-in; `SpotifySignIn.ACTION_TYPE` in Kotlin.
  static const spotifySignInEndedAction = 'spotify_sign_in_ended';

  /// The end-user terms (`docs/terms.html`), shown and accepted before the
  /// first Spotify sign-in (#324, Spotify Developer Terms V.11).
  static const termsUrl =
      'https://osasuwu.github.io/like-current-song/terms.html';

  /// The terms version this build asks the user to accept. It is the
  /// `terms-version` meta of `docs/terms.html`, and the desktop's
  /// `TERMS_VERSION`; `tests/test_terms_version_parity.py` keeps the three
  /// equal. A stored acceptance of any other version asks again.
  static const termsVersion = '2026-12-14';

  static const defaultPattern = 'pause,play';
  static const defaultWindowMs = 1000;

  /// The longest trigger window allowed (#248). Past it, an automatic pause
  /// and the resume that follows it seconds later read as the user's
  /// `pause, play`. 2000 ms, not 1500 (#299): a Bluetooth headset puts a
  /// quick pause and play further apart than two taps on the screen. The
  /// Kotlin detector holds the same cap as `MAX_WINDOW_MS`.
  static const maxWindowMs = 2000;
  static const defaultDebounceMs = 650;
  static const defaultFeedbackVolume = 100;
  /// Playlist names the extra actions used out of the box up to v1.0.3.
  /// Fresh installs start with empty names; these are kept only so older
  /// installs upgrade without a behaviour change (see RuleConfig.legacyDefaults).
  static const legacyArchivePlaylistName = 'Discover Weekly Archive';
  static const legacyBestPlaylistName = 'Botbotb(Best of the best of the best)';
  static const defaultBestThreshold = 3;
  static const defaultFollowArtistThreshold = 5;
  static const defaultLikeCooldownMinutes = 10;

  static const serviceMethodChannel = 'like_spotify_mobile_app/service';
  static const serviceEventChannel = 'like_spotify_mobile_app/events';
}
