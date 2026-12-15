package com.osasuwu.like_spotify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Disconnecting Spotify deletes the user's Spotify data (#323, Terms V.8):
 * every local record holding a Spotify id at once, and the user's rows on
 * the counter sheet as soon as the sheet answers. All ids here are made up.
 */
class SpotifyDataPurgeTest {

    /** 2026-12-14T10:00:00Z. */
    private val disconnectedAt = 1_797_242_400_000L

    private fun usedPrefs(): FakeSharedPreferences = FakeSheet.signedInPrefs().apply {
        values[AppConstants.KEY_COUNTER_SPREADSHEET_ID] = "sheet-1"
        values[AppConstants.KEY_SPOTIFY_USER_ID] = "spotify-user"
        values[AppConstants.KEY_SPOTIFY_ACCESS_TOKEN] = "spotify-access"
        values[AppConstants.KEY_SPOTIFY_REFRESH_TOKEN] = "spotify-refresh"
        values[AppConstants.KEY_SPOTIFY_EXPIRES_AT] = 123L
        values[AppConstants.KEY_SPOTIFY_CLIENT_ID] = "client-1"
        values[AppConstants.KEY_TRACK_LIKE_COUNTS] = """{"sp-track":3,"ytmusic:yt-track":2}"""
        values[AppConstants.KEY_ARTIST_LIKE_COUNTS] = """{"sp-artist":4,"ytmusic:yt-artist":1}"""
        values[AppConstants.KEY_TRACK_LAST_LIKED_AT] = """{"sp-track":10,"ytmusic:yt-track":20}"""
        values[AppConstants.KEY_ARTIST_LIKED_TRACKS] =
            """{"sp-artist":["sp-track"],"ytmusic:yt-artist":["ytmusic:yt-track"]}"""
        // The dates #328 keeps beside the counters, keyed by the same ids.
        values[AppConstants.KEY_TRACK_LIKE_COUNTS_UPDATED_AT] = """{"sp-track":11,"ytmusic:yt-track":21}"""
        values[AppConstants.KEY_ARTIST_LIKE_COUNTS_UPDATED_AT] = """{"sp-artist":12,"ytmusic:yt-artist":22}"""
        values[AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT] =
            """{"sp-artist":{"sp-track":13},"ytmusic:yt-artist":{"ytmusic:yt-track":23}}"""
        values[AppConstants.KEY_FOLLOWED_ARTISTS] = """["sp-artist","ytmusic:yt-artist"]"""
        values[AppConstants.KEY_PROMOTED_TRACKS] = """["sp-track","ytmusic:yt-track"]"""
        values[AppConstants.KEY_UNDO_JOURNAL] = """[{"id":"p1","trackId":"sp-track"}]"""
        values[AppConstants.KEY_PLAYLIST_CACHE] = """{"Best":"sp-playlist"}"""
        values[AppConstants.KEY_PLAYLIST_CACHE_TIMESTAMP] = 5L
        values[AppConstants.KEY_YTM_PLAYLIST_CACHE] = """{"Best":"yt-playlist"}"""
        values[AppConstants.KEY_BACKGROUND_LOG] = """[{"targetId":"sp-track"}]"""
    }

    // ---- forgetLocal -------------------------------------------------

    @Test
    fun `a disconnect leaves no spotify id in any local store and keeps youtube music's`() {
        val prefs = usedPrefs()

        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = disconnectedAt)

