# Spotify logo files

The Android app shows Spotify's logo next to a Spotify track's name (#343). The
files are Spotify's trademark, not covered by this repository's MIT licence, so
take them from Spotify and never redraw or recolour them.

1. Open Spotify's design guidelines at
   <https://developer.spotify.com/documentation/design> and download the **full
   logo** (icon and wordmark). The file is `2024-spotify-full-logo.zip`.
2. Put the two one-colour PNGs here under these names:

   | File | Which logo | Used on |
   |---|---|---|
   | `logo-black.png` | full logo, black, transparent background | light theme |
   | `logo-white.png` | full logo, white, transparent background | dark theme |

3. The app draws them 24 px high. Spotify asks for at least 70 px of width, which
   the full logo reaches at that height only without empty space around it: crop
   that space, and nothing else.

While a file is missing, the app shows the word "Spotify" in its place.
