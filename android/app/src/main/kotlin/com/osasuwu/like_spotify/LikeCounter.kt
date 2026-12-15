package com.osasuwu.like_spotify

import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

/**
 * The cross-device like counter: a Google Sheet the user owns, shared with the
 * Dart layer (`lib/data/likes/google_sheets_like_count_repository.dart`) and
 * the desktop app (`like_spotify/extensions/google_sheets_storage`). Keep the
 * three in step.
 *
 * The sheet has a tab named [SHEET] whose first row is
 * [CounterSheetSchema.LIKES_HEADER]. A row is keyed by
 * (user id, track id), where both ids come from the music service the like
 * went through, so the phone and the computer add to the same count per
 * account.
 *
 * Follow-artist counts on a second tab, [ARTIST_SHEET]: one row per distinct
 * (user id, artist id, track id), so an artist's number is how many of their
 * tracks were liked, not how many times ([recordArtistTrack]).
 *
 * Rows expire (#327): every call that reads a tab first clears the rows past
 * [CounterSheetSchema.RETENTION_DAYS] up to their timestamp
 * ([CounterRetention.sweep]) and only then counts, so an expired row is never
 * counted and a refused clear fails the call. Nothing here is cached: each
 * call reads the tab afresh, so a row another device cleared is never written
 * into.
 */
object LikeCounter {
    private const val HTTP_TIMEOUT_MS = 5_000
    private const val API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"

    /** The tab the counts live on, from the schema all three halves share. */
    const val SHEET = CounterSheetSchema.LIKES_TAB

    /** The tab follow-artist's (user, artist, track) triples live on. */
    const val ARTIST_SHEET = CounterSheetSchema.ARTIST_TRACKS_TAB

    /**
     * Opens the connection for one sheet call's URL. Every caller on a phone
     * takes this one; the artist-tab calls accept another so a JVM test can
     * answer them and see what was sent (#282).
     */
    internal val NETWORK: (String) -> HttpURLConnection = { url -> URL(url).openConnection() as HttpURLConnection }

    /** Where one like is counted. The access token is fetched per call. */
    data class Target(val spreadsheetId: String, val userId: String)

    /**
     * What one counted like did: [count] when the sheet took it, otherwise
     * [failure] — a sentence for the Logs screen — and the status behind it.
     *
     * The counter used to answer a bare null, so a like that was not counted
     * reached the user as "the shared counter did not answer" whatever had
     * happened, or as nothing at all on the Spotify path (#200).
     */
    data class CountOutcome(val count: Int?, val failure: String?, val httpCode: Int?) {
        companion object {
            fun counted(count: Int) = CountOutcome(count, null, null)

            fun failed(reason: String, httpCode: Int? = null) =
                CountOutcome(null, reason, httpCode)
        }
    }

    /**
     * The account id that keys the counter for a like made through [provider]:
     * the Spotify user id, or the Google account's id_token `sub` for YouTube
     * Music (the key desktop YouTube Music uses). Null when that service has
     * no account id, i.e. the user is not signed in there.
     *
     * Mirrors `likeCounterUserId` in `lib/domain/services/like_counter_user_id.dart`.
     */
    fun userIdFor(provider: MusicProvider, spotifyUserId: String?, ytmUserSub: String?): String? {
        val id = when (provider) {
            MusicProvider.SPOTIFY -> spotifyUserId
            MusicProvider.YTMUSIC -> ytmUserSub
        }
        return id?.trim()?.takeIf { it.isNotEmpty() }
    }

    /**
     * The counter target for [provider], or null when no spreadsheet is
     * configured or there is no user id.
     */
    fun target(prefs: SharedPreferences, provider: MusicProvider): Target? {
        val spreadsheetId = prefs.getString(AppConstants.KEY_COUNTER_SPREADSHEET_ID, null)?.trim()
        if (spreadsheetId.isNullOrEmpty()) return null
        val userId = userIdFor(
            provider,
            spotifyUserId = prefs.getString(AppConstants.KEY_SPOTIFY_USER_ID, null),
            ytmUserSub = prefs.getString(AppConstants.KEY_YTM_USER_SUB, null),
        ) ?: return null
        return Target(spreadsheetId, userId)
    }

    /** The row a value update landed on, read out of `updatedRange`. */
    fun rowFromA1Range(range: String?): Int? {
        if (range.isNullOrBlank()) return null
        return Regex("\\d+").findAll(range).lastOrNull()?.value?.toIntOrNull()
    }

