package com.osasuwu.like_spotify

import android.content.SharedPreferences
import org.json.JSONObject

/**
 * What happens when Spotify itself ends the sign-in (#344).
 *
 * Since 2026-07-20 it does so six months after the user authorized the app,
 * and whenever the user removes the app's access on their Spotify account
 * page: the token endpoint answers a refresh with 400 `invalid_grant`. The
 * tokens are useless from then on, and only signing in again helps.
 *
 * It is not a disconnect. The user did not ask for one, so the counters, the
 * user id and everything else [SpotifyDataPurge] deletes stay, and
 * [SpotifyDataPurge.disconnects] does not move.
 *
 * Pure but for [SharedPreferences], so plain JUnit covers it.
 */
object SpotifySignIn {
    /** What the Logs screen files the ended sign-in under; Dart re-reads the sign-in on it. */
    const val ACTION_TYPE = "spotify_sign_in_ended"

    const val MESSAGE =
        "Spotify has ended your sign-in, as it does six months after each one. " +
            "Open the app and sign in again; your like counts are kept."

    /** Spotify refused the refresh token itself. */
    class RefusedException : Exception("Spotify refused the refresh token")

    /** The sign-in is over: the user has to sign in again. */
    class EndedException : Exception(MESSAGE)

    /**
     * Whether a token response says the refresh token is no longer good. Any
     * other failure (a server error, a wrong client id) says nothing about
     * the sign-in and must not end it.
     */
    fun isRefusal(statusCode: Int, body: String?): Boolean =
        statusCode == 400 &&
            runCatching { JSONObject(body.orEmpty()).optString("error") }.getOrNull() == "invalid_grant"

    /**
     * The access token of a sign-in newer than the one whose refresh token,
     * [refused], Spotify just turned down; null when there is none.
     *
     * Spotify can hand out a new refresh token on every refresh, and Dart
     * refreshes too, handing the result over at once. A job that read the old
     * one just before is refused although the user is still signed in.
     */
    fun newerAccessToken(prefs: SharedPreferences, refused: String): String? {
        val refreshToken = prefs.getString(AppConstants.KEY_SPOTIFY_REFRESH_TOKEN, null)
        if (refreshToken.isNullOrBlank() || refreshToken == refused) return null
        return prefs.getString(AppConstants.KEY_SPOTIFY_ACCESS_TOKEN, null)?.takeIf { it.isNotBlank() }
    }

    /** Drops the tokens and remembers why, until the next sign-in. */
    fun end(prefs: SharedPreferences) {
        prefs.edit()
            .remove(AppConstants.KEY_SPOTIFY_ACCESS_TOKEN)
            .remove(AppConstants.KEY_SPOTIFY_REFRESH_TOKEN)
            .remove(AppConstants.KEY_SPOTIFY_EXPIRES_AT)
            .putBoolean(AppConstants.KEY_SPOTIFY_SIGN_IN_ENDED, true)
            .apply()
    }

    fun hasEnded(prefs: SharedPreferences): Boolean =
        prefs.getBoolean(AppConstants.KEY_SPOTIFY_SIGN_IN_ENDED, false)
}
