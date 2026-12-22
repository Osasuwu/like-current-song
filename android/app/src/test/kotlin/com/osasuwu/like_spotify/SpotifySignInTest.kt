package com.osasuwu.like_spotify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Spotify ends a sign-in by itself, six months after it was made (#344). */
class SpotifySignInTest {

    private fun signedIn(access: String = "old-at", refresh: String = "old-rt") = FakeSharedPreferences().apply {
        edit()
            .putString(AppConstants.KEY_SPOTIFY_ACCESS_TOKEN, access)
            .putString(AppConstants.KEY_SPOTIFY_REFRESH_TOKEN, refresh)
            .putLong(AppConstants.KEY_SPOTIFY_EXPIRES_AT, 1L)
            .apply()
    }

    @Test
    fun `only invalid_grant is a refusal of the sign-in`() {
        assertTrue(SpotifySignIn.isRefusal(400, """{"error":"invalid_grant","error_description":"x"}"""))

        // A wrong client id, a server error or a body that says nothing must
        // not sign the user out.
        assertFalse(SpotifySignIn.isRefusal(400, """{"error":"invalid_client"}"""))
        assertFalse(SpotifySignIn.isRefusal(503, """{"error":"invalid_grant"}"""))
        assertFalse(SpotifySignIn.isRefusal(400, "<html>"))
        assertFalse(SpotifySignIn.isRefusal(400, null))
    }

    @Test
    fun `tokens Dart stored after the refused one are newer, the refused one is not`() {
        assertEquals("new-at", SpotifySignIn.newerAccessToken(signedIn("new-at", "new-rt"), refused = "old-rt"))
        assertNull(SpotifySignIn.newerAccessToken(signedIn(), refused = "old-rt"))
        assertNull(SpotifySignIn.newerAccessToken(FakeSharedPreferences(), refused = "old-rt"))
    }

    @Test
    fun `ending the sign-in drops the tokens and keeps everything of the user's`() {
        val prefs = signedIn()
        val kept = mapOf(
            AppConstants.KEY_SPOTIFY_USER_ID to "user-1",
            AppConstants.KEY_TRACK_LIKE_COUNTS to """{"trk-42":3}""",
            AppConstants.KEY_FOLLOWED_ARTISTS to """["art-7"]""",
        )
        kept.forEach { (key, value) -> prefs.edit().putString(key, value).apply() }

        SpotifySignIn.end(prefs)

        assertTrue(SpotifySignIn.hasEnded(prefs))
        assertFalse(prefs.contains(AppConstants.KEY_SPOTIFY_ACCESS_TOKEN))
        assertFalse(prefs.contains(AppConstants.KEY_SPOTIFY_REFRESH_TOKEN))
        assertFalse(prefs.contains(AppConstants.KEY_SPOTIFY_EXPIRES_AT))
        kept.forEach { (key, value) -> assertEquals(value, prefs.getString(key, null)) }
        // A moved count would read as a disconnect, whose writes are dropped.
        assertEquals(0L, SpotifyDataPurge.disconnects(prefs))
    }

    @Test
    fun `a disconnect leaves no ended sign-in to renew`() {
        val prefs = signedIn()
        SpotifySignIn.end(prefs)

        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = 1L)

        assertFalse(SpotifySignIn.hasEnded(prefs))
    }
}
