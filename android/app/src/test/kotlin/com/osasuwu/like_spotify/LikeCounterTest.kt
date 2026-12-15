package com.osasuwu.like_spotify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LikeCounterTest {

    // ---- userIdFor -------------------------------------------------

    @Test
    fun `spotify likes are keyed by the spotify user id`() {
        assertEquals(
            "spotify-user",
            LikeCounter.userIdFor(MusicProvider.SPOTIFY, spotifyUserId = "spotify-user", ytmUserSub = "google-sub"),
        )
    }

    @Test
    fun `youtube music likes are keyed by the google sub`() {
        assertEquals(
            "google-sub",
            LikeCounter.userIdFor(MusicProvider.YTMUSIC, spotifyUserId = "spotify-user", ytmUserSub = "google-sub"),
        )
    }

    @Test
    fun `no fallback to the other service's id`() {
        assertNull(LikeCounter.userIdFor(MusicProvider.YTMUSIC, spotifyUserId = "spotify-user", ytmUserSub = null))
        assertNull(LikeCounter.userIdFor(MusicProvider.SPOTIFY, spotifyUserId = null, ytmUserSub = "google-sub"))
    }

    @Test
    fun `a blank id means not signed in`() {
        assertNull(LikeCounter.userIdFor(MusicProvider.YTMUSIC, spotifyUserId = null, ytmUserSub = "  "))
        assertNull(LikeCounter.userIdFor(MusicProvider.SPOTIFY, spotifyUserId = "", ytmUserSub = null))
    }

    // ---- artistTrackTally -------------------------------------------------

    private val artistTab = """
        {"values":[
          ["user_id","artist_id","track_id","created_at"],
          ["me","artist-a","t1","2026-01-01T00:00:00Z"],
          ["me","artist-a","t2","2026-01-02T00:00:00Z"],
          ["me","artist-b","t3","2026-01-03T00:00:00Z"],
          ["someone-else","artist-a","t4","2026-01-04T00:00:00Z"]
        ]}
    """.trimIndent()

    @Test
    fun `a new track is unseen and counts the artist's other tracks`() {
        // The caller appends it and answers count + 1.
        assertEquals(false to 2, LikeCounter.artistTrackTally(artistTab, "me", "artist-a", "t9"))
    }

    @Test
    fun `a track liked again is seen and does not move the number`() {
        assertEquals(true to 2, LikeCounter.artistTrackTally(artistTab, "me", "artist-a", "t1"))
    }

    @Test
    fun `rows the desktop wrote count on the phone`() {
        // Nothing in a row says which device wrote it: a desktop YouTube Music
        // like is keyed by the same Google sub and bare channel id.
        val body = """
            {"values":[
              ["user_id","artist_id","track_id","created_at"],
              ["google-sub","UCchannel","vid1","2026-01-01T00:00:00Z"]
            ]}
        """.trimIndent()
        assertEquals(false to 1, LikeCounter.artistTrackTally(body, "google-sub", "UCchannel", "vid2"))
    }

    @Test
    fun `a triple written twice counts once`() {
        val body = """{"values":[["h","h","h","h"],["me","a","t1","x"],["me","a","t1","y"]]}"""
        assertEquals(false to 1, LikeCounter.artistTrackTally(body, "me", "a", "t2"))
    }

    @Test
    fun `the header and short rows are skipped`() {
        val body = """{"values":[["me","a","t1","created_at"],["me","a"],["me","a","t2"]]}"""
        assertEquals(false to 1, LikeCounter.artistTrackTally(body, "me", "a", "t1"))
    }

    @Test
    fun `other users and other artists do not count`() {
        assertEquals(false to 1, LikeCounter.artistTrackTally(artistTab, "me", "artist-b", "t9"))
        assertEquals(false to 1, LikeCounter.artistTrackTally(artistTab, "someone-else", "artist-a", "t9"))
    }

    @Test
    fun `an empty tab or an unreadable body counts nothing`() {
        assertEquals(false to 0, LikeCounter.artistTrackTally("{}", "me", "a", "t1"))
        assertEquals(false to 0, LikeCounter.artistTrackTally("not json", "me", "a", "t1"))
        assertEquals(false to 0, LikeCounter.artistTrackTally(null, "me", "a", "t1"))
    }

    // ---- findRow -------------------------------------------------

    @Test
    fun `finds the row of a user and track pair, skipping the header`() {
        val body = """
            {"values":[
              ["user_id","track_id","count","backfilled","updated_at"],
              ["other","t1","4","FALSE","2026-01-01T00:00:00Z"],
              ["google-sub","dQw4w9WgXcQ","7","FALSE","2026-01-02T00:00:00Z"]
            ]}
        """.trimIndent()
        // Header, then two data rows: the pair sits on sheet row 3.
        assertEquals(3 to 7, LikeCounter.findRow(body, "google-sub", "dQw4w9WgXcQ"))
    }

    @Test
    fun `a header row that happens to match is never returned`() {
        val body = """{"values":[["u","t","count","FALSE","now"],["u","t","2","FALSE","now"]]}"""
        assertEquals(2 to 2, LikeCounter.findRow(body, "u", "t"))
    }

    @Test
    fun `an unreadable or empty sheet has no row`() {
        assertNull(LikeCounter.findRow(null, "u", "t"))
        assertNull(LikeCounter.findRow("", "u", "t"))
        assertNull(LikeCounter.findRow("""{"range":"Likes!A1:E1"}""", "u", "t"))
        assertNull(LikeCounter.findRow("""{"values":[["user_id","track_id"]]}""", "u", "t"))
    }

    @Test
    fun `a pair with two rows resolves to the topmost one`() {
        // Sheets damaged before #193 carry duplicates. Whichever half counts
        // the next like has to pick the same row, or the two counts drift
        // further apart every press; the rule is "topmost wins".
        val body = """
            {"values":[
              ["user_id","track_id","count","backfilled","updated_at"],
              ["u","t",1,"FALSE","2026-01-01T00:00:00Z"],
              ["u","t",1,"FALSE","2026-01-02T00:00:00Z"]
            ]}
        """.trimIndent()
        assertEquals(2 to 1, LikeCounter.findRow(body, "u", "t"))
    }

    @Test
    fun `a row whose count is missing or junk counts as zero`() {
        val body = """{"values":[["user_id","track_id","count"],["u","t",""],["x","y","nope"]]}"""
        assertEquals(2 to 0, LikeCounter.findRow(body, "u", "t"))
        assertEquals(3 to 0, LikeCounter.findRow(body, "x", "y"))
    }

    // ---- decrementPlan (#272) -------------------------------------------------

    @Test
    fun `an undo lowers the pair's own row by one`() {
        val body = """
            {"values":[
              ["user_id","track_id","count","backfilled","updated_at"],
              ["u","other","9","FALSE","2026-01-01T00:00:00Z"],
              ["u","t","3","FALSE","2026-01-02T00:00:00Z"]
            ]}
        """.trimIndent()
        assertEquals(3 to 2, LikeCounter.decrementPlan(body, "u", "t"))
    }

    @Test
    fun `an undo takes a count of one to zero`() {
        val body = """{"values":[["user_id","track_id","count"],["u","t","1"]]}"""
        assertEquals(2 to 0, LikeCounter.decrementPlan(body, "u", "t"))
    }

    @Test
    fun `an undo writes nothing when the row reads zero, is junk, or is missing`() {
        // Never below 0: a row at 0 (or one whose count is unreadable, which
        // findRow reads as 0) stays as it is, and a missing row is not created.
        val body = """{"values":[["user_id","track_id","count"],["u","zero","0"],["u","junk","nope"]]}"""
        assertNull(LikeCounter.decrementPlan(body, "u", "zero"))
        assertNull(LikeCounter.decrementPlan(body, "u", "junk"))
        assertNull(LikeCounter.decrementPlan(body, "u", "absent"))
        assertNull(LikeCounter.decrementPlan(null, "u", "t"))
    }

    @Test
    fun `an undo never writes a count below zero, even from a negative cell`() {
        val body = """{"values":[["user_id","track_id","count"],["u","t","-2"]]}"""
        assertNull(LikeCounter.decrementPlan(body, "u", "t"))
    }

    // ---- afterCountWritten (#272 review S1, S2) -------------------------------

    @Test
    fun `a count the sheet took stays counted when its timestamp write throws`() {
        // Answered as failed, the worker would count the like again on this
        // device and journal that counter, leaving the sheet one high after
        // an undo; an undo would report a counter it did lower as failed.
        val outcome = LikeCounter.afterCountWritten(4) { throw java.io.IOException("read timed out") }

        assertEquals(LikeCounter.CountOutcome.counted(4), outcome)
    }

    @Test
    fun `the timestamp is written once the count is on the sheet`() {
        var stamped = 0

        assertEquals(LikeCounter.CountOutcome.counted(3), LikeCounter.afterCountWritten(3) { stamped++ })
        assertEquals(1, stamped)
    }

    // ---- rowFromA1Range -------------------------------------------------

    @Test
    fun `reads the row an append landed on`() {
        assertEquals(12, LikeCounter.rowFromA1Range("Likes!A12:E12"))
        assertEquals(2, LikeCounter.rowFromA1Range("Likes!A2:E2"))
    }

    @Test
    fun `a missing range is no row`() {
        assertNull(LikeCounter.rowFromA1Range(null))
        assertNull(LikeCounter.rowFromA1Range(""))
        assertNull(LikeCounter.rowFromA1Range("Likes"))
    }

    // ---- writeBody -------------------------------------------------

    @Test
    fun `a count goes out as a number, not as text`() {
        // Every write is RAW, so a count sent as "1" lands on the sheet as
        // text beside the numbers the Dart half writes into the same column.
        assertEquals("""{"values":[[3]]}""", LikeCounter.writeBody(listOf(3)))
    }

    @Test
    fun `an appended row keeps a number a number and text text`() {
        val body = LikeCounter.writeBody(
            listOf("google-sub", "dQw4w9WgXcQ", 1, "FALSE", "2026-01-02T00:00:00Z"),
        )
        assertEquals(
            """{"values":[["google-sub","dQw4w9WgXcQ",1,"FALSE","2026-01-02T00:00:00Z"]]}""",
            body,
        )
    }

    @Test
    fun `a timestamp is still written as text`() {
        assertEquals("""{"values":[["2026-01-02T00:00:00Z"]]}""", LikeCounter.writeBody(listOf("2026-01-02T00:00:00Z")))
    }

    // ---- nowIso -------------------------------------------------

    @Test
    fun `timestamps match the shape the desktop writes`() {
        assertTrue(LikeCounter.nowIso().matches(Regex("\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z")))
    }

    // ---- tokenRefusedMessage -------------------------------------------------

    private fun refused(error: String?, httpCode: Int?, needsReauth: Boolean = true) =
        LikeCounter.tokenRefusedMessage(
            GoogleTokens.RefreshFailure("refused", httpCode, needsReauth, error),
        )

    @Test
    fun `a rejected client is not a sign-in problem`() {
        // #200: `invalid_client` needs the credentials fixing under Connected
        // services. Telling the user to sign in again sends them round a loop
        // that cannot end, because signing in uses the same rejected client.
        val message = refused("invalid_client", httpCode = 401)
        assertTrue(message.contains("invalid_client"))
        assertTrue(message.contains("client ID or secret"))
        assertFalse(message.contains("Sign in again"))
    }

    @Test
    fun `an unauthorized client reads the same way`() {
        assertTrue(refused("unauthorized_client", httpCode = 401).contains("client ID or secret"))
    }

    @Test
    fun `a revoked sign-in does say to sign in again`() {
        val message = refused("invalid_grant", httpCode = 400)
        assertTrue(message.contains("Sign in again"))
        assertFalse(message.contains("client ID or secret"))
    }

    @Test
    fun `a refused scope names the scope`() {
        assertTrue(refused("invalid_scope", httpCode = 400).contains("invalid_scope"))
    }

    @Test
    fun `a request that never went out means nobody signed the counter in`() {
        // No status: `refresh` threw before opening a connection, because the
        // client id or the refresh token is missing.
        val message = refused(null, httpCode = null)
        assertTrue(message.contains("not signed in to Google"))
    }

    @Test
    fun `a refusal google did not explain still carries its status`() {
        assertTrue(refused(null, httpCode = 503, needsReauth = false).contains("503"))
    }

    @Test
    fun `no two refusals read the same`() {
        val messages = listOf(
            refused("invalid_client", 401),
            refused("invalid_grant", 400),
            refused("invalid_scope", 400),
            refused(null, null),
            refused(null, 503, needsReauth = false),
        )
        assertEquals(messages.size, messages.toSet().size)
    }

    // ---- artistTrackRow (#273) -------------------------------------------------

    @Test
    fun `an undone artist track is found on its own row, below the header`() {
        // Header, then t1 and t2 of artist-a: the (me, artist-a, t2) triple is row 3.
        assertEquals(3, LikeCounter.artistTrackRow(artistTab, "me", "artist-a", "t2"))
    }

    @Test
    fun `a triple written twice resolves to the bottom-most row`() {
        // The append the undone like made is the newest, so it is the lower one.
        val body = """{"values":[["h","h","h","h"],["me","a","t1","x"],["me","a"],["me","a","t1","y"]]}"""
        assertEquals(4, LikeCounter.artistTrackRow(body, "me", "a", "t1"))
    }

    @Test
    fun `a triple with no row, or only a header that matches, has no row to clear`() {
        assertNull(LikeCounter.artistTrackRow(artistTab, "me", "artist-b", "t1"))
        assertNull(LikeCounter.artistTrackRow(artistTab, "someone-else", "artist-a", "t1"))
        assertNull(LikeCounter.artistTrackRow("""{"values":[["me","a","t1","created_at"]]}""", "me", "a", "t1"))
        assertNull(LikeCounter.artistTrackRow(null, "me", "a", "t1"))
    }

    // ---- clearArtistTrack (#273, #282) -------------------------------------------------

    @Test
    fun `undoing an artist tally row sends one clear for that row's cells and nothing else`() {
        val sheet = FakeSheet { method, _ ->
            if (method == "GET") FakeSheet.Reply(200, artistTab) else FakeSheet.Reply(200, "{}")
        }

        val failure = LikeCounter.clearArtistTrack(
            FakeSheet.signedInPrefs(),
            LikeCounter.Target("sheet-1", "me"),
            "artist-a",
            "t2",
            connect = sheet::open,
            // 2026-01-05: every row of artistTab is within 180 days of it.
            now = 1_767_571_200_000L,
        )

        assertNull(failure)
        // (me, artist-a, t2) is row 3 of artistTab: values.clear on ArtistTracks!A3:D3,
        // URL-encoded, with an empty JSON body (Sheets API v4).
        assertEquals(
            listOf(
                FakeSheet.Request("GET", "https://sheets.googleapis.com/v4/spreadsheets/sheet-1/values/ArtistTracks", ""),
                FakeSheet.Request(
                    "POST",
                    "https://sheets.googleapis.com/v4/spreadsheets/sheet-1/values/ArtistTracks%21A3%3AD3:clear",
                    "{}",
                ),
            ),
            sheet.requests,
        )
    }

    // ---- rows past 180 days (#327) -------------------------------------------------

    // 2026-09-20T00:00:00Z. EXPIRED is 181 days before it, KEPT 179.
    private val now = 1_789_862_400_000L
    private val expired = "2026-03-23T00:00:00Z"
    private val kept = "2026-03-25T00:00:00Z"
    private val base = "https://sheets.googleapis.com/v4/spreadsheets/sheet-1/values"

    /** A sheet whose every tab reads [body], and which answers a batchClear with [clearStatus]. */
    private fun sheetReading(body: String, clearStatus: Int = 200) = FakeSheet { method, url ->
        when {
            method == "GET" -> FakeSheet.Reply(200, body)
            url.endsWith("values:batchClear") -> FakeSheet.Reply(clearStatus, "{}")
            else -> FakeSheet.Reply(200, """{"updates":{"updatedRange":"Likes!A4:E4"}}""")
        }
    }

    private val likesTab = """
        {"values":[
          ["user_id","track_id","count","backfilled","updated_at"],
          ["me","t1","7","FALSE","$expired"],
          ["me","t2","4","FALSE","$kept"]
        ]}
    """.trimIndent()

    @Test
    fun `a like of a track whose row expired clears the row first and starts again at one`() {
        val sheet = sheetReading(likesTab)

        val outcome = LikeCounter.increment(
            FakeSheet.signedInPrefs(), LikeCounter.Target("sheet-1", "me"), "t1",
            connect = sheet::open, now = now,
        )

        assertEquals(LikeCounter.CountOutcome.counted(1), outcome)
        assertEquals(
            listOf(
                FakeSheet.Request("GET", "$base/Likes", ""),
                FakeSheet.Request(
                    "POST",
                    "https://sheets.googleapis.com/v4/spreadsheets/sheet-1/values:batchClear",
                    """{"ranges":["Likes!A2:D2"]}""",
                ),
                FakeSheet.Request(
                    "POST",
                    "$base/Likes:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS",
                    """{"values":[["me","t1",1,"FALSE","2026-09-20T00:00:00Z"]]}""",
                ),
            ),
            sheet.requests,
        )
    }

    @Test
    fun `a clear the sheet refuses fails the like and writes nothing`() {
        val sheet = sheetReading(likesTab, clearStatus = 503)

        val outcome = LikeCounter.increment(
            FakeSheet.signedInPrefs(), LikeCounter.Target("sheet-1", "me"), "t1",
            connect = sheet::open, now = now,
        )

        assertNull(outcome.count)
        assertEquals(503, outcome.httpCode)
        assertEquals(listOf("GET", "POST"), sheet.requests.map { it.method })
    }

    @Test
    fun `an undo of a like whose row expired clears it and lowers nothing`() {
        val sheet = sheetReading(likesTab)

        val outcome = LikeCounter.decrement(
            FakeSheet.signedInPrefs(), LikeCounter.Target("sheet-1", "me"), "t1",
            connect = sheet::open, now = now,
        )

        assertEquals(LikeCounter.CountOutcome.counted(0), outcome)
        assertEquals(listOf("GET", "POST"), sheet.requests.map { it.method })
        assertTrue(sheet.requests[1].url.endsWith("values:batchClear"))
    }

    @Test
    fun `an expired artist track is cleared and drops out of the artist's count`() {
        val sheet = sheetReading(
            """
                {"values":[
                  ["user_id","artist_id","track_id","created_at"],
                  ["me","artist-a","t-old","$expired"],
                  ["me","artist-a","t-kept","$kept"]
                ]}
            """.trimIndent(),
        )

        val outcome = LikeCounter.recordArtistTrack(
            FakeSheet.signedInPrefs(), LikeCounter.Target("sheet-1", "me"), "artist-a", "t-new",
            connect = sheet::open, now = now,
        )

        // t-kept and t-new; t-old is gone.
        assertEquals(LikeCounter.CountOutcome.counted(2), outcome)
        assertEquals(
            listOf("GET", "POST", "POST"),
            sheet.requests.map { it.method },
        )
        assertEquals("""{"ranges":["ArtistTracks!A2:C2"]}""", sheet.requests[1].body)
        assertEquals(
            """{"values":[["me","artist-a","t-new","2026-09-20T00:00:00Z"]]}""",
            sheet.requests[2].body,
        )
    }
}
