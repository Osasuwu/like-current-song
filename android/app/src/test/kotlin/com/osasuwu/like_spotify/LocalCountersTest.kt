package com.osasuwu.like_spotify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * [LocalCounters] keeps its JSON shaping separate from the SharedPreferences
 * shell exactly so the shaping can be tested here, where the suite is plain
 * JUnit with no Robolectric. The counting, the merge rule and the degradation
 * on unreadable storage all live in the pure half; only the shell is untested.
 */
class LocalCountersTest {

    // ---- Kind.fromId -------------------------------------------------

    @Test
    fun `the two kinds map to their own stores`() {
        assertEquals(LocalCounters.Kind.TRACK, LocalCounters.Kind.fromId("track"))
        assertEquals(LocalCounters.Kind.ARTIST, LocalCounters.Kind.fromId("artist"))
        assertEquals(AppConstants.KEY_TRACK_LIKE_COUNTS, LocalCounters.Kind.TRACK.prefsKey)
        assertEquals(AppConstants.KEY_ARTIST_LIKE_COUNTS, LocalCounters.Kind.ARTIST.prefsKey)
    }

    @Test
    fun `an unknown kind is not guessed at`() {
        assertNull(LocalCounters.Kind.fromId("album"))
        assertNull(LocalCounters.Kind.fromId(""))
        assertNull(LocalCounters.Kind.fromId(null))
    }

    // ---- parseCounts / encode -------------------------------------------------

    @Test
    fun `counts survive a round trip through storage`() {
        val counts = mapOf("t1" to 3, "t2" to 1)
        assertEquals(counts, LocalCounters.parseCounts(LocalCounters.encode(counts)))
    }

    @Test
    fun `nothing stored yet reads as no counts`() {
        assertEquals(emptyMap<String, Int>(), LocalCounters.parseCounts(null))
    }

    @Test
    fun `unreadable stored counts degrade to empty instead of throwing`() {
        assertEquals(emptyMap<String, Int>(), LocalCounters.parseCounts("{\"t1\":2"))
        assertEquals(emptyMap<String, Int>(), LocalCounters.parseCounts("[1,2,3]"))
        assertEquals(emptyMap<String, Int>(), LocalCounters.parseCounts(""))
    }

    // ---- incremented -------------------------------------------------

    @Test
    fun `a track counted for the first time lands on one`() {
        assertEquals(mapOf("t1" to 1), LocalCounters.incremented(null, "t1"))
        assertEquals(mapOf("t1" to 1), LocalCounters.incremented("{}", "t1"))
    }

    @Test
    fun `a track counted before goes one higher`() {
        assertEquals(mapOf("t1" to 5), LocalCounters.incremented("""{"t1":4}""", "t1"))
    }

    @Test
    fun `counting one id leaves the others alone`() {
        val updated = LocalCounters.incremented("""{"t1":4,"t2":9}""", "t1")
        assertEquals(mapOf("t1" to 5, "t2" to 9), updated)
    }

    // ---- parseTimestamps -------------------------------------------------

    @Test
    fun `timestamps survive a round trip at millisecond width`() {
        // Past Int range on purpose: epoch millis overflow a 32-bit count.
        val stamps = mapOf("t1" to 1_758_499_200_000L)
        assertEquals(stamps, LocalCounters.parseTimestamps(LocalCounters.encode(stamps)))
    }

    @Test
    fun `unreadable stored timestamps degrade to empty instead of throwing`() {
        assertEquals(emptyMap<String, Long>(), LocalCounters.parseTimestamps("not json at all"))
    }

    // ---- summed -------------------------------------------------

    @Test
    fun `likes counted in the two old stores add up`() {
        // The whole point of the migration: three likes in the app and two on
        // the media button were five likes, counted into stores that could not
        // see each other. Keeping the larger would throw two of them away.
        assertEquals(
            mapOf("t1" to 5),
            LocalCounters.summed(existing = mapOf("t1" to 2), incoming = mapOf("t1" to 3)),
        )
    }

    @Test
    fun `an id only one store ever saw arrives at its own count`() {
        assertEquals(
            mapOf("t1" to 7, "t2" to 4),
            LocalCounters.summed(existing = mapOf("t1" to 7), incoming = mapOf("t2" to 4)),
        )
    }

    @Test
    fun `nothing to fold in leaves the stored counts untouched`() {
        val existing = mapOf("t1" to 7)
        assertEquals(existing, LocalCounters.summed(existing, emptyMap()))
        assertEquals(existing, LocalCounters.summed(emptyMap(), existing))
    }

