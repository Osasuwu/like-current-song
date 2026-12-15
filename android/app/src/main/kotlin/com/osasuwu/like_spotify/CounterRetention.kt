package com.osasuwu.like_spotify

import org.json.JSONArray
import org.json.JSONObject
import java.text.ParseException
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone

/**
 * How long the counter sheet keeps a Spotify id (#321, #327).
 *
 * A row whose timestamp (`updated_at` on Likes, `created_at` on ArtistTracks)
 * is older than [CounterSheetSchema.RETENTION_DAYS] is expired. Whichever half
 * reads the tab first clears every cell left of the timestamp, before it counts
 * anything, and keeps the timestamp: the result, a tombstone, holds no id, but
 * the row stays, so rows other devices hold by number do not move and
 * `values.append` cannot slide into it (#278 S4). Readers skip a row whose user
 * or id cell is empty.
 *
 * The native half of `like_spotify/core/retention.py` and the twin of
 * `lib/data/likes/counter_retention.dart`; their tests mirror each other. Pure,
 * so plain JUnit covers it.
 */
object CounterRetention {
    /** [CounterSheetSchema.RETENTION_DAYS] in milliseconds. */
    const val RETENTION_MILLIS = CounterSheetSchema.RETENTION_DAYS * 24L * 60 * 60 * 1000

    /**
     * One tab's shape as far as retention goes: its timestamp sits at
     * [stampAt], and its first [idWidth] cells are the user and the ids.
     */
    class Tab(val name: String, val stampAt: Int, val idWidth: Int) {
        /** The last column a tombstone clears: the one before the timestamp. */
        val lastIdColumn: String = ('A' + stampAt - 1).toString()
    }

    val LIKES = Tab(
        CounterSheetSchema.LIKES_TAB,
        CounterSheetSchema.LIKES_HEADER.indexOf("updated_at"),
        idWidth = 2,
    )

    val ARTIST_TRACKS = Tab(
        CounterSheetSchema.ARTIST_TRACKS_TAB,
        CounterSheetSchema.ARTIST_TRACKS_HEADER.indexOf("created_at"),
        idWidth = 3,
    )

    /**
     * What one read of a tab needs done: the A1 [ranges] to clear, none when
     * nothing expired, and the tab's [body] as it reads once they are cleared.
     */
    data class Sweep(val ranges: List<String>, val body: String?)

    private val SHAPE = Regex("""\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z""")

    /**
     * Epoch milliseconds of a sheet timestamp (`2026-12-13T09:30:00Z`, the
     * shape every half writes); null when [value] is not one.
     *
     * A cell that does not parse is kept rather than treated as expired: an
     * unreadable cell was typed by the user, and a counter does not delete
     * what it cannot date.
     */
    fun parseSheetTime(value: Any?): Long? {
        if (value !is String || !SHAPE.matches(value)) return null
        val format = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
        format.timeZone = TimeZone.getTimeZone("UTC")
        format.isLenient = false
        return try {
            format.parse(value)?.time
        } catch (_: ParseException) {
            null
        }
    }

    /** Whether something stamped at [stampedAt] is past retention at [now]. */
    fun isExpired(stampedAt: Long, now: Long): Boolean = now - stampedAt > RETENTION_MILLIS

    /**
     * The expired rows of a `values.get` [body] of [tab] at [now]: the ranges
     * that clear them, and the body with each of them read as its tombstone.
     * Row 1 is the header. A row that already holds no id (a tombstone, or a
     * row an undo blanked) is not cleared again, and neither is one whose
     * timestamp does not parse.
     */
    fun sweep(body: String?, tab: Tab, now: Long): Sweep {
        val json = runCatching { JSONObject(body.orEmpty()) }.getOrNull() ?: return Sweep(emptyList(), body)
        val values = json.optJSONArray("values") ?: return Sweep(emptyList(), body)
        val ranges = mutableListOf<String>()
        for (offset in 1 until values.length()) {
            val row = values.optJSONArray(offset) ?: continue
            if (!holdsIds(row, tab.idWidth)) continue
            val stampedAt = parseSheetTime(row.opt(tab.stampAt)) ?: continue
            if (!isExpired(stampedAt, now)) continue
            val sheetRow = offset + 1
            ranges += "${tab.name}!A$sheetRow:${tab.lastIdColumn}$sheetRow"
            values.put(offset, tombstone(row, tab.stampAt))
        }
        if (ranges.isEmpty()) return Sweep(ranges, body)
        return Sweep(ranges, json.toString())
    }

    /** The body of a `values:batchClear` call for [ranges]. */
    fun batchClearBody(ranges: List<String>): String =
        JSONObject().put("ranges", JSONArray(ranges)).toString()

    /**
     * Whether a data row is a live one: three cells or more, and none of its
     * first [width] (the user and the ids) empty.
     */
    private fun holdsIds(row: JSONArray, width: Int): Boolean =
        row.length() >= 3 && (0 until width).all { row.optString(it).isNotEmpty() }

    /** What a cleared row reads as: empty cells, then its timestamp. */
    private fun tombstone(row: JSONArray, stampAt: Int): JSONArray {
        val cleared = JSONArray()
        repeat(stampAt) { cleared.put("") }
        return cleared.put(row.opt(stampAt))
    }
}