        assertEquals("""{"ytmusic:yt-track":2}""", prefs.values[AppConstants.KEY_TRACK_LIKE_COUNTS])
        assertEquals("""{"ytmusic:yt-artist":1}""", prefs.values[AppConstants.KEY_ARTIST_LIKE_COUNTS])
        assertEquals("""{"ytmusic:yt-track":20}""", prefs.values[AppConstants.KEY_TRACK_LAST_LIKED_AT])
        assertEquals(
            """{"ytmusic:yt-artist":["ytmusic:yt-track"]}""",
            prefs.values[AppConstants.KEY_ARTIST_LIKED_TRACKS],
        )
        assertEquals(
            """{"ytmusic:yt-track":21}""",
            prefs.values[AppConstants.KEY_TRACK_LIKE_COUNTS_UPDATED_AT],
        )
        assertEquals(
            """{"ytmusic:yt-artist":22}""",
            prefs.values[AppConstants.KEY_ARTIST_LIKE_COUNTS_UPDATED_AT],
        )
        assertEquals(
            """{"ytmusic:yt-artist":{"ytmusic:yt-track":23}}""",
            prefs.values[AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT],
        )
        assertEquals("""["ytmusic:yt-artist"]""", prefs.values[AppConstants.KEY_FOLLOWED_ARTISTS])
        assertEquals("""["ytmusic:yt-track"]""", prefs.values[AppConstants.KEY_PROMOTED_TRACKS])
        listOf(
            AppConstants.KEY_UNDO_JOURNAL,
            AppConstants.KEY_PLAYLIST_CACHE,
            AppConstants.KEY_PLAYLIST_CACHE_TIMESTAMP,
            AppConstants.KEY_BACKGROUND_LOG,
            AppConstants.KEY_SPOTIFY_USER_ID,
            AppConstants.KEY_SPOTIFY_ACCESS_TOKEN,
            AppConstants.KEY_SPOTIFY_REFRESH_TOKEN,
            AppConstants.KEY_SPOTIFY_EXPIRES_AT,
        ).forEach { key -> assertFalse("$key is still stored", prefs.values.containsKey(key)) }
        // Not Spotify data: the client id is typed by the user, the playlist cache is YouTube Music's.
        assertEquals("client-1", prefs.values[AppConstants.KEY_SPOTIFY_CLIENT_ID])
        assertEquals("""{"Best":"yt-playlist"}""", prefs.values[AppConstants.KEY_YTM_PLAYLIST_CACHE])
    }

    @Test
    fun `a disconnect with a counter sheet leaves the user's rows pending deletion`() {
        val prefs = usedPrefs()

        val pending = SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = disconnectedAt)

        assertTrue(pending)
        assertEquals(
            // The sheet is the one the rows were on at the disconnect.
            listOf(SpotifyDataPurge.Pending("spotify-user", disconnectedAt, "sheet-1")),
            SpotifyDataPurge.pending(prefs),
        )
    }

    @Test
    fun `the id dart passes wins over the cached one`() {
        val prefs = usedPrefs()

        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = "from-dart", nowMillis = disconnectedAt)

        assertEquals(listOf("from-dart"), SpotifyDataPurge.pending(prefs).map { it.userId })
    }

    @Test
    fun `nothing is pending without a counter sheet or without a user id`() {
        val noSheet = usedPrefs().apply { values.remove(AppConstants.KEY_COUNTER_SPREADSHEET_ID) }
        assertFalse(SpotifyDataPurge.forgetLocal(noSheet, spotifyUserId = null, nowMillis = disconnectedAt))
        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(noSheet))

        val noUser = usedPrefs().apply { values.remove(AppConstants.KEY_SPOTIFY_USER_ID) }
        assertFalse(SpotifyDataPurge.forgetLocal(noUser, spotifyUserId = null, nowMillis = disconnectedAt))
        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(noUser))
    }

    @Test
    fun `a second account's disconnect queues behind the first`() {
        val prefs = usedPrefs()
        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = "first", nowMillis = 1L)

        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = "second", nowMillis = 2L)

        assertEquals(
            listOf(
                SpotifyDataPurge.Pending("first", 1L, "sheet-1"),
                SpotifyDataPurge.Pending("second", 2L, "sheet-1"),
            ),
            SpotifyDataPurge.pending(prefs),
        )
    }

    @Test
    fun `a blank sheet setting is no sheet, so nothing is owed on one`() {
        val blank = usedPrefs().apply { values[AppConstants.KEY_COUNTER_SPREADSHEET_ID] = "  " }

        assertFalse(SpotifyDataPurge.forgetLocal(blank, spotifyUserId = null, nowMillis = disconnectedAt))
        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(blank))
    }

    @Test
    fun `each disconnect is counted`() {
        val prefs = usedPrefs()
        val before = SpotifyDataPurge.disconnects(prefs)

        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = 1L)
        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = 2L)

        assertEquals(before + 2, SpotifyDataPurge.disconnects(prefs))
    }

    // ---- A like job already running at the disconnect -------------------

    @Test
    fun `a write a running job makes after the disconnect is dropped`() {
        val prefs = usedPrefs()
        val job = SpotifyDataPurge.guarded(prefs, SpotifyDataPurge.disconnects(prefs))

        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = disconnectedAt)
        // What a like in flight still does: refresh its token, cache the user
        // id, count the like, by apply and by commit.
        job.edit()
            .putString(AppConstants.KEY_SPOTIFY_ACCESS_TOKEN, "refreshed-access")
            .putString(AppConstants.KEY_SPOTIFY_REFRESH_TOKEN, "refreshed-refresh")
            .apply()
        val committed = job.edit().putString(AppConstants.KEY_SPOTIFY_USER_ID, "spotify-user").commit()
        LocalCounters.increment(job, LocalCounters.Kind.TRACK, "sp-track")
        LocalCounters.recordArtistTrack(job, "sp-artist", "sp-track")

        assertFalse(committed)
        assertFalse(prefs.values.containsKey(AppConstants.KEY_SPOTIFY_ACCESS_TOKEN))
        assertFalse(prefs.values.containsKey(AppConstants.KEY_SPOTIFY_REFRESH_TOKEN))
        assertFalse(prefs.values.containsKey(AppConstants.KEY_SPOTIFY_USER_ID))
        assertEquals("""{"ytmusic:yt-track":2}""", prefs.values[AppConstants.KEY_TRACK_LIKE_COUNTS])
        assertEquals(
            """{"ytmusic:yt-artist":["ytmusic:yt-track"]}""",
            prefs.values[AppConstants.KEY_ARTIST_LIKED_TRACKS],
        )
    }

    @Test
    fun `a job's writes before any disconnect go through`() {
        val prefs = usedPrefs()
        val job = SpotifyDataPurge.guarded(prefs, SpotifyDataPurge.disconnects(prefs))

        job.edit().putString(AppConstants.KEY_SPOTIFY_ACCESS_TOKEN, "refreshed-access").apply()
        val committed = job.edit().remove(AppConstants.KEY_PLAYLIST_CACHE).commit()

        assertTrue(committed)
        assertEquals("refreshed-access", prefs.values[AppConstants.KEY_SPOTIFY_ACCESS_TOKEN])
        assertFalse(prefs.values.containsKey(AppConstants.KEY_PLAYLIST_CACHE))
    }

    @Test
    fun `a job that began after the disconnect writes as usual`() {
        val prefs = usedPrefs()
        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = disconnectedAt)
        // The user connected again: a like from then on is new data.
        val job = SpotifyDataPurge.guarded(prefs, SpotifyDataPurge.disconnects(prefs))

        job.edit().putString(AppConstants.KEY_SPOTIFY_USER_ID, "spotify-user").apply()

        assertEquals("spotify-user", prefs.values[AppConstants.KEY_SPOTIFY_USER_ID])
    }

    @Test
    fun `a running job's sheet rows are owed again, on the sheet it wrote to`() {
        val prefs = pendingPrefs()
        val later = disconnectedAt + 30_000L

        SpotifyDataPurge.owe(prefs, userId = "spotify-user", spreadsheetId = "sheet-1", nowMillis = later)

        assertEquals(
            listOf(
                SpotifyDataPurge.Pending("spotify-user", disconnectedAt, "sheet-1"),
                SpotifyDataPurge.Pending("spotify-user", later, "sheet-1"),
            ),
            SpotifyDataPurge.pending(prefs),
        )
    }

    // ---- A sheet write on the wire at the disconnect (#340) ------------

    @Test
    fun `a sheet write that was on the wire at a disconnect owes the user's rows when it ends`() {
        val prefs = usedPrefs()
        val write = SpotifyDataPurge.beginSheetWrite(prefs, "spotify-user", "sheet-1", nowMillis = disconnectedAt - 1_000L)
        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = disconnectedAt)
        val ended = disconnectedAt + 4_000L

        val owed = SpotifyDataPurge.endSheetWrite(prefs, write, nowMillis = ended)

        assertTrue(owed)
        assertEquals(
            listOf(
                SpotifyDataPurge.Pending("spotify-user", disconnectedAt, "sheet-1"),
                SpotifyDataPurge.Pending("spotify-user", ended, "sheet-1"),
            ),
            SpotifyDataPurge.pending(prefs),
        )
        assertEquals(emptyList<SpotifyDataPurge.SheetWrite>(), SpotifyDataPurge.sheetWrites(prefs))
    }

    @Test
    fun `a sheet write with no disconnect meanwhile owes nothing and leaves no note`() {
        val prefs = usedPrefs()
        val write = SpotifyDataPurge.beginSheetWrite(prefs, "spotify-user", "sheet-1", nowMillis = 1L)

        assertFalse(SpotifyDataPurge.endSheetWrite(prefs, write, nowMillis = 2L))

        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(prefs))
        assertEquals(emptyList<SpotifyDataPurge.SheetWrite>(), SpotifyDataPurge.sheetWrites(prefs))
    }

    @Test
    fun `a job that began before the disconnect owes the sheet write it starts after it`() {
        val prefs = usedPrefs()
        val jobSaw = SpotifyDataPurge.disconnects(prefs)
        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = disconnectedAt)

        val write = SpotifyDataPurge.beginSheetWrite(
            prefs, "spotify-user", "sheet-1", nowMillis = disconnectedAt + 1L, seenDisconnects = jobSaw,
        )

        assertTrue(SpotifyDataPurge.endSheetWrite(prefs, write, nowMillis = disconnectedAt + 2L))
    }

    @Test
    fun `a write left noted by a process that died is owed at the next start, up to the longest a write runs`() {
        val prefs = usedPrefs()
        val startedAt = disconnectedAt - 1_000L
        SpotifyDataPurge.beginSheetWrite(prefs, "spotify-user", "sheet-1", nowMillis = startedAt, process = "killed")
        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = disconnectedAt)

        val owed = SpotifyDataPurge.recoverSheetWrites(prefs, nowMillis = disconnectedAt + 86_400_000L, process = "next")

        assertTrue(owed)
        assertEquals(
            listOf(
                SpotifyDataPurge.Pending("spotify-user", disconnectedAt, "sheet-1"),
                // Not up to now: a like made after connecting again is new data.
                SpotifyDataPurge.Pending("spotify-user", startedAt + 600_000L, "sheet-1"),
            ),
            SpotifyDataPurge.pending(prefs),
        )
        assertEquals(emptyList<SpotifyDataPurge.SheetWrite>(), SpotifyDataPurge.sheetWrites(prefs))
    }

    @Test
    fun `a write left noted by a process that died with no disconnect since is only dropped`() {
        val prefs = usedPrefs()
        SpotifyDataPurge.beginSheetWrite(prefs, "spotify-user", "sheet-1", nowMillis = 1L, process = "killed")

        assertFalse(SpotifyDataPurge.recoverSheetWrites(prefs, nowMillis = 2L, process = "next"))

        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(prefs))
        assertEquals(emptyList<SpotifyDataPurge.SheetWrite>(), SpotifyDataPurge.sheetWrites(prefs))
    }

    @Test
    fun `a write still on the wire in this process is left to end itself`() {
        val prefs = usedPrefs()
        SpotifyDataPurge.beginSheetWrite(prefs, "spotify-user", "sheet-1", nowMillis = 1L, process = "this")
        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = disconnectedAt)

        assertFalse(SpotifyDataPurge.recoverSheetWrites(prefs, nowMillis = disconnectedAt + 1L, process = "this"))

        assertEquals(listOf("spotify-user"), SpotifyDataPurge.sheetWrites(prefs).map { it.userId })
        assertEquals(1, SpotifyDataPurge.pending(prefs).size)
    }

    @Test
    fun `a job's log line reaches the app only if no disconnect came since the job began`() {
        val prefs = usedPrefs()
        val jobSaw = SpotifyDataPurge.disconnects(prefs)

        assertFalse(SpotifyDataPurge.isStale(prefs, jobSaw))
        // Lines from the listener and YouTube Music carry no count.
        assertFalse(SpotifyDataPurge.isStale(prefs, null))
        SpotifyDataPurge.forgetLocal(prefs, spotifyUserId = null, nowMillis = disconnectedAt)
        assertTrue(SpotifyDataPurge.isStale(prefs, jobSaw))
    }

    // ---- userRows -------------------------------------------------

    @Test
    fun `the user's live rows up to the disconnect are picked, by sheet row number`() {
        val likes = """{"values":[
            ["user_id","track_id","count","backfilled","updated_at"],
            ["spotify-user","t1","3","FALSE","2026-12-01T00:00:00Z"],
            ["other-user","t1","1","FALSE","2026-12-01T00:00:00Z"],
            ["","","","","2026-06-01T00:00:00Z"],
            ["spotify-user","t2","1","FALSE","2026-12-14T10:00:00Z"],
            ["spotify-user","t3","1","FALSE","2026-12-14T10:00:01Z"],
            ["spotify-user","t4","1","FALSE","not a time"]
        ]}"""

        // Row 6 was written after the disconnect: a like made once the user
        // connected again, which is not the data being deleted. A row with no
        // readable time is cleared: it is the user's, and cannot be dated.
        assertEquals(listOf(2, 5, 7), SpotifyDataPurge.userRows(likes, "spotify-user", 4, disconnectedAt))
    }

    @Test
    fun `an unreadable or empty tab has no rows`() {
        assertEquals(emptyList<Int>(), SpotifyDataPurge.userRows(null, "spotify-user", 4, disconnectedAt))
        assertEquals(emptyList<Int>(), SpotifyDataPurge.userRows("{}", "spotify-user", 4, disconnectedAt))
    }

    // ---- runPending -------------------------------------------------

    private val likesTab = """{"values":[
        ["user_id","track_id","count","backfilled","updated_at"],
        ["other-user","t1","1","FALSE","2026-12-01T00:00:00Z"],
        ["spotify-user","t1","3","FALSE","2026-12-01T00:00:00Z"]
    ]}"""

    private val artistTab = """{"values":[
        ["user_id","artist_id","track_id","created_at"],
        ["spotify-user","a1","t1","2026-12-01T00:00:00Z"],
        ["spotify-user","a1","t2","2026-12-02T00:00:00Z"],
        ["other-user","a1","t1","2026-12-01T00:00:00Z"]
    ]}"""

    private fun pendingPrefs(): FakeSharedPreferences = usedPrefs().also {
        SpotifyDataPurge.forgetLocal(it, spotifyUserId = null, nowMillis = disconnectedAt)
    }

    @Test
    fun `a reachable sheet gets one batch clear of the user's id cells, and nothing stays pending`() {
        val prefs = pendingPrefs()
        val sheet = FakeSheet { method, url ->
            when {
                method == "GET" && url.endsWith("/values/Likes") -> FakeSheet.Reply(200, likesTab)
                method == "GET" && url.endsWith("/values/ArtistTracks") -> FakeSheet.Reply(200, artistTab)
                else -> FakeSheet.Reply(200, "{}")
            }
        }

        val done = SpotifyDataPurge.runPending(prefs, connect = sheet::open)

        assertTrue(done)
        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(prefs))
        // The tombstone convention of #321: every cell left of the timestamp
        // is cleared, the timestamp stays, so no row moves (values:batchClear,
        // Sheets API v4).
        assertEquals(
            FakeSheet.Request(
                "POST",
                "https://sheets.googleapis.com/v4/spreadsheets/sheet-1/values:batchClear",
                """{"ranges":["Likes!A3:D3","ArtistTracks!A2:C2","ArtistTracks!A3:C3"]}""",
            ),
            sheet.requests.last(),
        )
        assertEquals(3, sheet.requests.size)
    }

    @Test
    fun `an unreachable sheet keeps the deletion pending and clears nothing`() {
        val prefs = pendingPrefs()
        val sheet = FakeSheet { _, _ -> FakeSheet.Reply(503) }

        val done = SpotifyDataPurge.runPending(prefs, connect = sheet::open)

        assertFalse(done)
        assertEquals(listOf("spotify-user"), SpotifyDataPurge.pending(prefs).map { it.userId })
        assertTrue(sheet.requests.none { it.method == "POST" })
    }

    @Test
    fun `a refused batch clear keeps the deletion pending`() {
        val prefs = pendingPrefs()
        val sheet = FakeSheet { method, url ->
            when {
                method == "GET" && url.endsWith("/values/Likes") -> FakeSheet.Reply(200, likesTab)
                method == "GET" -> FakeSheet.Reply(200, artistTab)
                else -> FakeSheet.Reply(403)
            }
        }

        assertFalse(SpotifyDataPurge.runPending(prefs, connect = sheet::open))
        assertEquals(listOf("spotify-user"), SpotifyDataPurge.pending(prefs).map { it.userId })
    }

    @Test
    fun `a sheet with no ArtistTracks tab still has its Likes rows cleared`() {
        val prefs = pendingPrefs()
        val sheet = FakeSheet { method, url ->
            when {
                method == "GET" && url.endsWith("/values/Likes") -> FakeSheet.Reply(200, likesTab)
                method == "GET" -> FakeSheet.Reply(400)
                else -> FakeSheet.Reply(200, "{}")
            }
        }

        assertTrue(SpotifyDataPurge.runPending(prefs, connect = sheet::open))
        assertEquals("""{"ranges":["Likes!A3:D3"]}""", sheet.requests.last().body)
    }

    @Test
    fun `a sheet holding none of the user's rows is done without a write`() {
        val prefs = pendingPrefs()
        val empty = """{"values":[["user_id"]]}"""
        val sheet = FakeSheet { _, _ -> FakeSheet.Reply(200, empty) }

        assertTrue(SpotifyDataPurge.runPending(prefs, connect = sheet::open))
        assertTrue(sheet.requests.none { it.method == "POST" })
    }

    /** A sheet API that knows only [sheetId]; any other spreadsheet is not found. */
    private fun answering(sheetId: String) = FakeSheet { method, url ->
        when {
            !url.contains("/spreadsheets/$sheetId/") -> FakeSheet.Reply(404)
            method == "GET" && url.endsWith("/values/Likes") -> FakeSheet.Reply(200, likesTab)
            method == "GET" && url.endsWith("/values/ArtistTracks") -> FakeSheet.Reply(200, artistTab)
            else -> FakeSheet.Reply(200, "{}")
        }
    }

    @Test
    fun `a sheet changed after the disconnect does not move the deletion`() {
        val prefs = pendingPrefs().apply { values[AppConstants.KEY_COUNTER_SPREADSHEET_ID] = "sheet-2" }
        val sheet = answering("sheet-1")

        assertTrue(SpotifyDataPurge.runPending(prefs, connect = sheet::open))
        assertTrue(sheet.requests.isNotEmpty())
        assertTrue(sheet.requests.all { it.url.contains("/spreadsheets/sheet-1/") })
        assertTrue(sheet.requests.any { it.method == "POST" })
    }

    @Test
    fun `a sheet removed from the settings after the disconnect still has the rows cleared`() {
        val prefs = pendingPrefs().apply { values.remove(AppConstants.KEY_COUNTER_SPREADSHEET_ID) }
        val sheet = answering("sheet-1")

        assertTrue(SpotifyDataPurge.runPending(prefs, connect = sheet::open))
        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(prefs))
        assertEquals(
            "https://sheets.googleapis.com/v4/spreadsheets/sheet-1/values:batchClear",
            sheet.requests.last().url,
        )
    }

    @Test
    fun `a sheet that is gone took the rows with it, so nothing stays pending`() {
        val prefs = pendingPrefs()
        val sheet = FakeSheet { _, _ -> FakeSheet.Reply(404) }

        assertTrue(SpotifyDataPurge.runPending(prefs, connect = sheet::open))
        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(prefs))
        assertTrue(sheet.requests.none { it.method == "POST" })
    }

    @Test
    fun `an entry that names no sheet goes to the configured one`() {
        val prefs = usedPrefs().apply {
            values[SpotifyDataPurge.KEY_PENDING] = """[{"userId":"spotify-user","at":$disconnectedAt}]"""
        }
        val sheet = answering("sheet-1")

        assertTrue(SpotifyDataPurge.runPending(prefs, connect = sheet::open))
        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(prefs))
        assertTrue(sheet.requests.any { it.method == "POST" })
    }

    @Test
    fun `an entry that names no sheet, with none configured, has nothing to clear`() {
        val prefs = usedPrefs().apply {
            values.remove(AppConstants.KEY_COUNTER_SPREADSHEET_ID)
            values[SpotifyDataPurge.KEY_PENDING] = """[{"userId":"spotify-user","at":$disconnectedAt}]"""
        }
        val sheet = FakeSheet { _, _ -> FakeSheet.Reply(500) }

        assertTrue(SpotifyDataPurge.runPending(prefs, connect = sheet::open))
        assertEquals(emptyList<SpotifyDataPurge.Pending>(), SpotifyDataPurge.pending(prefs))
        assertNull(sheet.requests.firstOrNull())
    }

    @Test
    fun `with nothing pending there is nothing to do`() {
        val sheet = FakeSheet { _, _ -> FakeSheet.Reply(500) }

        assertTrue(SpotifyDataPurge.runPending(usedPrefs(), connect = sheet::open))
        assertNull(sheet.requests.firstOrNull())
    }
}