    /**
     * The row index of (user id, track id) in a `values.get` body, and the
     * count currently on it. Row 1 is the header, so data starts at row 2.
     * Null when the pair has no row yet.
     *
     * A pair with more than one row — damage from before #193, which a sheet
     * cannot be repaired of from here — resolves to the **topmost** of them.
     * The Dart half applies the same rule
     * (`google_sheets_like_count_repository.dart`), so both keep adding to
     * one row instead of drifting further apart; do not change this to the
     * last match without changing that too.
     */
    fun findRow(body: String?, userId: String, trackId: String): Pair<Int, Int>? {
        val values = runCatching { JSONObject(body.orEmpty()).optJSONArray("values") }.getOrNull()
            ?: return null
        for (offset in 1 until values.length()) {
            val row = values.optJSONArray(offset) ?: continue
            if (row.optString(0) != userId || row.optString(1) != trackId) continue
            return (offset + 1) to (row.optString(2).trim().toIntOrNull() ?: 0)
        }
        return null
    }

    /**
     * The sheet row of (user id, artist id, track id) in a `values.get` body
     * of [ARTIST_SHEET], for an undo to clear (#273); null when it has none.
     * Skips the header and short rows as [artistTrackTally] does. A triple
     * written twice resolves to the bottom-most row: the append being undone
     * is the newest one.
     */
    fun artistTrackRow(body: String?, userId: String, artistId: String, trackId: String): Int? {
        val values = runCatching { JSONObject(body.orEmpty()).optJSONArray("values") }.getOrNull()
            ?: return null
        for (offset in values.length() - 1 downTo 1) {
            val row = values.optJSONArray(offset) ?: continue
            if (row.length() < 3) continue
            if (row.optString(0) == userId && row.optString(1) == artistId && row.optString(2) == trackId) {
                return offset + 1
            }
        }
        return null
    }

    /**
     * Whether (user id, artist id, track id) already has a row in a
     * `values.get` body of [ARTIST_SHEET], and how many distinct tracks of
     * that artist the user has there.
     *
     * The tab is a set, not a counter: a triple written twice — two devices
     * racing, or a row pasted in by hand — counts once. The header row and
     * rows with fewer than three cells are skipped. Mirrors
     * `_ensure_artist_loaded` / `_record_artist_track_sync` on the desktop.
     */
    fun artistTrackTally(
        body: String?,
        userId: String,
        artistId: String,
        trackId: String,
    ): Pair<Boolean, Int> {
        val values = runCatching { JSONObject(body.orEmpty()).optJSONArray("values") }.getOrNull()
            ?: return false to 0
        val tracks = mutableSetOf<String>()
        for (offset in 1 until values.length()) {
            val row = values.optJSONArray(offset) ?: continue
            if (row.length() < 3) continue
            if (row.optString(0) != userId || row.optString(1) != artistId) continue
            tracks.add(row.optString(2))
        }
        return (trackId in tracks) to tracks.size
    }

    /**
     * What an undo writes for (user id, track id) in a `values.get` body
     * (#272): the pair's row and its count one lower. Null when there is
     * nothing to lower -- no row, or a count that reads 0 or less (an
     * unreadable cell reads 0, see [findRow]) -- so an undo never creates a
     * row and never writes a count below 0.
     */
    fun decrementPlan(body: String?, userId: String, trackId: String): Pair<Int, Int>? {
        val (row, current) = findRow(body, userId, trackId) ?: return null
        if (current <= 0) return null
        return row to current - 1
    }

    /** A timestamp in the same shape the desktop writes: `%Y-%m-%dT%H:%M:%SZ`. */
    fun nowIso(): String = iso(System.currentTimeMillis())

    /** [at] (epoch milliseconds) in the shape of [nowIso]. */
    fun iso(at: Long): String {
        val format = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
        format.timeZone = TimeZone.getTimeZone("UTC")
        return format.format(Date(at))
    }