    // ---- merged -------------------------------------------------

    @Test
    fun `merging timestamps keeps the later like`() {
        // A track has only ever been last liked once, so these take the later
        // rather than adding -- the one map the fold does not sum.
        assertEquals(
            mapOf("t1" to 200L, "t2" to 500L),
            LocalCounters.merged(
                existing = mapOf("t1" to 200L, "t2" to 100L),
                incoming = mapOf("t1" to 150L, "t2" to 500L),
            ),
        )
    }

    @Test
    fun `merging no timestamps in leaves the stored ones untouched`() {
        val existing = mapOf("t1" to 200L)
        assertEquals(existing, LocalCounters.merged(existing, emptyMap()))
    }

    // ---- numbersFrom -------------------------------------------------

    @Test
    fun `channel counts arrive at either integer width`() {
        assertEquals(
            mapOf("t1" to 3L, "t2" to 1_758_499_200_000L),
            LocalCounters.numbersFrom(mapOf("t1" to 3, "t2" to 1_758_499_200_000L)),
        )
    }

    @Test
    fun `entries that are not a count are dropped, not guessed at`() {
        assertEquals(
            mapOf("t1" to 3L),
            LocalCounters.numbersFrom(mapOf("t1" to 3, "t2" to "four", "t3" to null, 7 to 9)),
        )
        assertEquals(emptyMap<String, Long>(), LocalCounters.numbersFrom(null))
    }

    // ---- parseIds / encodeIds -------------------------------------------------

    @Test
    fun `the followed-artist set survives a round trip`() {
        val followed = setOf("artist-1", "artist-2", "ytmusic:UC123")
        assertEquals(followed, LocalCounters.parseIds(LocalCounters.encodeIds(followed)))
    }

    @Test
    fun `no artist followed yet reads as an empty set`() {
        assertEquals(emptySet<String>(), LocalCounters.parseIds(null))
        assertEquals(emptySet<String>(), LocalCounters.parseIds("[]"))
    }

    @Test
    fun `an unreadable followed set degrades to empty instead of throwing`() {
        assertEquals(emptySet<String>(), LocalCounters.parseIds("""["a", """))
        assertEquals(emptySet<String>(), LocalCounters.parseIds("""{"a":1}"""))
    }

    @Test
    fun `adding an artist already in the set is not a second entry`() {
        val followed = LocalCounters.parseIds("""["artist-1"]""") + "artist-1"
        assertEquals(setOf("artist-1"), followed)
        assertTrue("artist-1" in LocalCounters.parseIds(LocalCounters.encodeIds(followed)))
    }

    // ---- shouldFollow -------------------------------------------------

    @Test
    fun `an artist short of the threshold is not followed`() {
        assertFalse(LocalCounters.shouldFollow(4, 5, emptySet(), "artist-1"))
    }

    @Test
    fun `an artist exactly on the threshold is followed`() {
        assertTrue(LocalCounters.shouldFollow(5, 5, emptySet(), "artist-1"))
    }

    @Test
    fun `a count that jumped past the threshold still follows`() {
        // The case `==` could not serve, and the whole of #197: a like counted
        // in the store this one could not see, or the one-time merge landing a
        // count past the threshold, left the artist unfollowed forever.
        assertTrue(LocalCounters.shouldFollow(9, 5, emptySet(), "artist-1"))
    }

    @Test
    fun `an artist already followed is not followed again`() {
        // What keeps `>=` from re-following on every later like.
        assertFalse(LocalCounters.shouldFollow(9, 5, setOf("artist-1"), "artist-1"))
    }

    @Test
    fun `being followed says nothing about the artist beside it`() {
        assertTrue(LocalCounters.shouldFollow(5, 5, setOf("artist-1"), "artist-2"))
    }

    @Test
    fun `the namespaced key a youtube channel is stored under is matched whole`() {
        // YouTube Music ids share the map with Spotify's under a `ytmusic:`
        // prefix, so the bare id must not match the namespaced entry.
        assertFalse(LocalCounters.shouldFollow(5, 5, setOf("ytmusic:UC123"), "ytmusic:UC123"))
        assertTrue(LocalCounters.shouldFollow(5, 5, setOf("ytmusic:UC123"), "UC123"))
    }

    // ---- shouldPromote (#245) -------------------------------------------------

    @Test
    fun `a track short of the threshold is not promoted`() {
        assertFalse(LocalCounters.shouldPromote(2, 3, emptySet(), "trk-a"))
    }

