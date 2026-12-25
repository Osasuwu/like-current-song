# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Releases from v1.1.0 on carry a signed Android APK. It ships with no
credentials of its own: you paste your Spotify Client ID into the app after
installing (see [README](README.md)). Releases after v1.2.0 also carry a
standalone Windows exe for the desktop half, likewise without credentials:
you sign in from its Settings window.

## [Unreleased]

### Added

- **Desktop: a second built-in pre-like rule, `min_duration`, skips likes on
  tracks shorter than a configurable length (30 seconds by default) (#73).**
  It keys on the track's duration rather than like history, so an accidental
  press on an interlude, jingle or skit is not counted. Off by default; turn
  it on in `~/.like_spotify/config.json` with
  `"actions": {"min_duration": {"enabled": true, "min_seconds": 30}}`.
  Providers that report no track duration (YouTube Music) are left alone.

## [1.7.0] - 2026-12-22

What Spotify's Developer Terms ask of every app from 2027-01-07: counts that
expire, a disconnect that deletes your Spotify data, fewer permissions at
sign-in, and terms you accept before it.

### Added

- **Android and desktop: a Spotify track's name now comes with Spotify's mark
  and a link to the track (#343).** Spotify's Developer Policy asks this of
  every app that shows its content (II.4). On Android the last-like card and
  the lines of *Logs / debug* that name a track show the Spotify logo and
  *Listen on Spotify* (*Get Spotify free* where its app is not installed). On
  Windows, clicking the notification after a like, a discard or an undo opens
  the track; `like-once` and `discard-once` print the address. YouTube Music
  is unchanged. Log lines from before this update carry no link.
- **Android and desktop: you accept the Terms of Service before signing in
  to Spotify (#324).** Spotify's developer terms require every app on its
  platform to have its users accept an end-user agreement with a few terms
  of Spotify's own, including Spotify's right to enforce it directly. The
  [Terms of Service](https://osasuwu.github.io/like-current-song/terms.html)
  now carry those terms and a version. On Android, *Connected services*
  shows the terms and an acceptance box, and *Connect Spotify* stays off
  until it is ticked. On desktop, `--setup` asks before it opens the
  browser, and the Settings window has the same box next to the Spotify
  client ID. The app remembers which version you accepted and asks again
  at your next Spotify sign-in after the terms change. If you are already
  signed in, nothing changes until you next sign in to Spotify; switching
  on a feature that needs a new Spotify permission (#322) is such a
  sign-in, and the feature stays off until the terms are accepted.

### Changed

- Windows: a notification longer than Windows allows is cut to fit. It used not
  to appear at all.
- Desktop: like counts in the Google Sheet now expire 180 days after a
  track's last like (an artist's tracks: 180 days after each was recorded).
  An expired row keeps only its date; the track's next like starts its count
  again at 1. Required by the Spotify Developer Terms in force from
  2027-01-07 (#321).
- Android: the phone clears the same expired rows from the Google Sheet,
  both when it counts a like in the background and from the app, so a
  phone-only setup forgets them too, with no desktop running. A row the app
  remembered from an earlier read is read again before it is counted on
  (#327). The privacy policy now states the 180-day lifetime of the
  sheet's rows.
- Android: the phone's own like counters (track and artist counts, the last
  time each track was liked, the tracks seen per artist) now drop every
  entry 180 days after the last like that touched it, at the next app start
  or like. Counts kept by an older version, which carry no date, start their
  180 days at the first run after the update (a track's count starts from
  its last like, where the phone knows it). Which artists were auto-followed
  and which tracks were promoted is kept, so an artist you unfollowed is not
  followed again (#328).
- Android: disconnecting Spotify now deletes your Spotify data, as the
  Spotify Developer Terms in force from 2027-01-07 require within 5 days
  (V.8) (#323). On the phone it goes at once: tokens, user id, like counters,
  the artist-track set, followed-artist and promoted-track records, the undo
  journal, cached playlist ids, queued Spotify likes and the in-app log.
  YouTube Music's records stay. Your rows on the shared counter sheet (both
  tabs) are cleared to their date as soon as the sheet answers; until then
  Connected services shows the deletion as pending, and it is retried at
  least daily. The rows are cleared on the sheet that was set up when you
  disconnected, even if you change or remove it in the settings afterwards; a
  sheet since deleted took the rows with it, and with no sheet set up there is
  nothing to clear. A queued background Spotify like is cancelled, and one
  already running writes nothing more on the phone; anything it wrote to the
  sheet is cleared as well.
- Desktop: the same disconnect, as a *Disconnect and delete data…* button
  under Spotify in the Settings window and as
  `like-current-song disconnect-spotify` (#323). It deletes the Spotify
  tokens, the like-cooldown record, the Spotify entries of the
  followed-artist and promoted-track records and the log in
  `~/.like_spotify/`, and clears your rows on both counter-sheet tabs. A
  sheet that cannot be reached leaves the deletion pending: the window says
  so, and the tray retries it at start and every hour. A running tray stops
  using the deleted tokens and restarts without them, once a like still
  running has finished; what that like wrote is deleted too, and a token
  refresh under way does not write the tokens back. The rows are cleared on
  the sheet set up at the disconnect, even if it is changed afterwards; a
  sheet since deleted needs nothing more.
- Android: a like, undo or sign-in refresh still running in the app when
  you disconnect Spotify writes nothing back afterwards: no tokens, user id,
  counters, queued likes or log lines, and no tokens handed to the
  background half (#340). It writes no new row to the counter sheet either,
  and a row it sent just before the disconnect is cleared once it has
  landed, also when the app is closed before the write finished (the next
  start catches up). This closes the window #323 left on the in-app path.
  `docs/reference/disconnect-audit.md` lists every path that writes Spotify
  data and how each handles a disconnect.
- Desktop: the same holds after a quick reconnect. A disconnect and a new
  sign-in within the tray's half-minute check are noticed, so work from the
  old session drops its tokens instead of writing over the new ones, and the
  tray cleans up and restarts. Work still running after the tray's 60 s
  wait is cleaned up again when the tray exits, and on Windows a token file
  the tray holds open for a moment no longer has to be deleted by hand
  (#340).
- **Android: Spotify is asked only for the permissions the switched-on features
  use (#322).** A fresh sign-in with every extra action off asks for what
  liking needs (`user-read-playback-state`, `user-library-modify`,
  `user-library-read`). Switching on the like playlist, archive clean-up, the
  best playlist or follow-artist opens Spotify's consent page for the
  permission that feature adds; declining leaves it off and says why. A
  sign-in from an earlier version keeps working with no new sign-in.
  `docs/privacy.html` lists which permission each feature uses.
- **Desktop: Spotify is asked only for the permissions the switched-on
  features use (#322).** A sign-in with every extra action off asks for what
  liking needs. Saving the like playlist, archive clean-up, the best playlist
  or follow-artist on in the Settings window, or switching one on in
  `--setup`, opens Spotify's consent page for the permissions it adds
  (`playlist-*`, or `user-follow-modify` and `user-follow-read`). The feature
  stays off until Spotify grants them, and declining leaves it off and says
  why. The granted set is kept in `spotify_token.json`; a sign-in from an
  earlier version keeps working with no new sign-in.
- The privacy policy has a section on cookies (there are none), and the README
  and the home page link the policy and the terms before the install steps, as
  the Spotify Developer Terms ask (V.12).

### Fixed

- **Android and desktop: when Spotify ends your sign-in, the app says so and
  asks you to sign in again (#344).** Since July 2026 Spotify ends every
  sign-in six months after it was made. Android went on showing "Spotify
  connected: Yes" while every like failed as "no currently playing track", and
  the desktop showed the token server's raw error. Now the main screen,
  *Connected services* and the listener's notification on Android, and the
  tray notification and the Settings window on desktop, say what happened and
  how to sign in again. Your like counts are kept: only a disconnect deletes
  them. A token another part of the app has just renewed is no longer taken
  for an ended sign-in.

## [1.6.0] - 2026-12-03

Desktop hotkeys that no longer go dead after hours of running, a Restart
item in the tray, and an Android listener that comes back by itself after an
app update.

### Added

- **Desktop (Windows): a Restart item in the tray menu (#309).** Until now
  the only way to get a misbehaving tray back was Quit, then finding the
  app again in the Start menu.

### Fixed

- **Desktop (Windows): the hotkeys no longer go dead after hours of running
  (#309).** They used to reach the app through a low-level keyboard hook,
  which Windows silently removes when the app answers a key press too
  slowly. The tray kept running, but no hotkey did anything until you quit
  and restarted it. The hotkeys are now registered with Windows directly
  (`RegisterHotKey`), which Windows never drops. Settings now refuses a
  combo Windows can't register, such as two plain keys (`ctrl+a+b`). A combo
  another program already holds is reported when the tray starts or applies
  new settings.
- **Android: the listener comes back by itself after an app update (#304).**
  Installing a new version over an old one stopped the background listener,
  and nothing started it again until a reboot or until you turned it off and
  on. The home screen meanwhile still showed it as on. Now an update restarts
  a listener that was on, opening the app restarts one that isn't running,
  and the home screen shows the listener as on only when it's actually
  running, or just got started.

## [1.5.1] - 2026-11-06

The Android trigger window can go up to 2000 ms again, for Bluetooth
headsets whose pause and play land further apart than 1.5 s.

### Changed

- **Android: the trigger window's cap is 2000 ms, up from 1500 (#299).**
  Over Bluetooth, the headset and the player add enough delay that a quick
  pause and play can land about 1.6 s apart, past the 1500 ms cap that came
  with #248, so the pair never matched. *Window (ms)* under *Trigger
  configuration* now accepts up to 2000 ms. The default stays 1000 ms, and the
  check that drops a match when another app's player started around the pause
  now looks back across the wider window too. If you had raised the window
  before 1.4.0, the stored value is honoured again up to 2000 ms.

## [1.5.0] - 2026-11-05

A second way to like on Android: an opt-in triple tap on the earbuds (the
"previous track" gesture) likes the current track, with a one-time setup
step. Also fixed: a headset press right after a feedback tone no longer
vanishes.

### Added

- **Android: like on the earbuds' triple tap (#158).** Opt-in, under
  *Trigger configuration*: with it on, the "previous" your earbuds send on a triple
  tap likes the current track instead of skipping back, and a second triple tap
  within 10 seconds undoes the like, as a repeated trigger does. The press never
  reaches the player. It needs a permission no app can grant itself, so there is
  a one-time setup step: with the phone connected to a computer over USB
  debugging, run
  `adb shell pm grant com.osasuwu.like_spotify android.permission.SET_MEDIA_KEY_LISTENER`
  (any Shizuku-based shell app on the phone can run the same command). The
  grant survives app updates. It also needs notification access, which the app
  already asks for. The settings line says what is still missing, including when
  another app already holds the media-key listener. Caveats: it works only if
  your earbuds send "previous" on a triple tap (some give that gesture to the
  voice assistant); a "previous" from any Bluetooth audio device, such as a car
  or a speaker, counts too; and a "previous" while something other than the
  music app plays (a podcast, a video) or with no Bluetooth output connected
  still skips back.

### Fixed

- **Android: a headset press right after a feedback tone no longer vanishes
  (#300).** The service held a MediaSession of its own, and Android hands the
  media button to the most recently started playback whose owner has a session —
  for about half a second after every like, undo or error tone that was this
  app, not the player. A press in that window went to the app's empty session
  and reached nobody, and over Bluetooth the headset was re-addressed to that
  session and back on every tone. The app now owns no MediaSession, so the
  button stays with the player; `MediaButtonReceiver` and the `androidx.media`
  dependency, dead without the session, are gone.

## [1.4.0] - 2026-10-29

Undo, on the phone and on the desktop: within 10 seconds of a like, repeat the
trigger, press Undo in the app or the notification, or use the desktop undo
hotkey or tray item, and the like is taken back along with what it set off
(like playlist, best promotion, archive, auto-follow, counters). On Android this
works for Spotify and YouTube Music alike. The phone and the desktop now play
the same feedback tones.

### Added

- **Desktop: an undo hotkey and an "Undo last like" tray item (#270).**
  For 10 seconds after a like, `Ctrl+Shift+Alt+Z` or the tray item takes the
  press back: the like is removed (Spotify or YouTube Music), the track comes
  off the like playlist and the best playlist if the press put it there, goes
  back in the archive playlist if the press took it out, artists the press
  followed are unfollowed, the Google Sheets counter loses the one the press
  added, and the like cooldown forgets the press. The counter is left as it is,
  and the undo says so, when another device has changed it since or when the
  press added the track's row and a newer row is now below it. A track you had already liked, or
  an artist you already followed, stays. Undo reverses only that press and
  only once; outside the window the tray item is greyed out and the hotkey
  changes nothing and says there is nothing to undo. The undo tone plays when it worked; the error tone and a
  notification naming the step that failed play when it did not. Set the
  hotkey in the settings window or `--setup` (`trigger.undo_hotkey`); a combo
  the like or remove hotkey already uses is refused. Copies put back in the
  archive go to its end. A remove press closes the window, so an undo never
  puts back what it just removed.
- **Desktop: the undo also takes the track back off the artist's tally
  (#283).** If the undone like counted a new track for an artist, the undo
  takes it off that artist's tally on the shared counter sheet, so the tally
  reads what it read before, and liking a track that was already counted no
  longer follows the artist one track early. A like of a track that was
  already counted leaves the tally alone. Tracks the phone or another computer
  counted in the meantime stay counted. The cleared sheet row can stay behind
  as an empty row.
- **Android: an Undo button on the main screen, and undo with the app open
  (#268).** A trigger like made while the app is open now goes the same way as
  one made in the background, so repeating the trigger within 10 seconds undoes
  it too. While the last Spotify like can be undone, the main screen shows an
  "Undo last like" button under "Like current track now"; tapping it does
  exactly what repeating the trigger does, tone and vibration included. A like
  made in the background can be undone from the button once you open the app,
  while its 10 seconds last. The button goes as soon as the like is undone in
  any way, and when the 10 seconds are up. A trigger like made with the app
  open no longer fills the result card on the main screen; the Logs screen
  still shows it. With no network, a trigger made with the app open no longer
  plays the failure tone at once: like one made in the background, it waits
  for the network and then likes the track playing at that moment.
- **Android: an Undo action in the listener notification (#269).** For the
  10 seconds a background Spotify like can be undone, the notification shows
  an Undo button after Stop (and Grant access, when it is there). Tapping it
  does exactly what repeating the trigger does, tone included. The button goes
  away by itself when the 10 seconds are up, and as soon as the like is undone
  in any way.
- **Android: undo a like by repeating the trigger within 10 seconds (#267).**
  When the phone likes a Spotify track in the background, the same media-button
  pattern again within 10 seconds of the like takes it back: the track is
  unsaved, taken off the like playlist if the like put it there, and put back
  in the archive playlist if the like took it out. A track you had already
  saved stays saved. The undo tone plays when it worked; the error tone plays
  when a step failed, and the Logs screen names the step. A repeat while the
  like is still running waits for it and then undoes it, the pattern after an
  undo likes again, and a repeat vetoed because another app started playing
  does nothing. Not yet covered: likes made with the app's "Like current track
  now" button. Copies put back in the archive go to its end.
- **Android: the undo also takes back the like counter (#272).** Undoing a
  background Spotify like now lowers the track's like count by the one the like
  added, on the counter the like went to: the shared Google Sheet, or this
  phone's own count when the Sheet could not be reached. The count never drops
  below zero. If the counter cannot be lowered, the rest of the undo still
  happens, the error tone plays and the Logs screen names the counter. Two
  devices changing the same Sheet count at the same moment can still lose one
  of the changes.
- **Android: the undo also takes back a best promotion and an auto-follow (#273).**
  If the undone like promoted the track to the best playlist, the undo takes it
  off again, and the next like that reaches the threshold promotes it again. If
  the like counted a new track for an artist, the undo takes that track back off
  the artist's tally, on the phone and on the shared counter sheet, so the tally
  reads what it read before. If the like followed the artist, the undo unfollows
  them; an artist you already followed stays followed. A like that changed none
  of these leaves them alone. When one of these steps fails the rest still go
  back, the error tone plays, and the Logs screen names the step. The cleared
  sheet row can stay behind as an empty row, and a desktop that is already running
  keeps its own count of the artist's tracks until it restarts.
- **Android: undo now covers YouTube Music (#274).** A YouTube Music like made
  by the trigger can be undone the same ways as a Spotify one: repeating the
  trigger within 10 seconds, the notification's Undo button, or the main
  screen's "Undo last like" button. A rating the like set in the YouTube Music
  app is taken back there, and only while the song is still playing; otherwise
  that step fails and the Logs screen names it. A rating set through the
  YouTube Data API goes back to what the video had before, a dislike included.
  A dislike the like replaced in the YouTube Music app is not put back. The
  undo takes off the like playlist only the copy the like added, puts the song
  back in the archive playlist, lowers the like counter, and forgets the like
  cooldown. A song you had already liked keeps its like. A best promotion or an
  auto-follow is taken back only if this like made it. A repeat while the like
  is still running waits for it and then undoes it once. When one step fails
  the rest still go back, the error tone plays, and the Logs screen names the
  step. An undo still waiting for its like is lost if the app's process dies
  before it runs.
- **Android: the undo also takes back the artist like count (#281, #289).**
  Undoing a Spotify or YouTube Music like lowers the like count of each artist
  the like counted, the per-artist count the Stats screen shows, so it reads
  what it read before the press. It never goes below zero. A like that did not
  raise it leaves it alone: on YouTube Music the count rises only with
  follow-artist on, on Spotify it rises with every like. When it cannot be
  lowered the rest of the undo still goes back, the error tone plays, and the
  Logs screen names the "artist like counter".
- **Desktop: extensions are discovered from their `manifest.json` (#144).** A
  new folder under `like_spotify/extensions/` with a valid manifest is loaded
  at startup by the Windows host and the CLI stub, with no edit to the host
  code. A music provider or counter backend is selected by name in
  `config.json`, and an extra action runs unless its block sets
  `"enabled": false`. A broken manifest skips that one folder with a one-line
  note. An unmet requirement is named but does not stop the extension.
  `like-current-song --config` now lists every extension with its stage, and
  the Settings window keeps a discovered provider or backend when it saves.
  The desktop package now depends on `packaging`.

### Changed

- **The phone and the desktop now play the same feedback tones (#266).** The
  phone used the system beeps: one short high beep for a like and a three-note
  chord for an error. It now plays the desktop's tones. A like is a rising pair
  of notes and an error is a low double buzz. The vibrations stay the same.
  Both platforms also get an undo tone, the like's pair falling, and on the
  phone a long-then-short vibration with it. The phone's undo gesture plays
  it (#267); the desktop's is #270.

### Fixed

- **CI: the code-review gate no longer fails open on expiry or long listings
  (#231, #237).** Review evidence expires after 90 days with no event on the PR,
  so a green `verify-verdict` stayed green over evidence that was gone; a daily
  run now re-decides every open PR, turning it red as `evidence-expired` within
  a day. The verdict also read only the first pages of its run and check-run
  listings and decided on that part; a listing that reaches its cap is now red
  as `listing-truncated`, and a PR's dispatched reviews are found however many
  other PRs dispatched before it. See CONTRIBUTING.md, "Code review gate".
- **Android: without a counter sheet, follow-artist counts distinct tracks,
  not likes (#243).** The fallback kept on the phone counted every like, so
  liking one track N times followed its artist. It now counts each track once
  per artist, on Spotify and YouTube Music, both in the app and from media
  buttons; with a sheet nothing changes. The Stats screen still shows likes
  per artist. After the update the count starts from zero, because the old
  tallies cannot say which tracks they were: no one is followed for likes made
  before it, and an artist not yet followed needs N distinct tracks liked from
  then on.

## [1.3.1] - 2026-10-16

Android: other apps' audio interruptions no longer like your track, and a
like from inside the app reaches the best playlist even when the count jumps
past the threshold. Desktop and Windows exe: follow-artist and the best
playlist fire at or past their threshold instead of only exactly on it, and
each remembers what it already did.

### Changed

- **CI: the code-review gate now decides from evidence (#226).** The review
  workflow uploads a `review-evidence` artifact and a base-pinned
  `code-gate-verdict.yml` posts `verify-verdict` from it, so a PR can no longer
  change the rule that judges it, and a review that never ran is red instead of
  silently passing. Docs-only PRs skip the review; fork and Dependabot PRs need
  a maintainer to dispatch it. Dependabot now opens one grouped PR per
  ecosystem per month. See CONTRIBUTING.md, "Code review gate".

### Fixed

- **Desktop: follow-artist follows once the count is at or past the threshold
  (#244).** It fired only when an artist's distinct-track count equalled the
  threshold exactly, so an artist whose count landed past it (tracks recorded
  from the phone, a lowered threshold, a row pasted into `ArtistTracks`) was
  never followed. Android made the same change in #197. The desktop now
  remembers whom it followed in `~/.like_spotify/followed_artists.json`, so
  later likes don't follow again, and a follow that failed is retried on the
  next like. On the first like after updating, an artist already past your
  threshold is followed once — including one you unfollowed after an earlier
  auto-follow.
- **Android: no more likes from another app interrupting the music (#248).**
  A notification sound, voice message or navigation prompt pauses the music and
  resumes it, which used to read as your `pause, play`. Now only a real pause
  counts (a player stopping or going idle does not), the trigger window is
  capped at 1500 ms (the settings screen refuses more, and a longer stored value
  is held to it), and on Android 8+ a match is dropped when another app's
  player started around the pause. The Logs screen says so ("Trigger vetoed").
  No new permission. The headset button and the notification shade's
  play/pause still trigger.
- **Best playlist: a track is promoted once its count is at or past the
  threshold (#245).** The desktop, the Android Spotify path and the Android
  YouTube Music path promoted only on the like that landed exactly on the
  threshold, so a track whose count jumped past it (a lowered threshold, likes
  counted on another device) never got in. Each now remembers which tracks it
  promoted (`~/.like_spotify/promoted_tracks.json` on the desktop, app storage
  on Android), so later likes don't add a track again, and an add that failed
  is retried on the next like. Before adding, it checks the playlist: a track
  already there is only remembered, never added a second time. After updating,
  the first like of a track already past your threshold makes that check once;
  a track you took out of the best playlist by hand is added back once.
- **Android: a like from inside the app promotes to the best playlist at or
  past the threshold (#253).** The in-app like button and the pending-like
  queue promoted only on the like that landed exactly on the threshold, so a
  track whose count jumped past it (a lowered threshold, likes counted on
  another device) never got in. The app now remembers which tracks it promoted,
  so later likes don't add a track again, and an add that failed is retried on
  the next like. Before adding, it checks the playlist: a track already there
  is only remembered, never added a second time. After updating, the first
  in-app like of a track already past your threshold makes that check once; a
  track you took out of the best playlist by hand is added back once.
- **CI: the code-review gate counts only review runs it can trust (#230,
  #240, #241).** A review run that also lists a PR into another base branch,
  or a dispatched review that did not run from `main`, no longer counts as
  evidence. A PR into a base other than `main` gets no `verify-verdict`, and
  two open PRs sharing one head commit are red with a reason. Licence files
  are cosmetic by exact name only, so a file such as `LICENSE.py` is reviewed.
  The review job installs bubblewrap, so the reviewer runs with its
  subprocess environment scrubbed instead of crashing.
- **CI: a blocking review stays red after its evidence is gone (#236).**
  Re-running a review deletes the earlier attempts' artifacts, and artifacts
  expire after 90 days, so a blocked commit could turn green on a later clean
  run. `verify-verdict` now records what it has read in its own check run, so a
  blocking result holds until a new commit. A review attempt whose evidence
  vanished before the gate read it is red as `evidence-unobserved`.

## [1.3.0] - 2026-09-29

The desktop half no longer needs Python: each release now carries a
standalone `LikeCurrentSong.exe` for Windows, without credentials, that you
set up from its Settings window. Pasting into that window works on any
keyboard layout now. The Android app is unchanged apart from its version
number.

### Added

- **Desktop: a standalone `LikeCurrentSong.exe` for Windows (#214).** No
  Python and no terminal: download it from the release, double-click, and the
  first launch opens the Settings window, where you pick the music service,
  sign in with your own Spotify or Google app, and save. The tray and hotkey
  start right after. Every extension and YouTube Music are inside. The exe
  ships with no credentials, and the build fails if a token, keystore,
  `.env`, or filled-in client secret ever ends up in it. It isn't code-signed,
  so SmartScreen asks once (**More info** → **Run anyway**); the release notes
  carry its SHA-256 to check the download against. `install.ps1` remains for
  people who want the pipx install.

### Changed

- **Desktop: a fresh install opens Settings straight away** instead of asking
  whether to. A lapsed sign-in on a configured install still asks first. In
  the exe, prompts no longer tell you to run `--setup` in a terminal, and
  `--setup` opens the Settings window, since there is no console to run the
  wizard in.
- **Desktop: moving the exe keeps autostart working.** If the autostart entry
  points at an exe that is no longer there, the next launch points it at the
  running one. An entry for a copy that still exists elsewhere is left alone.

### Fixed

- **Desktop: copy and paste work in the Settings window on any keyboard
  layout.** Tk matches Ctrl+V by the letter a key types, so with a Russian (or
  any non-Latin) layout active, Ctrl+V/C/X/A did nothing, and a client ID or
  secret couldn't be pasted in. The shortcuts now go by the physical key, and
  a right-click menu (Cut, Copy, Paste, Select all) is there as well.

## [1.2.0] - 2026-09-25

Where a like goes is now your choice — the service's own likes, a playlist of
yours, or both — on Android and on the desktop. The shared like counter moved
from Supabase to a Google Sheet you own, and can create that sheet for you.
Most of the rest is the app telling you what actually went wrong instead of
failing quietly, and a run of fixes for likes made with the app closed.
Follow-artist now counts across devices on Android too, and the app has a
logo of its own.

Development slows down after this release: the project does what it set out
to do. Bugs and requests filed as issues are still read and answered.

### Added

- **Android: follow-artist now counts through the shared sheet, like the
  desktop does.** The phone kept its own tally of artist likes, so an artist
  liked twice on the phone and once at the computer never reached a threshold
  of three anywhere, and a track liked twice counted twice. With a counter
  configured, both the app and the background service now record each
  (artist, track) pair on the sheet's `ArtistTracks` tab and follow on the
  number of distinct tracks liked on any device. A sheet created by the app
  already has the tab; one built by hand needs it added (see the README). If
  the sheet cannot be reached, the like falls back to the count on the device
  and the Logs screen says so.
- **Android: the Logs screen now shows what happened while the app was
  closed.** Background events — a like triggered with the app swiped out of
  recents, and every failure behind it — were broadcast to a receiver that
  only exists while the app is open, so they were thrown away unseen. That is
  precisely the case the background service exists for, which made it the one
  case you could not diagnose. Those events are now kept on the device and
  appear on the Logs screen the next time you open the app, with the time they
  actually happened rather than the time you opened it. Only events that found
  no open app are kept, so nothing is listed twice; the last 200 are held, and
  anything that looks like a credential is redacted before it is written.
- **Android: every log entry now says when it happened.** The Logs screen
  never showed a time, which was survivable while everything on it had just
  happened in front of you. Now that a line can be days old, each one carries
  its own clock time — plus the date once it is not from today.
- **Desktop: choose where a like goes.** A like used to mean exactly one
  thing — the music service's own like. It now has three settings: *Like on
  the music service* (the default, unchanged), *Add to a playlist* of your
  own, or *Both*. This matters most on YouTube Music, where the native like
  drops the song into the same bucket as every liked video, so a playlist is
  the only song-only list you can keep; on Spotify it is a way to collect
  likes somewhere other than Liked Songs. Pick it in `like-current-song
  --setup` (the new step 2) or in the settings window, under *Where a like
  goes*; in `config.json` it is `like.destination` (`native` / `playlist` /
  `both`) plus `like.playlist_name`. The playlist is created on first use if
  it doesn't exist. **An existing config keeps behaving exactly as it did** —
  no `like` block means the service's own like, as before. With *Both*, a
  like that lands in only one of the two places still counts and tells you
  which half failed, rather than reporting a failure you'd have to guess at.
  A playlist destination on a service that has no playlist API is refused when
  the config is read, with a message naming the service, instead of failing on
  every press.
- **Android: choose where a like goes.** A like always meant one thing — Liked
  Songs on Spotify, a thumbs-up on YouTube Music. *Trigger configuration* now
  opens with **Where likes go**, and it has three settings: *Liked songs* (the
  default, exactly what the app did before), *A playlist*, or *Both*. It matters most on YouTube Music, where a thumbs-up drops the song
  into the same bucket as every video you have ever liked, so a playlist is the
  only song-only list you can keep; on Spotify it is a way to collect likes
  somewhere other than Liked Songs. The playlist is matched **by name on
  whichever service played the song** — one name, so a phone that switches
  between Spotify and YouTube Music keeps filling the list it is on — and it is
  created on first use if it isn't there yet. The setting reaches the headphone
  trigger as well as the in-app button, so a like fired with the screen off
  lands in the same place. With *Both*, a like that only made it to one of the
  two still counts, and the Logs screen names the half that failed instead of
  reporting a failure you would have to guess at. On YouTube Music a playlist
  destination spends about 50 of the 10,000 daily API units per like, which the
  setting says on screen. **An existing install keeps behaving exactly as it
  did**: saved settings with no destination in them read back as the service's
  own likes.
- **The shared like counter can make its own spreadsheet.** Setting the counter
  up used to start with homework: open Google Sheets, make a file, name a tab
  `Likes`, type five column headers exactly right, add an `ArtistTracks` tab,
  then find the id in the URL — and getting a header wrong failed later, in a
  background job, as a like that quietly did not count. Now every entry point
  offers to do it for you. On Android it is a **Create a sheet for me** button in
  *Connected services* → *Shared like counter*, which shows the new sheet's id
  and a link to open it. On the desktop it is the `create` answer in
  `like-current-song --setup` (now the default, and asked *after* the Google
  sign-in rather than before it) and a **Create spreadsheet** button in the
  settings window. Both tabs and both header rows come out right by
  construction. **Pasting an id still works everywhere** — it is how a second
  device joins a count that already exists, and the setup wizard's third
  answer, `skip`, leaves the counter off entirely. No new Google permission is
  involved: the `spreadsheets` scope the counter already asks for is what
  allows it, and the app still cannot see any other file in your Drive.
  Whichever half you are on, once a spreadsheet is configured, asking again
  tells you so instead of quietly making a second one and splitting your counts
  across two files.

- **Desktop: the second hotkey now also tells the service “not this one”.**
  `Ctrl+Shift+Alt+Q` used to do exactly one thing — take the playing track back
  out of your archive playlist. It still does that, and in the same press it
  now sends the strongest negative signal your music service actually
  supports. On YouTube Music that is a real thumbs-down (`videos.rate` with
  `rating=dislike`), which also clears a like you had on the track. On Spotify
  there is nothing to send: **the Web API has no dislike endpoint at all**, and
  the “Hide this song” control in the official clients is not exposed to
  third-party apps — so there the press removes the track from your Liked
  Songs, which is the strongest honest negative available, and the feedback
  says which of the two happened. The two halves are independent: if the
  playlist removal fails the dislike still goes out, and the message names what
  actually happened (“Disliked and removed from Archive”, “Disliked — could
  not remove from Archive”, “Nothing changed”). Because a dislike needs no
  playlist, the hotkey now registers for a dislike-capable service even with
  **no archive playlist configured**; before, that combination left you with no
  second hotkey at all. **No new key combination was added.** The tray menu
  item, the startup balloon and the CLI all describe what one press will do on
  your setup; the CLI command is now `like-current-song discard-once`, and the
  old `remove-once` keeps working as an alias so existing AutoHotkey / Stream
  Deck bindings are unaffected.

- **Desktop: the discard hotkey now also empties your like destination.** If
  your likes go to a playlist of your own (`like.destination` = `playlist` or
  `both`, new above), changing your mind used to be half a job:
  `Ctrl+Shift+Alt+Q` disliked the track and took it out of your archive
  playlist, but left it sitting in the very playlist the like had just put it
  in, and the only way to take it out was to open your music service and do it
  by hand. The same press now removes it from that playlist too, as a third
  independent leg: any one of the three failing never costs the other two, and
  the notification names each one — *“Disliked, removed from Archive and
  removed from My Songs”*, or *“Disliked and removed from Archive — not
  removed from My Songs”* when only the last one failed. If your archive
  playlist and your like destination are **the same playlist**, the track is
  removed once and reported once, rather than twice. A `native` destination —
  the default, and what every config without a `like` block resolves to —
  changes nothing whatsoever, and because a destination playlist is by itself
  a reason for the hotkey to exist, it is now wired even on a service with no
  dislike and no archive playlist configured. **No new key combination, no new
  setting**: it follows the like destination you already chose.

### Fixed

- **Android: "Sign in to YouTube Music again" no longer appears when the
  problem is the client ID or secret (#204).** Google turns down a wrong,
  deleted or wrong-type OAuth client with the same flat "no" it uses for a
  sign-in that has genuinely expired, and the app treated both as expired —
  so it asked you to sign in again, the new sign-in went out with the same
  rejected client, and you were back where you started. That notification is
  now kept for the one case it fixes: a sign-in that really is gone (revoked,
  password changed, or the weekly expiry a Testing-mode consent screen
  imposes). A rejected client instead says so in the Logs screen, naming the
  code Google sent and pointing at the client ID and secret under *Connected
  services → YouTube Music setup*. The shared like counter has said this
  since the last release; YouTube Music now says it too, and both halves of
  the app draw the line in the same place.

- **Desktop: the shared counter sheet no longer grows a second row for a track
  instead of counting on the first (#202).** The desktop half carried the same
  fault the Android half was just fixed for, and one more besides. A tray icon
  left running holds a picture of the sheet from its first like of the session
  and never looked again, so a row your phone (or a second PC) added in the
  meantime was invisible and it added one of its own — splitting that track's
  count across two rows for good. A track the desktop believes is new is now
  looked up on the sheet again before any row is added, which costs one extra
  read on the first like of a track and nothing after it. Two likes pressed
  close enough together to overlap are counted one at a time, so they can no
  longer both find "no row yet". Sheets that already carry a duplicate now
  count on the **topmost** of the rows — the same one the phone picks, so the
  two halves stop drifting further apart — and say so once per track, naming
  the rows to add up; the spare row is never deleted for you. Finally, the
  desktop's own log now actually receives these messages: warnings from the
  counter and the like pipeline used to go nowhere at all when the tray was
  started at login, and now land in the same `startup.log` the tray's *Open
  log* opens.

- **Android: the shared counter sheet no longer grows a second row for a track
  instead of counting on the first.** The row *is* the counter, so once a
  track had two of them its count was split for good — every later like went
  to one row or the other, and the total you saw stayed permanently below the
  number of likes, with nothing saying so. Two ways in: two likes of the same
  track close enough together both found "no row yet" and both added one; and
  the app's in-memory picture of the sheet, once loaded, never learned about
  rows the background half had added since, so it added a row of its own on
  top. Likes are now counted one at a time, and a track the app believes is
  new is looked up on the sheet again before any row is added. Sheets that
  already carry a duplicate keep counting on the topmost of the two rows —
  the same one the background half picks, so the two stop drifting further
  apart — and the Logs screen now names the rows to merge, once per track.
  The spare row is never deleted for you; adding the two counts up and
  removing one row by hand restores the real total.

- **Android: a failed like now says which step failed.** Everything a
  background like does happens under one safety net, and that net filed every
  failure the same way: *Like failed*, under `like_track`, whatever had
  actually gone wrong. A Spotify token Spotify would not renew, a "what's
  playing" call that never came back, and a playlist the extra actions could
  not read were three different problems wearing one label, and the Logs
  screen — the only place you can see any of this — could not tell you which
  you had. Each step now names itself: the entry says *Like failed while
  refreshing the Spotify token*, or *while reading the current track*, and is
  filed under that step rather than under the like. Steps that run **after**
  the song is already liked say so too — *The track was liked, but running the
  extra actions failed* — instead of reporting a failed like you can see in
  Spotify was not one. For the same reason those steps now play the success
  tone rather than the failure buzz: the like did go through.

- **Android: the shared like counter now tells you why it could not count.**
  Every refusal from Google came out as "the counter is not signed in to
  Google. Sign in under Connected services", or on the Spotify path as nothing
  at all — the reason was written to a debug log that does not exist in a
  release build. The advice was wrong for most of the refusals, and following
  it could not help: if Google is rejecting your client ID or secret, signing
  in again uses the same rejected credentials. The counter now passes on what
  Google said. A sign-in you revoked still says to sign in again, because that
  is the one case where signing in again is the fix; a rejected client says so
  and points at the credentials fields; a refused scope, or a Google that
  could not be reached at all, each read as themselves. The like is counted on
  the device either way, as before.

- **Android: the shared like counter no longer hands out a dead Google token
  for ever.** A stored access token with no expiry recorded beside it was
  treated as one that never expires, so the background counter kept presenting
  a token that had died an hour after it was issued, and every like fell
  through to this device's own tally — with, until now, nothing said about it.
  A missing expiry now reads as *unknown, so renew it*, which is the reading
  that cannot silently rot. **This is a behaviour change, not only a wording
  one**: a counter sign-in in that state is renewed on its next like instead
  of being trusted indefinitely. Renewals now always record an expiry, falling
  back to Google's own hour when the reply leaves it out, so the new reading
  costs at most one renewal an hour rather than one per like.

- **Android: likes made in the app and likes made with the media button now
  count towards the same total.** The two halves of the app kept their own
  copies of every per-device counter, in two stores that never met, so anyone
  who used both input methods had each number split between them. The
  follow-artist rule was the worst off: it fires when an artist's count
  *equals* the threshold, and a count split across two stores could pass five
  without either half ever reaching it — the artist was then never followed at
  all, not merely followed late. The same split also meant the like cooldown
  did not apply between the two paths, so a track liked in the app could be
  liked again by a media button seconds later, and the promote-to-best
  fallback undercounted when no counter sheet was set up. There is now one
  store, shared by both halves; the counts you already had are added together
  on the first launch. Follow-artist also fires at or past its threshold
  rather than exactly on it, and remembers which artists it has followed so it
  still only fires once each. Counters kept in a Google Sheet were never
  affected and are unchanged.

- **Android: a like made with the media button now counts every artist on the
  track.** Only the first credited artist was counted, so a feature or a
  collaboration never moved the guest artist's total, while the same like made
  in the app moved both. The two paths now count alike, and match the desktop.

- **Android: turning on Automatic no longer looks like nothing happened below
  the switch.** Automatic is the absence of an explicit pick, but everything
  under it on *Connected services* — installed, connected, the account, the
  credentials fields, Connect and Disconnect — still belongs to the service you
  had picked before. With the pick no longer highlighted, those fields read as
  leftovers from the old selection, and it was easy to think the switch had not
  taken. That block is now headed with the service's own name, and under
  Automatic it says in one line why that service is the subject: it is the one
  a like falls back to when nothing is playing. The other service's
  credentials were also simply unreachable while Automatic was on, since
  reaching them meant picking it; there is now a *Set up …* button for each
  other service that does exactly that, and says up front that picking turns
  Automatic off.
- **The shared counter no longer writes some like counts as text.** Whether a
  count landed in your sheet as a number or as text depended on something you
  had no reason to think about: whether the app happened to be open when the
  like fired. Both halves write the same column, and the background one sent
  the number as a string, which Google Sheets stores as typed — so a column of
  counts came out half numbers, half text. The app read either without
  complaint, which is exactly why this went unnoticed: it only showed up in
  your own sheet, where `SUM` and sorting skip text cells and quietly give you
  a total that is too low. Counts now go out as numbers from both halves, and
  a text cell already on a sheet turns into a number the next time that track
  is liked.
- **A like stopped reaching a playlist you had deleted and recreated.** The
  app remembers a playlist's id under its name so it doesn't re-list every
  playlist you own on every like. Delete that playlist and the remembered id
  outlives it: Spotify answers `404` and the like goes nowhere, with nothing
  recovering — re-listing doesn't help, because a deleted playlist never
  comes back in the listing to overwrite the entry. With the app closed this
  lasted a full day, since the background half keeps the id on disk; with the
  app open it lasted until the next restart. Now a `404` drops the remembered
  id, resolves the name again — creating the playlist if it is really gone —
  and retries exactly once. A second failure is reported, not retried. The
  same happens on the archive and best-of legs and when removing a track,
  minus the retry, so the next like starts from a clean cache. The background
  log says `(after clearing a stale playlist id)` when a like was saved this
  way.
- **Android: a failed like with the app closed now says what failed.** When
  the app is swiped out of recents there is no window to show a log in, so
  everything the background path reported was simply dropped — a like that
  buzzed the failure tone told you nothing more than that. Those reports now
  also go to `adb logcat` under the tag `LikeCurrentSong`, so a failure can
  be diagnosed instead of guessed at (`adb logcat -s LikeCurrentSong:*`).
  Anything long enough to be an access or refresh token is replaced with
  `<redacted>` before it is written; track and playlist ids are short enough
  to survive, which is the point. Three failures that used to look identical
  now name themselves: no playlist name configured, a playlist that could be
  neither found nor created, and an error thrown on the way. The one failure
  tone that played with nothing logged at all — no access token left after a
  refresh — is logged too. (They now reach the in-app Logs screen as well —
  see *Added*.)
- **Android: a like with the app closed no longer fails in silence.** If a
  Spotify request fell over mid-flight — a dropped connection, a reply that
  wasn't the JSON we expected — the background job died on the spot. You got
  no buzz and no log line, which looks exactly like the headset pattern never
  registering, so the only clue was the song not being liked. The job now
  reports what went wrong, buzzes the failure tone and stops. It deliberately
  does **not** retry later: it likes whatever is playing when it runs, so a
  retry minutes on would like the wrong song. Press again. The token refresh
  also got the same ten-second timeout the other calls already had, so a
  stalled refresh can't leave the job hanging.

- **Android: the headset pattern works again after you swipe the app out of
  recents.** Closing the app from the recents screen left the listener running
  and the notification in place, but every press of the pattern did nothing —
  no like, no log line, no error. The app tracks whether its Flutter side is
  listening so the background service knows whether to hand the like over or
  do it itself; that flag was only ever cleared when Flutter unsubscribed
  cleanly, which is not what happens when the system tears the app down.
  The service went on handing every like to a half that no longer existed.
  The flag is now cleared when the app is destroyed as well, so the service
  takes the like over itself, exactly as it does when the app was never
  opened. **Not fixed by this:** on some vendor ROMs — seen on Xiaomi HyperOS —
  swiping the app away stops the system delivering playback events to it at
  all, which no flag can help ([#199](https://github.com/Osasuwu/like-current-song/issues/199)).
  The README's *Known limitations* says what to do there.
- **Android: the listener survives a reboot again on Android 15 and newer.**
  If you had the listener switched on and restarted your phone, it stayed off
  until you opened the app by hand — the headset pattern simply did nothing,
  while the app still showed the listener as enabled. Android 15 stopped apps
  from starting a `mediaPlayback` background service at boot, and that is the
  kind the listener was declared as. It is now declared `specialUse`, which is
  both allowed at boot and an honest description: this app never plays
  anything, it listens for headset buttons and asks Spotify or YouTube Music to
  do the rest. A start the system still refuses — an OEM battery policy, say —
  now leaves the listener off instead of crashing the app during boot, and
  opening the app brings it back.

- **On Android, a like the counter could not record now says so on the Logs
  screen.** The phone failed the way the desktop used to, only more quietly:
  whatever stopped a like reaching your spreadsheet — a counter not signed in
  to Google, a music-service account it could not resolve, a Google project
  with the Sheets API switched off — the app showed a count that had quietly
  been kept on the device alone, and wrote nothing anywhere you could read it.
  (Its only trace went to logcat, which nobody has open on an installed
  build.) Every one of those now appears in **Logs** as a `like_count` line
  saying the like was counted on this device only and why, and the failures
  you can actually clear name the fix — the Sheets API one links the page that
  switches it on instead of quoting Google's JSON at you. The like itself is
  untouched: it still succeeds, and the local tally still stands in for the
  shared count. Having no counter set up at all stays silent, as before.

- **Desktop: a like the counter could not record no longer passes for one
  that was.**
  With the shared like counter switched on, anything that stopped a like being
  counted looked exactly like having no counter at all: the desktop said
  "Liked", the count stayed where it was, and nothing was written anywhere.
  Every such failure now reaches the log, and the ones you can actually do
  something about say so on the like itself — "Liked — counter not updated",
  followed by what to fix. Today that is a Google project with the Sheets API
  switched off, which a counter set up by pasting a spreadsheet id runs into on
  its very first like and never got told about. A timeout or a server hiccup
  stays quiet, so a flaky connection does not nag you on every press. The like
  is untouched either way: it still succeeds, whatever the counter did.

- **A Google project with the Sheets API switched off now says so, and links
  the page that switches it on.** Setting the shared like counter up on a
  fresh Cloud project — or on the one you already made for YouTube Music,
  which the README suggests reusing — failed with a bare `403` and a wall of
  Google's JSON, on the Android *Create a sheet for me* button, in
  `like-current-song --setup`, and in the desktop settings window alike. The
  API has to be enabled once per project, and nothing said so. All four places
  now report it as "the Google Sheets API is not enabled on your Google Cloud
  project", name the project Google named, and give the console link that
  enables it — Google's own one-click URL when the refusal carried one, the
  API library page otherwise. Android turns that link into a button; the
  README's counter setup now starts with the same step, and no longer implies
  the credentials page can enable an API. A 403 for any other reason keeps the
  message it always had.

- **Likes reach the shared spreadsheet even with every playlist rule off.**
  Setting the counter up and liking a track left the sheet empty: the count in
  the app went up, but nothing was ever written, and nothing said why. The
  counter keys its rows by your Spotify user id, and that id was only ever
  looked up as a side effect of *creating a playlist* — so with the archive,
  best-of and follow-artist rules switched off, which is the default, there was
  never an id to key by and every like quietly stayed on the device. Both
  halves of the Android app now look the id up on the like itself. A failed
  lookup still counts locally rather than failing the like. Disconnecting
  Spotify, or signing in as someone else, now forgets the remembered id, so a
  second account's likes are no longer filed under the first account's row.

- **Android: the app no longer says it is listening when it cannot hear
  anything.** Notification access was presented as a *fallback*, so it was easy
  to leave off — and with it off a pause-play did nothing at all, while the
  service notification still read *Listening for headset pattern*. It is not a
  fallback: Android hands the headset button to the music app, so reading that
  player's pause/play state is the only way a press ever reaches us. The
  permissions screen now calls the grant **required** and says in one line why;
  the main screen says **NOT LISTENING** and offers a one-tap *Grant
  notification access* while it is missing; the ongoing notification says
  *Notification access is off — pause-play cannot reach the app*, with a
  *Grant access* action, and re-words itself the moment the grant changes
  rather than only at startup. The *Logs* screen gets a line about it too,
  instead of staying silent about why nothing happens.

- **Android: the trigger configuration screen no longer takes an empty
  pattern.** Clearing the *Pattern* field — or leaving only commas and spaces
  in it — saved a trigger with no events in it, and the background listener
  then matched nothing: pause-play quietly stopped liking anything, with
  nothing on screen to say why. Saving one is now refused with a message
  naming what is missing, and the in-app matcher, which read the same empty
  pattern as "match every play and pause", now agrees with the listener that
  it means "no trigger configured".

- **Liking a track works again for newly registered Spotify Client IDs.**
  Every write to Spotify's library — liking the current track and following an
  artist — failed with an API error (HTTP 400) unless your Client ID was old
  enough to still be served by the endpoints Spotify replaced in February 2026.
  The list of things to save was being sent in the request body when Spotify
  expects it in the query string, so the request never carried it. Affects the
  Android app and the desktop half alike. Failed library writes now also quote
  Spotify's own explanation in the log instead of only a status code.

### Changed

- **The app has a logo.** A white heart with the gesture inside it — pause,
  then play — on a violet tile. It replaces Flutter's stock launcher icon on
  Android (an adaptive icon, with a monochrome layer for themed icons), the
  generic play symbol in the status bar while the service runs, and the green
  heart in the Windows tray and on the Settings window. The tray still flashes
  a white or red heart after a like. The website uses it as its favicon too.
- **The "best-of" playlist rule is now just "best".** "Best of" reads like it
  wants a qualifier ("best of electronic"), but there is only ever one general
  best playlist, so the rule is called **best** everywhere: in the app and the
  desktop settings window, in `config.json` (`actions.promote_to_best`), in the
  docs, and in the code (`PromoteToBestAction`, `bestPlaylistName`,
  `rule_best_*`). **Existing settings migrate themselves** — an upgrade reads
  the old `bestOf*` / `rule_best_of_*` / `promote_to_best_of` spellings when the
  new ones are absent and writes only the new ones from then on, so nothing has
  to be re-entered. Playlist names you already have on Spotify are untouched.
  Log rows written from now on say `best_add`; older rows keep saying
  `best_of_add`.
- **Android: the shared like counter now counts in a Google Sheet.** It is the
  same sheet the desktop half writes — a `Likes` tab with the columns
  `user_id | track_id | count | backfilled | updated_at` — so a phone and a PC
  finally add up to one number. Set it up under *Connected services* → *Shared
  like counter*: paste a Google OAuth client, sign in on another device with
  the code the app shows, and either create the sheet or give it the
  spreadsheet id from an existing sheet's URL.
  The counter signs in to Google separately from YouTube Music, with only the
  spreadsheets scope; the same OAuth client works for both once the Google
  Sheets API is enabled on its project. Leave the spreadsheet empty and likes
  are counted on this device only, exactly as before.
- **Android: builds can be seeded from `.env` again, for every service.**
  `flutter build apk --release --dart-define-from-file=.env` now understands
  `SPOTIFY_CLIENT_ID`, `YTMUSIC_CLIENT_ID`, `YTMUSIC_CLIENT_SECRET`,
  `COUNTER_SPREADSHEET_ID`, `COUNTER_GOOGLE_CLIENT_ID` and
  `COUNTER_GOOGLE_CLIENT_SECRET`. As before, a compile-time value only fills a
  field the app has never been told about: whatever you save in *Connected
  services* wins from then on, and a field you cleared on purpose stays clear
  across rebuilds.
- **README: both music services from the first line.** The title and intro
  used to mention only Spotify, leaving YouTube Music to be discovered further
  down. The FAQ, which only repeated the sections below it, and the short
  Russian summary are gone; the one answer that lived nowhere else (why there
  is no iPhone app) moved to *Known limitations*. YouTube Music on Android is
  no longer labelled beta.

### Removed

- **Android: the Supabase counter backend is gone**, along with the Supabase
  URL and anon key fields in *Connected services*. Google Sheets replaces it,
  matching the desktop half, which dropped Supabase in the same release.
  Like counts already stored on your phone are untouched and keep counting up;
  there is no automatic migration of numbers that lived in Supabase, so a sheet
  starts from what the phone knows. A track the service had already liked
  before its first press is seeded at 2 and flagged `backfilled`, the same rule
  the desktop half uses.

- **Desktop: the Supabase counter backend.** Google Sheets is now the only
  way to count likes across devices, and `like-current-song --setup` offers
  `sheets` or `none`. Supabase was a database to stand up and maintain for a
  counter that fits in a spreadsheet you already own.
  **If your `~/.like_spotify/config.json` still says `backend: "supabase"`**
  nothing breaks and nothing needs deleting: likes keep working exactly as
  before, but they are counted nowhere, and the desktop app says so once on
  startup. Run `like-current-song --setup` and pick `sheets` to get your
  counter back, or open **Settings…** — either one clears the startup notice,
  whether you switch to Sheets or leave the counter off. Note that counts do
  not carry over — the Sheet starts empty. Promote-to-best and follow-artist,
  which read those counts, stay off until a counter is configured. The
  Supabase schema file (`docs/supabase-setup.sql`) is gone too; existing
  Supabase projects are untouched and yours to keep or delete.

## [1.1.0] - 2026-09-20

### Added

- **Desktop: settings window** ([#100](https://github.com/Osasuwu/like-current-song/issues/100)).
  `like-current-song --settings`, or **Settings…** in the Windows tray menu, opens
  a window that covers everything `--setup` does. That includes the music
  service and account sign-in, hotkeys, sound volume, counter storage and
  autostart. A collapsed **Extra actions** section holds archive clean-up,
  best-of, follow artist and like cooldown, each with a one-line hint and
  off on a fresh install. Saves from the tray apply live, with no restart.
  If the new config isn't ready yet, the old settings stay active; if a
  change can't be applied live, the tray offers a restart. Unknown keys in
  `config.json` are preserved. A first launch with no config now offers to
  open the window instead of only pointing at `--setup`. Built on the
  standard-library tkinter, so there's no new dependency.
- **Desktop: YouTube Music support (beta, Windows).** Pick "Music service" →
  `ytmusic` in `like-current-song --setup`. The hotkey likes whatever is playing in
  the YT Music tab or app: now-playing comes from the Windows media session, the
  song is matched through the YouTube Data API, and the like lands in YT Music's
  Liked music. You bring your own Google OAuth client; see
  [the extension README](like_spotify/extensions/ytmusic/README.md). The
  Windows installer now includes the `ytmusic` extra.
- **Desktop: playlist actions work with YouTube Music.** Archive-remove (and
  the remove-without-like hotkey), promote-to-best-of and follow-artist now run
  under the `ytmusic` provider as well as Spotify. Playlists are your ordinary
  YouTube playlists. Follow-artist subscribes to the artist's channel, but only
  when the matched song came from the artist's own "Topic" channel or a channel
  named after them. `--setup` now offers the playlist clean-up step for
  YT Music too. Each write costs about 50 units of the daily YouTube API quota.
  The `youtube` scope already granted covers the writes, so no re-login is
  needed.
- **Android: Automatic music service routing**
  ([#125](https://github.com/Osasuwu/like-current-song/issues/125)). Connected
  services has a new **Automatic** option that sends the like to whichever
  connected service is playing, instead of to one service you picked up front.
  It resolves in order: the one connected service with a playing media session;
  otherwise the last service that was playing; otherwise the service still shown
  in the picker. The same rule runs in the background listener, so it holds with
  the screen off and the app closed. Automatic is opt-in — upgrading leaves your
  current pick exactly as it was — and is only offered while notification access
  is granted and at least two services are connected; when it isn't, the picker
  is the only option and says which of the two is missing. If a service signs out
  or notification access is revoked, the app falls back to the picker on its own.
  Each automatic like logs the service it went to and why, on the Logs screen.
  Spotify-only setups are unaffected and still need no notification access.
- **Android: Music service picker.** Connected services now lets you choose
  Spotify (the default) or YouTube Music; the ids match desktop's
  `music.provider`. The choice also decides which app's playback the listener
  follows and which app "installed" checks and launches. With YouTube Music
  selected nothing is ever sent to Spotify.
- **Android: YouTube Music sign-in.** Connected services takes the client ID
  and secret of your own Google "TVs and Limited Input devices" OAuth client.
  **Connect** then shows a code to enter at google.com/device, with copy and
  open-in-browser buttons. Declined, expired and cancelled sign-ins show a
  plain message. The account id is shown once you are connected. Tokens are
  kept apart from Spotify's, so switching services keeps both signed in. The
  access token refreshes silently and is handed to the background listener.
  Setup steps are in the [README](README.md#youtube-music-android).
- **Android: YouTube Music likes, screen off.** With YouTube Music selected, the
  trigger gives the playing song a thumbs-up through the YT Music app's media
  session — no sign-in needed, same feedback tone, vibration and like cooldown
  as Spotify. A song that is already liked counts as a success and is never
  toggled off. If the session rating doesn't take and you have signed in to
  YouTube Music, the like falls back to the YouTube Data API (same song match as
  desktop); a used-up daily quota is logged as rate-limited, and a revoked
  sign-in posts a "Sign in to YouTube Music again" notification. Offline likes
  are never queued for YouTube Music (a later replay would like whatever is
  playing then), and queued Spotify likes are only ever replayed on Spotify.
- **Android: YouTube Music likes count in the shared counter**
  ([#96](https://github.com/Osasuwu/like-current-song/issues/96)). A YouTube
  Music like now adds to the same cross-device counter Spotify likes use, so
  the log line shows the running total ("x3") and the phone and the desktop
  app add to one count per account. Counting needs you to be signed in to
  YouTube Music (the count is keyed by that account, never mixed with your
  Spotify one) and a Supabase counter configured; otherwise the like just
  isn't counted. Counting happens after the like, so a counter that is down
  never turns a successful like into a failure — it only shows up in the log.
  Each counted like costs one YouTube Data API search (100 quota units),
  reusing the match the like itself made for the same song.
- **Android: extra actions work with YouTube Music**
  ([#98](https://github.com/Osasuwu/like-current-song/issues/98)). Remove from
  archive playlist, promote to best-of playlist and auto-follow artist now run
  under YouTube Music as well as Spotify, from the same switches and with the
  same thresholds; all three stay off on a fresh install. Playlists are your
  ordinary YouTube playlists, matched by name and created (private) if the
  best-of one doesn't exist yet. Auto-follow subscribes to the artist's
  channel, but only when the matched song came from their own "Topic" channel
  or a channel named after them, and an already-followed channel is not an
  error. Best-of uses the shared like count the counter just returned rather
  than counting again. The actions reuse the match the like already made, and
  playlist ids are cached, so each one costs about 50 units of the 10,000-unit
  daily YouTube API quota — the settings section now says so. Nothing here
  touches the network unless you turned an action on, and a failed action is
  logged and never turns a successful like into a failure.
- **Android: Spotify credentials are typed into the app, not baked into the
  build** ([#131](https://github.com/Osasuwu/like-current-song/issues/131)).
  *Connected services* now has a **Spotify credentials** section: a link to the
  dashboard, one Client ID field (the PKCE flow needs no secret), and the
  redirect URI to paste into the dashboard, selectable and with a copy button.
  **Connect Spotify** stays off until a client ID is saved, and says so. The ID
  lives in `FlutterSecureStorage` and survives a disconnect, so reconnecting
  does not mean retyping it. This is what makes an APK you did not build
  yourself usable.
- **Android: the shared like counter is configurable in the app.** A secondary
  **Shared like counter (optional)** section takes a Supabase project URL and
  anon key. Leaving both blank keeps counts on the device; saving pushes the
  new config to the native listener straight away, with no restart.

### Changed

- **The app is called Like Current Song everywhere it is visible.** The project
  was renamed, and since it started liking on YouTube Music too the old name
  was also wrong on the facts, but the Android launcher icon, the notification,
  the Windows tray and settings window, the installers and the docs still said
  *Like Spotify*. They now all say *Like Current Song*, and the Spotify
  provider writes the same `Managed by Like Current Song` playlist description
  the YouTube Music one already did. Nothing that a machine reads changed: the
  `com.osasuwu.like_spotify` application ID, the `likespotify://auth-callback`
  redirect URI registered in everyone's Spotify dashboard, the notification
  channel ID, the `LikeSpotify` autostart entry and `~/.like_spotify` are all
  untouched, so this is a relabel and not an upgrade barrier.
- **Desktop: the package and commands are now `like-current-song`**
  ([#101](https://github.com/Osasuwu/like-current-song/issues/101)).
  The pip/pipx package is `like-current-song`, and the commands are
  `like-current-song` and `like-current-song-gui`. The old `like-spotify` and
  `like-spotify-gui` commands still work for at least one more release. The
  console one prints a one-line note first; the windowed one stays silent.
  Your config and tokens stay in `~/.like_spotify/`, and the Python import
  name is still `like_spotify`.
  **To upgrade**, re-run `install.ps1` or `install.sh`. It removes the old
  `like-spotify` pipx package, then installs the new one. By hand:
  `pipx uninstall like-spotify`, then `pipx install` the repo again. On
  Windows, an autostart entry from an older version is moved to
  `like-current-song-gui` the next time the tray starts, or when `--setup`
  asks about autostart. Update any scripts or hotkey tools that call the old
  names.

- **Desktop: `PlaylistCapableProvider` gained `find_or_create_playlist` and
  `add_track_to_playlist`.** Promote-to-best-of now checks the protocol
  instead of `SpotifyMusicProvider`, so any provider that implements all six
  methods gets every playlist action. A third-party provider that implemented
  only the old four methods no longer matches the protocol, and all three
  actions go quiet for it until it adds the two new methods.

- **README leads with the problem it solves**: liking a Spotify song with the
  phone screen off (headphone pause-play) or with a global hotkey on Windows.
  Adds an FAQ, a short Russian summary, and BeatBind / Spotikey / SpotiLike-GUI
  to the comparison table.
- **Repository renamed to `like-current-song`** (was `like_spotify_mobile_app`),
  so the name covers more than one music service once YouTube Music support
  lands. Old URLs redirect. The `like-spotify` package and CLI names are
  unchanged for now.
- **Android: extra actions are opt-in and live in a collapsed "Extra actions"
  section.** Archive-remove, best-of promotion and artist auto-follow moved out
  of the main trigger settings. Each has a one-line hint saying what it does
  and what to fill in. On a fresh install all three are **off** with empty
  playlist names (they used to be on, pointed at "Discover Weekly Archive" and
  "Botbotb(Best of the best of the best)"). Existing installs keep what they
  had, including the old all-on behaviour if the rules were never touched.
  An action that is off, or has no playlist name, is skipped by the background
  worker too.
- **Android: feedback sound volume defaults to 100%** (was 25%, about −37 dB
  below media volume and inaudible over music). Existing installs keep their
  saved value.
- **Android: `.env` is now a convenience, not a requirement.** `flutter build
  apk --release` with no `--dart-define` produces a working APK.
  `SPOTIFY_CLIENT_ID`, `SUPABASE_URL` and `SUPABASE_ANON_KEY` still work: on
  first launch they *seed* a store that has never been written, so existing
  builds stay configured across the upgrade. From then on whatever
  *Connected services* saved wins, and a field you cleared stays cleared
  through a rebuild.
- **Release builds can be signed with a real keystore**
  ([#132](https://github.com/Osasuwu/like-current-song/issues/132)). Gradle now
  reads `android/key.properties` when it is there, and the build prints which
  key it used. Without that file nothing changes — the build still succeeds,
  debug-signed, which is all a local test needs — but a debug-signed APK can
  never be upgraded in place by a build from another machine, so it must not be
  published. Groundwork for attaching a prebuilt APK to a release.

### Removed

- **Android: the `SPOTIFY_REDIRECT_URI` build variable.** It was never really
  configurable — the value has to match the `likespotify://auth-callback`
  intent filter in the manifest — so it is now a constant the credentials
  screen shows you. Drop it from your `.env`; it is ignored.

### Fixed

- **Android: the bottom of a screen no longer hides under the navigation bar**
  ([#139](https://github.com/Osasuwu/like-current-song/issues/139)). Flutter
  draws edge-to-edge on Android 15+, so a screen ran all the way under the
  gesture pill and whatever sat at the bottom of it was half covered — most
  visibly the **Shared like counter** section, the last row of *Connected
  services*, which could not be scrolled clear. Scrolling screens now add the
  bar's height to their own padding, so the content scrolls past it; fixed
  screens keep clear of it.
- **Android: the MIUI battery instructions dropped the Recents lock.** Step 3
  told you to lock the app in Recent apps, which has not been necessary since
  the listener learned to restart itself after a swipe-away. Auto-start and
  "No restrictions" are still the two that matter.
- **Likes and artist follows keep working on newly registered Spotify apps**
  ([#121](https://github.com/Osasuwu/like-current-song/issues/121)). Spotify's
  February 2026 migration replaced the per-type library endpoints (`PUT
  /me/tracks`, `PUT /me/following`, `GET /me/tracks/contains`) with one generic
  `/me/library` that takes Spotify URIs, and client IDs created since then only
  get the new form. Android (both the app and the background like worker) and
  the desktop app now call the generic endpoint, and fall back to the old one
  when Spotify says this client ID does not have it — so the client IDs that
  were grandfathered onto the old endpoints keep working too. The fallback is
  remembered for the rest of the session, so at most one like per run pays for
  the extra request, and rate limits and expired tokens still surface exactly
  as before.
- **Android: the listener survives swiping the app out of recents.** Some OEM
  shells (MIUI / HyperOS) tear the foreground service down together with the
  task. The service now re-asserts itself and queues a restart when the task is
  removed. A system-initiated kill also no longer clears the "enabled" flag, so
  the service still comes back after a reboot.
- **Android: like feedback tone and vibration are back on HyperOS 3 / Android 16.**
  The tone was released immediately after starting, which the newer audio stack
  cuts to its first ~20 ms buffer; it now plays in full. The vibration is tagged
  as media feedback, so it is no longer dropped when system touch haptics are
  off.
- **Android: two screens no longer speak as if Spotify were the only service**
  ([#113](https://github.com/Osasuwu/like-current-song/issues/113)). Permissions
  now lists internet access for whichever service is selected, instead of always
  naming Spotify. The queued-likes line on the main screen promised a retry
  "when online" even under YouTube Music, which neither queues likes nor replays
  the queue; under YouTube Music it now says the queued Spotify likes retry once
  Spotify is selected again.
- **Android: the YouTube Music sign-in can be set up from the phone**
  ([#118](https://github.com/Osasuwu/like-current-song/issues/118)). The block
  used to point at the README with no way to reach it, so a user holding only
  the phone was stuck at two empty fields. It now links straight to the Google
  Cloud credentials page and to the README's setup steps, says the client must
  be of type "TVs and Limited Input devices" with YouTube Data API v3 enabled,
  explains that **Connect YouTube Music** stays off until the client ID and
  secret are saved, and says the sign-in code `google.com/device` asks for
  appears only after Connect.

### Documentation

- **Project home page, privacy policy and terms published**
  ([#126](https://github.com/Osasuwu/like-current-song/issues/126)). Three
  static pages under `docs/`, served by GitHub Pages at
  <https://osasuwu.github.io/like-current-song/>. Google requires all three,
  on a verified domain, before an OAuth app can leave Testing mode — which is
  what limits YouTube Music sign-in to a 7-day refresh token today. The
  privacy policy is written from the code rather than from a template: it
  names every Spotify scope the app asks for, says plainly that the scope set
  is fixed and requested in full at sign-in (the in-app toggles gate what the
  app *does*, not what it is allowed to do), names both Google scopes
  (`youtube` and `openid`) and what each is for, and describes the optional
  shared counter as the only request that ever leaves the device.

- **Setup docs corrected for the 2026 platform limits**
  ([#120](https://github.com/Osasuwu/like-current-song/issues/120),
  [#122](https://github.com/Osasuwu/like-current-song/issues/122),
  [#123](https://github.com/Osasuwu/like-current-song/issues/123)). The
  YouTube Music steps told users to **Publish app**, which no individual can
  do — Google requires a home page, privacy policy and terms on a
  Search-Console-verified domain for every external production app. Both
  READMEs now describe the Testing + *Test users* path instead, say plainly
  that the refresh token then expires after 7 days, lead with the fact that
  YT Music sign-in is optional (the thumbs-up needs no Google account), and
  warn that the client secret is shown only at creation and otherwise has to
  be rotated under **Google Auth Platform → Clients → Add Secret**. The
  Spotify section now lists the development-mode limits in force since
  February 2026: Premium required for the app owner, 5 allowlisted users, one
  Development Mode Client ID per developer, extended quota mode unavailable to
  individuals — plus the 403-after-a-successful-login symptom that follows
  from the allowlist. `CONTRIBUTING.md` repeats the one-client-ID limit for
  contributors. Finally, the YouTube quota figures were stale: since
  2026-06-01 `search.list` has its own 100-calls-a-day bucket, separate from
  the 10,000 units a day shared by the other endpoints, so the counted-like
  cost and the Extra actions note (in the README and in the app) are
  rewritten around the two buckets.

## [1.0.3] - 2026-09-01

### Fixed

- **Desktop: no more console flashes.** The packaged entry point is now a
  windowed `gui-scripts` entry, so the tray host no longer spawns a visible
  console window on launch or on each hotkey press ([#68](https://github.com/Osasuwu/like-current-song/issues/68)).

### Changed

- Repo baseline synced — CI workflows, PR body check, and owner-queue guard
  brought in line with the shared template ([#65](https://github.com/Osasuwu/like-current-song/pull/65)).

### Documentation

- Added `CODE_OF_CONDUCT.md`, `SECURITY.md`, this changelog, a feature-request
  issue template, and README status badges; corrected a stale CI claim in
  `CONTRIBUTING.md` ([#70](https://github.com/Osasuwu/like-current-song/issues/70)).

## [1.0.2] - 2026-08-13

Desktop crash fix plus the close-out of a five-finding architecture review pass.
No user-facing behavior changes beyond the crash fix.

### Fixed

- **Tray beep crash.** `winsound` rejects `SND_MEMORY | SND_ASYNC` outright, so
  every like/error beep on desktop crashed with
  `RuntimeError: Cannot play asynchronously from memory`. Dropped the redundant
  `SND_ASYNC` flag — `_beep` already runs on its own daemon thread.
- Like-cooldown gate and recorder now share one store, removing a fragile
  pre/post-action coupling that risked silent desync between the dedup check and
  the record write ([#57](https://github.com/Osasuwu/like-current-song/issues/57)).

### Changed

- `hosts/windows.py` split into a package — tray feedback, tone synthesis,
  autostart, and resident wiring each got their own module instead of one
  687-line grab-bag ([#55](https://github.com/Osasuwu/like-current-song/issues/55)).
- `hosts/_common.py` decomposed into a builder registry; the interactive
  `--setup` wizard extracted to its own module. Adding an extension is now one
  function plus one registry entry, not a new `if`/`elif` branch
  ([#58](https://github.com/Osasuwu/like-current-song/issues/58)).
- `PlaylistCapableProvider` protocol replaces three independent duck-typing
  checks with one structural-typing `Protocol`, applied consistently across the
  remove-from-playlist pipeline, archive-remove action, and follow-artist action
  ([#59](https://github.com/Osasuwu/like-current-song/issues/59)).

### Added

- Regression tests for `TrayFeedback._beep` / `_synth_tone`, covering the crash
  above ([#56](https://github.com/Osasuwu/like-current-song/issues/56)).

## [1.0.1] - 2026-08-06

### Added

- **Like cooldown / dedup.** A 10-minute (configurable) cooldown against
  accidental repeat-likes on the same track — two presses seconds apart during
  one listen now count as one like instead of two.
  - *Android*: `RuleConfig.likeCooldownEnabled` / `likeCooldownMinutes`
    (default 10). Checked before liking, recorded only after the real Spotify
    like call succeeds — mirrored in the native Kotlin WorkManager background
    path.
  - *Desktop*: `like_spotify/extensions/like_cooldown`, a pre/post action pair
    backed by a local JSON store under `~/.like_spotify/`. No Storage or network
    round-trip; same 10-minute default.

## [1.0.0] - 2026-08-05

First tagged release.

### Added

- Android and Windows media-button triggers for Spotify like/unlike, playlist
  archiving, best-of promotion, and artist auto-follow.
- Desktop tray feedback tone — synthesized, distinctive, volume-configurable
  via `trigger.feedback_volume` in `~/.like_spotify/config.json`.
- Matching Android feedback-volume setting in the Trigger configuration screen.

[Unreleased]: https://github.com/Osasuwu/like-current-song/compare/v1.7.0...HEAD
[1.7.0]: https://github.com/Osasuwu/like-current-song/compare/v1.6.0...v1.7.0
[1.6.0]: https://github.com/Osasuwu/like-current-song/compare/v1.5.1...v1.6.0
[1.5.1]: https://github.com/Osasuwu/like-current-song/compare/v1.5.0...v1.5.1
[1.5.0]: https://github.com/Osasuwu/like-current-song/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/Osasuwu/like-current-song/compare/v1.3.1...v1.4.0
[1.3.1]: https://github.com/Osasuwu/like-current-song/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/Osasuwu/like-current-song/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/Osasuwu/like-current-song/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/Osasuwu/like-current-song/compare/v1.0.3...v1.1.0
[1.0.3]: https://github.com/Osasuwu/like-current-song/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/Osasuwu/like-current-song/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/Osasuwu/like-current-song/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/Osasuwu/like-current-song/releases/tag/v1.0.0