    /**
     * Increments the count for [trackId], as a [CountOutcome]: the new count,
     * or why the sheet did not take it (no usable token, non-2xx, network,
     * unreadable reply). Blocking.
     *
     * A pair with no row yet is appended: count 1 normally, or count 2 with
     * `backfilled` TRUE when the track was already liked before this press —
     * the like that is being counted plus the one that must have happened
     * earlier, the same rule the desktop applies.
     */
    fun increment(
        prefs: SharedPreferences,
        target: Target,
        trackId: String,
        wasAlreadyLiked: Boolean = false,
        connect: (String) -> HttpURLConnection = NETWORK,
        now: Long = System.currentTimeMillis(),
    ): CountOutcome {
        val token = try {
            GoogleTokens.fresh(prefs, GoogleTokens.COUNTER)
        } catch (failure: GoogleTokens.RefreshFailure) {
            return CountOutcome.failed(tokenRefusedMessage(failure), failure.httpCode)
        } catch (e: Exception) {
            return CountOutcome.failed(unreachable(e))
        }
        return try {
            // A read that failed is not the same as a pair with no row: append
            // on a failed read would duplicate the row and restart its count.
            val read = get(token, "$API_BASE/${target.spreadsheetId}/values/${encode(SHEET)}", connect)
            val fetched = read.body
                ?: return CountOutcome.failed("the counter sheet could not be read", read.status)
            val swept = cleared(token, target.spreadsheetId, CounterRetention.LIKES, fetched, now, connect)
            val body = swept.body ?: return expiredNotCleared(swept.status)
            val existing = findRow(body, target.userId, trackId)
            val stamp = iso(now)
            if (existing != null) {
                val (row, current) = existing
                val next = current + 1
                val base = "$API_BASE/${target.spreadsheetId}/values"
                val countCell = encode("$SHEET!${CounterSheetSchema.COUNT_COLUMN}$row")
                val written = update(token, "$base/$countCell", next, connect)
                if (written !in 200..299) {
                    return CountOutcome.failed("the counter sheet refused the new count", written)
                }
                // `backfilled` is left alone: it records how the row started,
                // not how it was last touched.
                // The count is already on the sheet at this point, so a failed
                // timestamp write is reported as the success it mostly is.
                val stampCell = encode("$SHEET!${CounterSheetSchema.UPDATED_AT_COLUMN}$row")
                afterCountWritten(next) { update(token, "$base/$stampCell", stamp, connect) }
            } else {
                val next = if (wasAlreadyLiked) 2 else 1
                val row = listOf(
                    target.userId,
                    trackId,
                    next,
                    if (wasAlreadyLiked) "TRUE" else "FALSE",
                    stamp,
                )
                val (status, _) = append(token, target.spreadsheetId, SHEET, row, connect)
                if (status !in 200..299) {
                    return CountOutcome.failed("the counter sheet refused a new row", status)
                }
                CountOutcome.counted(next)
            }
        } catch (e: Exception) {
            CountOutcome.failed(unreachable(e))
        }
    }

    /**
     * The answer once [next] is on the sheet: counted, whatever [writeStamp]
     * (the row's `updated_at`) does. A stamp write that throws must not turn
     * a count the sheet took into a failure: [increment] would then send the
     * worker to count the like again on this device and journal that counter,
     * so an undo leaves the sheet one high, and [decrement] would report an
     * undo that did lower the count as failed (#272).
     */
    internal fun afterCountWritten(next: Int, writeStamp: () -> Unit): CountOutcome {
        try {
            writeStamp()
        } catch (e: Exception) {
            // Best effort: the count is what the sheet is for.
        }
        return CountOutcome.counted(next)
    }