    @Test
    fun `a track exactly on the threshold is promoted`() {
        assertTrue(LocalCounters.shouldPromote(3, 3, emptySet(), "trk-a"))
    }

    @Test
    fun `a count that landed past the threshold still promotes`() {
        // The case `==` could not serve: a lowered threshold, or likes
        // counted on another device through the shared sheet.
        assertTrue(LocalCounters.shouldPromote(8, 3, emptySet(), "trk-a"))
    }

    @Test
    fun `a track already promoted is not promoted again`() {
        assertFalse(LocalCounters.shouldPromote(8, 3, setOf("trk-a"), "trk-a"))
    }

    @Test
    fun `being promoted says nothing about the track beside it`() {
        assertTrue(LocalCounters.shouldPromote(3, 3, setOf("trk-a"), "trk-b"))
    }

    @Test
    fun `a promoted track survives a round trip through storage`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.markTrackPromoted(prefs, "trk-a")
        LocalCounters.markTrackPromoted(prefs, "ytmusic:vid")
        assertEquals(setOf("trk-a", "ytmusic:vid"), LocalCounters.promotedTracks(prefs))
        assertEquals(emptySet<String>(), LocalCounters.followedArtists(prefs))
    }

    // ---- recordArtistTrack (#243) -------------------------------------------------

    @Test
    fun `liking one track again is still one distinct track for its artist`() {
        val prefs = FakeSharedPreferences()
        assertEquals(1, LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a"))
        assertEquals(1, LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a"))
        assertEquals(1, LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a"))
    }

    @Test
    fun `each distinct track counts once, per artist`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a")
        assertEquals(2, LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-b"))
        assertEquals(1, LocalCounters.recordArtistTrack(prefs, "artist-2", "trk-a"))
        assertEquals(3, LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-c"))
    }

    @Test
    fun `old like counts give an upgraded install no distinct tracks`() {
        // AC4: the like tally a past version counted is not a track count, so
        // it seeds nothing -- the set starts empty whatever the tally says.
        val prefs = FakeSharedPreferences()
        prefs.values[AppConstants.KEY_ARTIST_LIKE_COUNTS] = """{"artist-1":40}"""
        assertEquals(1, LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a"))
    }

    @Test
    fun `unreadable stored artist tracks degrade to empty instead of throwing`() {
        val prefs = FakeSharedPreferences()
        prefs.values[AppConstants.KEY_ARTIST_LIKED_TRACKS] = """{"artist-1":["trk-a", """
        assertEquals(1, LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-b"))
    }

    // ---- artistFollowCount (#243) -------------------------------------------------

    @Test
    fun `without a sheet the follow count is the distinct-track count`() {
        val prefs = FakeSharedPreferences()
        repeat(4) { LocalCounters.artistFollowCount(prefs, "artist-1", "trk-a") { null } }
        assertEquals(1, LocalCounters.artistFollowCount(prefs, "artist-1", "trk-a") { null })
        assertEquals(2, LocalCounters.artistFollowCount(prefs, "artist-1", "trk-b") { null })
    }

    @Test
    fun `the sheet's answer is the follow count when there is one`() {
        val prefs = FakeSharedPreferences()
        assertEquals(7, LocalCounters.artistFollowCount(prefs, "artist-1", "trk-a") { 7 })
    }

    @Test
    fun `a track the sheet counted is still recorded on this device`() {
        // So losing the sheet later falls back on a set that is short, never
        // inflated.
        val prefs = FakeSharedPreferences()
        LocalCounters.artistFollowCount(prefs, "artist-1", "trk-a") { 7 }
        assertEquals(2, LocalCounters.artistFollowCount(prefs, "artist-1", "trk-b") { null })
    }

    @Test
    fun `only a track new to the artist is reported as added`() {
        // The undo journal (#273) records the leg from this, so a track the
        // artist already had is never taken away by an undo.
        val prefs = FakeSharedPreferences()
        val added = mutableListOf<String>()
        LocalCounters.artistFollowCount(prefs, "artist-1", "trk-a", onAdded = { added += "trk-a" }) { null }
        LocalCounters.artistFollowCount(prefs, "artist-1", "trk-a", onAdded = { added += "trk-a again" }) { null }
        LocalCounters.artistFollowCount(prefs, "artist-1", "trk-b", onAdded = { added += "trk-b" }) { 7 }
        assertEquals(listOf("trk-a", "trk-b"), added)
    }

    // ---- undo of the artist legs (#273) -------------------------------------------------

    @Test
    fun `an undone track leaves the artist's other tracks and other artists alone`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a")
        LocalCounters.recordArtistTrack(prefs, "artist-2", "trk-b")
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-b")

        LocalCounters.forgetArtistTrack(prefs, "artist-1", "trk-b")

        assertEquals(
            mapOf("artist-1" to setOf("trk-a"), "artist-2" to setOf("trk-b")),
            LocalCounters.parseArtistTracks(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS, null)),
        )
    }

    @Test
    fun `an undone follow forgets only that artist`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.markArtistFollowed(prefs, "artist-1")
        LocalCounters.markArtistFollowed(prefs, "artist-2")

        LocalCounters.forgetFollowed(prefs, "artist-1")

        assertEquals(setOf("artist-2"), LocalCounters.followedArtists(prefs))
    }

    // ---- restoreLikedAt (#267) -------------------------------------------------

    @Test
    fun `an undone first like leaves the track never liked`() {
        // The cooldown reads this stamp, so a stamp left behind would skip
        // the next like of the track the user just undid.
        val prefs = FakeSharedPreferences()
        LocalCounters.recordLikedAt(prefs, "trk-b", 500L)
        LocalCounters.recordLikedAt(prefs, "trk-a", 1_000L)
        LocalCounters.restoreLikedAt(prefs, "trk-a", null)
        assertNull(LocalCounters.lastLikedAt(prefs, "trk-a"))
        assertEquals(500L, LocalCounters.lastLikedAt(prefs, "trk-b"))
    }

    @Test
    fun `an undone repeat like puts back the like before it`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.recordLikedAt(prefs, "trk-a", 1_000L)
        LocalCounters.recordLikedAt(prefs, "trk-a", 9_000L)
        LocalCounters.restoreLikedAt(prefs, "trk-a", 1_000L)
        assertEquals(1_000L, LocalCounters.lastLikedAt(prefs, "trk-a"))
    }

    // ---- decrement (#272) -------------------------------------------------

    @Test
    fun `an undone like takes the track's count back to what it was, and only that track's`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.increment(prefs, LocalCounters.Kind.TRACK, "trk-b")
        repeat(3) { LocalCounters.increment(prefs, LocalCounters.Kind.TRACK, "trk-a") }

        assertEquals(2, LocalCounters.decrement(prefs, LocalCounters.Kind.TRACK, "trk-a"))
        assertEquals(2, LocalCounters.count(prefs, LocalCounters.Kind.TRACK, "trk-a"))
        assertEquals(1, LocalCounters.count(prefs, LocalCounters.Kind.TRACK, "trk-b"))
    }

    @Test
    fun `an undone first like leaves the track uncounted`() {
        // Not a stored zero: a track the user never kept a like of has no
        // entry, the same as before the press.
        val prefs = FakeSharedPreferences()
        LocalCounters.increment(prefs, LocalCounters.Kind.TRACK, "trk-a")

        assertEquals(0, LocalCounters.decrement(prefs, LocalCounters.Kind.TRACK, "trk-a"))
        assertFalse(LocalCounters.counts(prefs, LocalCounters.Kind.TRACK).containsKey("trk-a"))
    }

    @Test
    fun `lowering a track that has no count leaves it at zero, never below`() {
        val prefs = FakeSharedPreferences()

        assertEquals(0, LocalCounters.decrement(prefs, LocalCounters.Kind.TRACK, "trk-a"))
        assertEquals(emptyMap<String, Int>(), LocalCounters.counts(prefs, LocalCounters.Kind.TRACK))
    }

    // ---- retention (#328) -------------------------------------------------
    //
    // Every local entry lives 180 days after the last like (or undo) that
    // touched it. The oracle is written in days, not taken from
    // CounterSheetSchema, so a wrong constant goes red here.

    private val day = 86_400_000L

    // 2026-09-20T00:00:00Z, the "now" the CounterRetention tests use.
    private val t0 = 1_789_862_400_000L

    private fun stamps(prefs: FakeSharedPreferences, key: String): Map<String, Long> =
        LocalCounters.parseTimestamps(prefs.getString(key, null))

    private fun artistTracks(prefs: FakeSharedPreferences): Map<String, Set<String>> =
        LocalCounters.parseArtistTracks(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS, null))

    private fun artistTrackStamps(prefs: FakeSharedPreferences): Map<String, Map<String, Long>> =
        LocalCounters.parseArtistTrackStamps(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT, null))

    @Test
    fun `a count untouched for more than 180 days is gone after a sweep, a fresher one stays, for both kinds`() {
        LocalCounters.Kind.values().forEach { kind ->
            val prefs = FakeSharedPreferences()
            LocalCounters.increment(prefs, kind, "id-old", now = t0)
            LocalCounters.increment(prefs, kind, "id-new", now = t0 + 100 * day)

            LocalCounters.expire(prefs, t0 + 181 * day)

            assertEquals(kind.name, mapOf("id-new" to 1), LocalCounters.counts(prefs, kind))
            // The date map holds ids too, so the expired one leaves it as well.
            assertEquals(kind.name, mapOf("id-new" to t0 + 100 * day), stamps(prefs, kind.stampsKey))
        }
    }

    @Test
    fun `a count lives 180 days from its last like, not its first`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.increment(prefs, LocalCounters.Kind.TRACK, "trk-a", now = t0)
        LocalCounters.increment(prefs, LocalCounters.Kind.TRACK, "trk-a", now = t0 + 150 * day)

        LocalCounters.expire(prefs, t0 + 329 * day)
        assertEquals(2, LocalCounters.count(prefs, LocalCounters.Kind.TRACK, "trk-a"))

        LocalCounters.expire(prefs, t0 + 331 * day)
        assertEquals(0, LocalCounters.count(prefs, LocalCounters.Kind.TRACK, "trk-a"))
    }

    @Test
    fun `an undo is an update, so it dates the count it leaves`() {
        // The sheet's decrement rewrites updated_at too (#327).
        val prefs = FakeSharedPreferences()
        repeat(2) { LocalCounters.increment(prefs, LocalCounters.Kind.TRACK, "trk-a", now = t0) }
        LocalCounters.decrement(prefs, LocalCounters.Kind.TRACK, "trk-a", now = t0 + 100 * day)

        LocalCounters.expire(prefs, t0 + 181 * day)

        assertEquals(1, LocalCounters.count(prefs, LocalCounters.Kind.TRACK, "trk-a"))
    }

    @Test
    fun `an artist's track liked more than 180 days ago leaves the set, and an artist left with none goes`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a", now = t0)
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-b", now = t0 + 100 * day)
        LocalCounters.recordArtistTrack(prefs, "artist-2", "trk-c", now = t0)

        LocalCounters.expire(prefs, t0 + 181 * day)

        assertEquals(mapOf("artist-1" to setOf("trk-b")), artistTracks(prefs))
        assertEquals(mapOf("artist-1" to mapOf("trk-b" to t0 + 100 * day)), artistTrackStamps(prefs))
    }

    @Test
    fun `liking a track again keeps it in its artist's set for another 180 days`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a", now = t0)
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a", now = t0 + 100 * day)

        LocalCounters.expire(prefs, t0 + 181 * day)

        assertEquals(mapOf("artist-1" to setOf("trk-a")), artistTracks(prefs))
    }

    @Test
    fun `a last-liked stamp older than 180 days is dropped, a fresher one kept`() {
        val prefs = FakeSharedPreferences()
        LocalCounters.recordLikedAt(prefs, "trk-old", t0)
        LocalCounters.recordLikedAt(prefs, "trk-new", t0 + 100 * day)

        LocalCounters.expire(prefs, t0 + 181 * day)

        assertNull(LocalCounters.lastLikedAt(prefs, "trk-old"))
        assertEquals(t0 + 100 * day, LocalCounters.lastLikedAt(prefs, "trk-new"))
        assertEquals(setOf("trk-new"), stamps(prefs, AppConstants.KEY_TRACK_LAST_LIKED_AT).keys)
    }

    @Test
    fun `an entry from before dates were kept is dated by the first sweep and lives 180 days from it`() {
        // The choice recorded on #328's PR: an undated entry is stamped at the
        // first run, not dropped at once.
        val prefs = FakeSharedPreferences()
        prefs.values[AppConstants.KEY_ARTIST_LIKE_COUNTS] = """{"artist-1":4}"""
        prefs.values[AppConstants.KEY_ARTIST_LIKED_TRACKS] = """{"artist-1":["trk-a"]}"""

        LocalCounters.expire(prefs, t0)
        LocalCounters.expire(prefs, t0 + 179 * day)
        assertEquals(4, LocalCounters.count(prefs, LocalCounters.Kind.ARTIST, "artist-1"))
        assertEquals(mapOf("artist-1" to setOf("trk-a")), artistTracks(prefs))

        LocalCounters.expire(prefs, t0 + 181 * day)
        assertEquals(emptyMap<String, Int>(), LocalCounters.counts(prefs, LocalCounters.Kind.ARTIST))
        assertEquals(emptyMap<String, Set<String>>(), artistTracks(prefs))
    }

    @Test
    fun `an undated track count is dated by the track's last like when there is one`() {
        val prefs = FakeSharedPreferences()
        prefs.values[AppConstants.KEY_TRACK_LIKE_COUNTS] = """{"trk-a":3,"trk-b":2}"""
        prefs.values[AppConstants.KEY_TRACK_LAST_LIKED_AT] = """{"trk-a":$t0}"""

        LocalCounters.expire(prefs, t0 + 200 * day)

        // trk-a was last liked 200 days ago; trk-b has no date and starts now.
        assertEquals(mapOf("trk-b" to 2), LocalCounters.counts(prefs, LocalCounters.Kind.TRACK))
    }

    @Test
    fun `an unreadable date map dates its counts afresh instead of dropping them`() {
        val prefs = FakeSharedPreferences()
        prefs.values[AppConstants.KEY_TRACK_LIKE_COUNTS] = """{"trk-a":3}"""
        prefs.values[AppConstants.KEY_TRACK_LIKE_COUNTS_UPDATED_AT] = """{"trk-a":"""

        LocalCounters.expire(prefs, t0)

        assertEquals(3, LocalCounters.count(prefs, LocalCounters.Kind.TRACK, "trk-a"))
        assertEquals(mapOf("trk-a" to t0), stamps(prefs, AppConstants.KEY_TRACK_LIKE_COUNTS_UPDATED_AT))
    }

    @Test
    fun `followed artists and promoted tracks never expire`() {
        // Owner's decision on #328 (2026-12-13, 2026-12-14): these records are
        // what stops a re-follow or re-promotion after the user undid it, so
        // they are kept while the feature is on and after it is turned off.
        val prefs = FakeSharedPreferences()
        LocalCounters.markArtistFollowed(prefs, "artist-1")
        LocalCounters.markTrackPromoted(prefs, "trk-a")

        LocalCounters.expire(prefs, t0 + 3650 * day)

        assertEquals(setOf("artist-1"), LocalCounters.followedArtists(prefs))
        assertEquals(setOf("trk-a"), LocalCounters.promotedTracks(prefs))
    }

    @Test
    fun `an undo of a like whose entries have expired changes nothing and creates no date`() {
        // The undo (#273, #281) reads these entries back; one swept meanwhile
        // fails soft: nothing to lower, nothing to take out, no error.
        val prefs = FakeSharedPreferences()
        LocalCounters.increment(prefs, LocalCounters.Kind.TRACK, "trk-a", now = t0)
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a", now = t0)
        LocalCounters.expire(prefs, t0 + 181 * day)

        assertEquals(0, LocalCounters.decrement(prefs, LocalCounters.Kind.TRACK, "trk-a", now = t0 + 181 * day))
        LocalCounters.forgetArtistTrack(prefs, "artist-1", "trk-a")

        assertEquals(emptyMap<String, Int>(), LocalCounters.counts(prefs, LocalCounters.Kind.TRACK))
        assertEquals(emptyMap<String, Long>(), stamps(prefs, AppConstants.KEY_TRACK_LIKE_COUNTS_UPDATED_AT))
        assertEquals(emptyMap<String, Set<String>>(), artistTracks(prefs))
    }

    @Test
    fun `an undo of a recent like still works after a sweep`() {
        val prefs = FakeSharedPreferences()
        repeat(2) { LocalCounters.increment(prefs, LocalCounters.Kind.ARTIST, "artist-1", now = t0) }
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-a", now = t0)
        LocalCounters.recordArtistTrack(prefs, "artist-1", "trk-b", now = t0)
        LocalCounters.expire(prefs, t0 + 1 * day)

        assertEquals(1, LocalCounters.decrement(prefs, LocalCounters.Kind.ARTIST, "artist-1", now = t0 + 1 * day))
        LocalCounters.forgetArtistTrack(prefs, "artist-1", "trk-b")

        assertEquals(mapOf("artist-1" to setOf("trk-a")), artistTracks(prefs))
        assertEquals(mapOf("artist-1" to mapOf("trk-a" to t0)), artistTrackStamps(prefs))
    }
}
