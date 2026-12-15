package com.osasuwu.like_spotify

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Counter rows expire 180 days after their timestamp (#321, #327). The twin of
 * `test/data/likes/counter_retention_test.dart`; keep the two in step.
 */
class CounterRetentionTest {

    // 2026-09-20T00:00:00Z. EXPIRED is 181 days before it, KEPT 179.
    private val now = 1_789_862_400_000L
    private val expired = "2026-03-23T00:00:00Z"
    private val kept = "2026-03-25T00:00:00Z"

    private fun row(body: String?, offset: Int): String =
        JSONObject(body.orEmpty()).getJSONArray("values").getJSONArray(offset).toString()

    @Test
    fun `a row past 180 days is cleared up to its timestamp and one inside is kept`() {
        val body = """
            {"values":[
              ["user_id","track_id","count","backfilled","updated_at"],
              ["me","t-expired","7","FALSE","$expired"],
              ["me","t-kept","4","FALSE","$kept"]
            ]}
        """.trimIndent()

        val sweep = CounterRetention.sweep(body, CounterRetention.LIKES, now)

        // Header, then the expired row: sheet row 2, cleared from A to D.
        assertEquals(listOf("Likes!A2:D2"), sweep.ranges)
        assertEquals("""["","","","","$expired"]""", row(sweep.body, 1))
        assertEquals("""["me","t-kept","4","FALSE","$kept"]""", row(sweep.body, 2))
    }

    @Test
    fun `tombstones, short rows and timestamps that do not parse are left alone`() {
        val body = """
            {"values":[
              ["user_id","track_id","count","backfilled","updated_at"],
              ["","","","","$expired"],
              ["me","t1","5","FALSE","last spring"],
              ["me","t2","5","FALSE","2026-02-30T00:00:00Z"],
              ["me","t3","5","FALSE","2026-03-23"],
              ["me","t4"]
            ]}
        """.trimIndent()

        val sweep = CounterRetention.sweep(body, CounterRetention.LIKES, now)

        assertEquals(emptyList<String>(), sweep.ranges)
        assertSame(body, sweep.body)
    }

    @Test
    fun `an artist track is cleared up to its created_at`() {
        val body = """
            {"values":[
              ["user_id","artist_id","track_id","created_at"],
              ["me","artist-a","t-kept","$kept"],
              ["me","artist-a","t-expired","$expired"]
            ]}
        """.trimIndent()

        val sweep = CounterRetention.sweep(body, CounterRetention.ARTIST_TRACKS, now)

        assertEquals(listOf("ArtistTracks!A3:C3"), sweep.ranges)
        assertEquals("""["","","","$expired"]""", row(sweep.body, 2))
    }

    @Test
    fun `the cut-off is 180 days to the millisecond`() {
        // The owner's decision on #321: 180 days since the row's last update.
        val stampedAt = CounterRetention.parseSheetTime(kept)!!
        val days180 = 180L * 24 * 60 * 60 * 1000

        assertFalse(CounterRetention.isExpired(stampedAt, stampedAt + days180))
        assertTrue(CounterRetention.isExpired(stampedAt, stampedAt + days180 + 1))
        assertEquals(1_774_396_800_000L, stampedAt)
    }
}