    /**
     * Takes back one like of [trackId] (#272): the undo of [increment], as a
     * [CountOutcome] -- the count now on the sheet, or why the sheet did not
     * take the change. Blocking. Never below 0: a missing row or a count of 0
     * is left as it is and answered as counted ([decrementPlan]), and a row an
     * undone like created stays at 0 rather than being deleted.
     *
     * **Cross-device race, accepted.** This is read-modify-write: it reads the
     * count, then writes count − 1. A like or an undo another device writes to
     * the same row between the read and the write is lost -- the later write
     * wins. [increment] has the same window. The Sheets values API offers no
     * compare-and-set, and the decision this follows (operator journal,
     * 2026-10-28, "undo gesture: repeat-trigger within 10 s") accepts the race
     * rather than locking across devices: two devices pressing on the same
     * track inside one round trip is rare, and the cost is one count off by
     * one. Do not add a lock here without revisiting that decision.
     */
    fun decrement(
        prefs: SharedPreferences,
        target: Target,
        trackId: String,
        connect: (String) -> HttpURLConnection = NETWORK,
        now: Long = System.currentTimeMillis(),
    ): CountOutcome {
        val token = try {
            GoogleTokens.fresh(prefs, GoogleTokens.COUNTER)
        } catch (failure: GoogleTokens.RefreshFailure) {
            return CountOutcome.failed(tokenRefusedMessage(failure), failure.httpCode)
        } catch (e: Exception) {
            return CountOutcome.failed(unreachable(e))
        }
        return try {
            val read = get(token, "$API_BASE/${target.spreadsheetId}/values/${encode(SHEET)}", connect)
            val fetched = read.body
                ?: return CountOutcome.failed("the counter sheet could not be read", read.status)
            // An expired row is cleared, not lowered: its count is gone with it.
            val swept = cleared(token, target.spreadsheetId, CounterRetention.LIKES, fetched, now, connect)
            val body = swept.body ?: return expiredNotCleared(swept.status)
            val (row, next) = decrementPlan(body, target.userId, trackId)
                ?: return CountOutcome.counted(0)
            val base = "$API_BASE/${target.spreadsheetId}/values"
            val countCell = encode("$SHEET!${CounterSheetSchema.COUNT_COLUMN}$row")
            val written = update(token, "$base/$countCell", next, connect)
            if (written !in 200..299) {
                return CountOutcome.failed("the counter sheet refused the lowered count", written)
            }
            // As in increment: the count is on the sheet, so the timestamp is best effort.
            val stampCell = encode("$SHEET!${CounterSheetSchema.UPDATED_AT_COLUMN}$row")
            afterCountWritten(next) { update(token, "$base/$stampCell", iso(now), connect) }
        } catch (e: Exception) {
            CountOutcome.failed(unreachable(e))
        }
    }

    /**
     * Records that [trackId] by [artistId] was liked, once per track, and
     * answers the number of distinct tracks by that artist the user has liked
     * on any device — the number follow-artist decides on. A track liked a
     * second time is not written again and does not move the number.
     * Blocking.
     *
     * A sheet without an [ARTIST_SHEET] tab is a failure, not a zero: the
     * caller falls back to this device's own count rather than following on
     * a number that can never grow.
     */
    fun recordArtistTrack(
        prefs: SharedPreferences,
        target: Target,
        artistId: String,
        trackId: String,
        connect: (String) -> HttpURLConnection = NETWORK,
        now: Long = System.currentTimeMillis(),
        // Runs once this like's row is on the sheet, so an undo (#273) clears
        // only a row the like wrote.
        onAppended: () -> Unit = {},
    ): CountOutcome {
        val token = try {
            GoogleTokens.fresh(prefs, GoogleTokens.COUNTER)
        } catch (failure: GoogleTokens.RefreshFailure) {
            return CountOutcome.failed(tokenRefusedMessage(failure), failure.httpCode)
        } catch (e: Exception) {
            return CountOutcome.failed(unreachable(e))
        }
        return try {
            val read = get(token, "$API_BASE/${target.spreadsheetId}/values/${encode(ARTIST_SHEET)}", connect)
            val fetched = read.body ?: return CountOutcome.failed(
                if (read.status == 400) {
                    "the counter sheet has no $ARTIST_SHEET tab. Add one with the header " +
                        CounterSheetSchema.ARTIST_TRACKS_HEADER.joinToString(", ")
                } else {
                    "the counter sheet's $ARTIST_SHEET tab could not be read"
                },
                read.status,
            )
            val swept = cleared(token, target.spreadsheetId, CounterRetention.ARTIST_TRACKS, fetched, now, connect)
            val body = swept.body ?: return expiredNotCleared(swept.status)
            val (seen, count) = artistTrackTally(body, target.userId, artistId, trackId)
            if (seen) return CountOutcome.counted(count)
            val row = listOf(target.userId, artistId, trackId, iso(now))
            val (status, _) = append(token, target.spreadsheetId, ARTIST_SHEET, row, connect)
            if (status !in 200..299) {
                return CountOutcome.failed("the counter sheet refused a new $ARTIST_SHEET row", status)
            }
            onAppended()
            CountOutcome.counted(count + 1)
        } catch (e: Exception) {
            CountOutcome.failed(unreachable(e))
        }
    }

    /**
     * Clears the (user, [artistId], [trackId]) row an undone like appended to
     * [ARTIST_SHEET] (#273), so the artist's distinct-track count goes back
     * by one. Returns why it could not, for the Logs screen, or null. A row
     * that is already gone is nothing to undo. Blocking.
     *
     * The row is cleared, not deleted: a delete needs the tab's numeric id,
     * and every reader of the tab skips a row with fewer than three cells.
     */
    fun clearArtistTrack(
        prefs: SharedPreferences,
        target: Target,
        artistId: String,
        trackId: String,
        connect: (String) -> HttpURLConnection = NETWORK,
        now: Long = System.currentTimeMillis(),
    ): String? {
        val token = try {
            GoogleTokens.fresh(prefs, GoogleTokens.COUNTER)
        } catch (failure: GoogleTokens.RefreshFailure) {
            return tokenRefusedMessage(failure)
        } catch (e: Exception) {
            return unreachable(e)
        }
        return try {
            val read = get(token, "$API_BASE/${target.spreadsheetId}/values/${encode(ARTIST_SHEET)}", connect)
            val fetched = read.body
                ?: return "the counter sheet's $ARTIST_SHEET tab could not be read (HTTP ${read.status})"
            val swept = cleared(token, target.spreadsheetId, CounterRetention.ARTIST_TRACKS, fetched, now, connect)
            val body = swept.body ?: return expiredNotCleared(swept.status).failure
            val row = artistTrackRow(body, target.userId, artistId, trackId) ?: return null
            val status = clear(token, target.spreadsheetId, "$ARTIST_SHEET!A$row:D$row", connect)
            if (status in 200..299) null else "the counter sheet refused to clear $ARTIST_SHEET row $row (HTTP $status)"
        } catch (e: Exception) {
            unreachable(e)
        }
    }

    /**
     * Why a refused token means this like was not counted, in the Logs
     * screen's words.
     *
     * Pure, and the twin of `likeCounterRefreshFailureMessage` in
     * `lib/data/likes/like_counter_token_error.dart` — the two halves like the
     * same songs into the same sheet, so they had better explain a refusal the
     * same way. Note what the codes mean: a revoked grant really is fixed by
     * signing in again, a rejected client never is, and telling a user with a
     * wrong client secret to sign in again is what #200 was about.
     *
     * YouTube Music's sign-in splits the same two cases the same way in
     * [YouTubeMusicLiker.tokenRefusedMessage]; it only points at its own
     * credentials instead of the counter's (#204).
     */
    fun tokenRefusedMessage(failure: GoogleTokens.RefreshFailure): String = when {
        YouTubeDataApi.isRejectedClient(failure.error) ->
            "Google rejected the counter's client ID or secret (${failure.error}). " +
                "Check both under Connected services → Shared like counter"
        failure.error == "invalid_grant" ->
            "the counter's Google sign-in is no longer valid. Sign in again " +
                "under Connected services → Shared like counter"
        failure.error == "invalid_scope" ->
            "Google refused the spreadsheet scope the counter needs " +
                "(invalid_scope). Sign the counter in again under Connected " +
                "services → Shared like counter"
        // No status means the request never went out: the client id or the
        // refresh token is missing, i.e. nobody ever signed the counter in.
        failure.httpCode == null ->
            "the counter is not signed in to Google. Sign in under Connected " +
                "services → Shared like counter"
        else ->
            "Google would not renew the counter's token " +
                "(${failure.error ?: "HTTP ${failure.httpCode}"})"
    }

    private fun unreachable(e: Exception): String =
        "the counter sheet could not be reached: ${e.javaClass.simpleName}"

    private fun expiredNotCleared(status: Int): CountOutcome =
        CountOutcome.failed("the counter sheet refused to clear its rows past ${CounterSheetSchema.RETENTION_DAYS} days", status)

    /**
     * [body], a read of [tab], once its expired rows are cleared on the sheet
     * (#327); no call when none expired. A refused clear answers its status
     * and no body, so the caller fails instead of counting an id that should
     * be gone.
     */
    private fun cleared(
        token: String,
        spreadsheetId: String,
        tab: CounterRetention.Tab,
        body: String,
        now: Long,
        connect: (String) -> HttpURLConnection,
    ): Answer {
        val sweep = CounterRetention.sweep(body, tab, now)
        if (sweep.ranges.isEmpty()) return Answer(200, body)
        val status = batchClear(token, spreadsheetId, sweep.ranges, connect)
        return if (status in 200..299) Answer(status, sweep.body) else Answer(status, null)
    }

    /** One call's answer: the status, and the body when it was a success. */
    private class Answer(val status: Int, val body: String?)

    private fun get(token: String, url: String, connect: (String) -> HttpURLConnection = NETWORK): Answer {
        val connection = open(token, url, "GET", connect)
        val status = connection.responseCode
        return Answer(status, if (status in 200..299) readBody(connection) else null)
    }

    /**
     * The `values` body of a write, one row of [cells].
     *
     * Every write goes out with `valueInputOption=RAW`, so the sheet stores
     * each cell as the JSON type it arrives in — a count sent as `"1"` lands
     * as text next to the number the Dart half writes for the same column.
     * Pass an `Int` for a number and a `String` for text.
     */
    fun writeBody(cells: List<Any>): String =
        JSONObject().put("values", JSONArray().put(JSONArray(cells))).toString()

    /** One cell write; answers the status the sheet gave it. */
    private fun update(
        token: String,
        url: String,
        value: Any,
        connect: (String) -> HttpURLConnection = NETWORK,
    ): Int {
        val connection = open(token, "$url?valueInputOption=RAW", "PUT", connect)
        connection.doOutput = true
        connection.setRequestProperty("Content-Type", "application/json")
        OutputStreamWriter(connection.outputStream).use { it.write(writeBody(listOf(value))) }
        return connection.responseCode
    }

    /**
     * Appends [row] to [tab]: the status, and the row it landed on when the
     * sheet said where.
     */
    private fun append(
        token: String,
        spreadsheetId: String,
        tab: String,
        row: List<Any>,
        connect: (String) -> HttpURLConnection = NETWORK,
    ): Pair<Int, Int?> {
        val url = "$API_BASE/$spreadsheetId/values/${encode(tab)}:append" +
            "?valueInputOption=RAW&insertDataOption=INSERT_ROWS"
        val connection = open(token, url, "POST", connect)
        connection.doOutput = true
        connection.setRequestProperty("Content-Type", "application/json")
        OutputStreamWriter(connection.outputStream).use { it.write(writeBody(row)) }
        val status = connection.responseCode
        if (status !in 200..299) return status to null
        val updated = runCatching {
            JSONObject(readBody(connection).orEmpty())
                .optJSONObject("updates")
                ?.optString("updatedRange")
        }.getOrNull()
        return status to rowFromA1Range(updated)
    }

    /** Clears the cells of [range]; answers the status the sheet gave it. */
    private fun clear(
        token: String,
        spreadsheetId: String,
        range: String,
        connect: (String) -> HttpURLConnection = NETWORK,
    ): Int {
        val connection = open(token, "$API_BASE/$spreadsheetId/values/${encode(range)}:clear", "POST", connect)
        connection.doOutput = true
        connection.setRequestProperty("Content-Type", "application/json")
        OutputStreamWriter(connection.outputStream).use { it.write("{}") }
        return connection.responseCode
    }

    /** Clears every range in [ranges] in one call; answers the status the sheet gave it. */
    private fun batchClear(
        token: String,
        spreadsheetId: String,
        ranges: List<String>,
        connect: (String) -> HttpURLConnection,
    ): Int {
        val connection = open(token, "$API_BASE/$spreadsheetId/values:batchClear", "POST", connect)
        connection.doOutput = true
        connection.setRequestProperty("Content-Type", "application/json")
        OutputStreamWriter(connection.outputStream).use { it.write(CounterRetention.batchClearBody(ranges)) }
        return connection.responseCode
    }

    private fun open(
        token: String,
        url: String,
        method: String,
        connect: (String) -> HttpURLConnection = NETWORK,
    ): HttpURLConnection {
        val connection = connect(url)
        connection.requestMethod = method
        connection.connectTimeout = HTTP_TIMEOUT_MS
        connection.readTimeout = HTTP_TIMEOUT_MS
        connection.setRequestProperty("Authorization", "Bearer $token")
        return connection
    }

    private fun readBody(connection: HttpURLConnection): String? = try {
        BufferedReader(connection.inputStream.reader()).use { it.readText() }
    } catch (_: Exception) {
        null
    }

    private fun encode(range: String): String = URLEncoder.encode(range, Charsets.UTF_8.name())
}
