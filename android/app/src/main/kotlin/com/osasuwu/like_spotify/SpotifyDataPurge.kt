package com.osasuwu.like_spotify

import android.content.Context
import android.content.SharedPreferences
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * What a Spotify disconnect deletes (#323). The Spotify Developer Terms in
 * force from 2027-01-07 (V.8, Policy I.1.2) say that once a user disconnects,
 * their Spotify personal data is deleted within five days, wherever it lives,
 * and so on the counter sheet the user owns as well. The desktop half
 * clears the same rows from its own disconnect (#339).
 *
 * [forgetLocal] deletes, at once, every record on this device that holds a
 * Spotify id: the counters, the artist-track set, the followed-artist and
 * promoted-track sets, the undo journal, the playlist cache, the unflushed
 * background log and the tokens. YouTube Music's entries (keyed
 * [YTMUSIC_PREFIX]) stay. It then leaves the user's sheet rows pending, and
 * [PurgeWorker] clears them ([runPending]) once the sheet answers, retrying
 * with WorkManager's backoff, which never waits more than five hours.
 *
 * A sheet row is cleared, not deleted, by the convention of #321: every cell
 * left of its timestamp is emptied, so no id remains, and the row keeps its
 * number for the other devices that hold it by number.
 *
 * A like job already running at the disconnect cannot be stopped by
 * WorkManager, and keeps writing. Each disconnect is counted
 * ([KEY_DISCONNECTS]); the job reads its prefs through [guarded], which
 * drops every write it makes once the count has moved.
 *
 * A sheet write, from such a job or from Dart, cannot be called back once
 * sent, and can land after the deletion read the sheet (#340). So it is
 * noted on disk before it goes out ([beginSheetWrite]) and the note is taken
 * off when it ends ([endSheetWrite]); a disconnect in between owes the
 * user's rows again. A note left by a process that died mid-write is owed at
 * the next start ([recoverSheetWrites]), which [schedule] runs first.
 */
object SpotifyDataPurge {

    /** The user ids whose sheet rows still wait to be cleared, as JSON. */
    const val KEY_PENDING = "spotify_sheet_purge_pending"

    /** How many Spotify disconnects this device has seen; holds no Spotify data. */
    const val KEY_DISCONNECTS = "spotify_disconnect_count"

    /** The counter-sheet writes on the wire now, as JSON (#340). */
    const val KEY_SHEET_WRITES = "spotify_sheet_writes"

    /**
     * The longest a sheet write can run: WorkManager stops a job after ten
     * minutes, and a Dart write times out well before that. A write noted
     * by a dead process ended by then.
     */
    const val SHEET_WRITE_MAX_MS = 600_000L

    /** This process, as named in the notes it writes; another name is a dead process. */
    val PROCESS: String = UUID.randomUUID().toString()

    /** How YouTube Music's ids are told apart in the shared local stores. */
    const val YTMUSIC_PREFIX = "ytmusic:"

    private const val API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
    private const val HTTP_TIMEOUT_MS = 5_000
    private const val WORK_NAME = "spotify-sheet-purge"

    /**
     * A deletion still owed: [userId]'s rows stamped at or before
     * [disconnectedAtMillis]. A row stamped later was written after the user
     * connected again, and is not the data this deletion is for.
     *
     * [spreadsheetId] is the sheet the rows were on at the disconnect, so a
     * sheet changed or removed in the settings since does not move the
     * deletion. Null only in an entry written before it was recorded; that
     * one goes to the sheet configured now.
     */
    data class Pending(val userId: String, val disconnectedAtMillis: Long, val spreadsheetId: String?)

    fun isSpotifyKey(key: String): Boolean = !key.startsWith(YTMUSIC_PREFIX)

    // ---- Local ----------------------------------------------

    /**
     * Deletes every local record holding a Spotify id, in one write, and
     * queues the deletion of the user's sheet rows when there is a sheet and
     * a user id to find them by: [spotifyUserId] when Dart knows it, else the
     * one cached here. Answers whether a sheet deletion is now pending.
     *
     * Holds [LocalCounters]' lock, so a like counted at the same moment
     * cannot write a map back over the deletion.
     */
    fun forgetLocal(prefs: SharedPreferences, spotifyUserId: String?, nowMillis: Long): Boolean =
        synchronized(LocalCounters) {
            val userId = spotifyUserId?.trim()?.takeIf { it.isNotEmpty() }
                ?: prefs.getString(AppConstants.KEY_SPOTIFY_USER_ID, null)?.trim()?.takeIf { it.isNotEmpty() }
            val sheet = prefs.getString(AppConstants.KEY_COUNTER_SPREADSHEET_ID, null)?.trim()?.takeIf { it.isNotEmpty() }

            val editor = prefs.edit()
            // In the same write as the deletion: a running job's later writes are dropped ([guarded]).
            editor.putLong(KEY_DISCONNECTS, disconnects(prefs) + 1)
            listOf(
                AppConstants.KEY_TRACK_LIKE_COUNTS,
                AppConstants.KEY_ARTIST_LIKE_COUNTS,
                AppConstants.KEY_TRACK_LAST_LIKED_AT,
                // The dates #328 keeps beside the counters hold the same ids.
                AppConstants.KEY_TRACK_LIKE_COUNTS_UPDATED_AT,
                AppConstants.KEY_ARTIST_LIKE_COUNTS_UPDATED_AT,
            ).forEach { key ->
                val kept = LocalCounters.parseTimestamps(prefs.getString(key, null)).filterKeys { !isSpotifyKey(it) }
                editor.putString(key, LocalCounters.encode(kept))
            }
            val tracks = LocalCounters.parseArtistTracks(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS, null))
            editor.putString(
                AppConstants.KEY_ARTIST_LIKED_TRACKS,
                LocalCounters.encodeArtistTracks(tracks.filterKeys { !isSpotifyKey(it) }),
            )
            val trackStamps = LocalCounters.parseArtistTrackStamps(
                prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT, null),
            )
            editor.putString(
                AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT,
                LocalCounters.encodeArtistTrackStamps(trackStamps.filterKeys { !isSpotifyKey(it) }),
            )
            listOf(AppConstants.KEY_FOLLOWED_ARTISTS, AppConstants.KEY_PROMOTED_TRACKS).forEach { key ->
                val kept = LocalCounters.parseIds(prefs.getString(key, null)).filterNot { isSpotifyKey(it) }.toSet()
                editor.putString(key, LocalCounters.encodeIds(kept))
            }
            listOf(
                // Holds the last few presses' track ids, for a ten-second undo.
                AppConstants.KEY_UNDO_JOURNAL,
                // Spotify playlist ids; YouTube Music's cache has its own key.
                AppConstants.KEY_PLAYLIST_CACHE,
                AppConstants.KEY_PLAYLIST_CACHE_TIMESTAMP,
                // Log lines not yet handed to Dart carry track ids and names.
                AppConstants.KEY_BACKGROUND_LOG,
                AppConstants.KEY_SPOTIFY_USER_ID,
                AppConstants.KEY_SPOTIFY_ACCESS_TOKEN,
                AppConstants.KEY_SPOTIFY_REFRESH_TOKEN,
                AppConstants.KEY_SPOTIFY_EXPIRES_AT,
                // Holds no id, but a disconnected user has no sign-in to renew.
                AppConstants.KEY_SPOTIFY_SIGN_IN_ENDED,
            ).forEach { editor.remove(it) }

            var queued = false
            // No sheet configured now is no sheet the rows can be on: nothing is owed.
            if (sheet != null && userId != null) {
                editor.putString(KEY_PENDING, encodePending(pending(prefs) + Pending(userId, nowMillis, sheet)))
                queued = true
            }
            editor.commit()
            queued
        }

    /** How many disconnects [forgetLocal] has made on this device. */
    fun disconnects(prefs: SharedPreferences): Long = prefs.getLong(KEY_DISCONNECTS, 0L)

    /** Whether work that began when [seenDisconnects] disconnects had been made began before the latest. */
    fun isStale(prefs: SharedPreferences, seenDisconnects: Long?): Boolean =
        seenDisconnects != null && seenDisconnects != disconnects(prefs)

    /**
     * Queues the deletion of [userId]'s rows on [spreadsheetId] stamped at or
     * before [nowMillis]: what is owed when a disconnect came while a write
     * was on the sheet, since those rows can be stamped after the disconnect
     * or land after the first deletion read the sheet.
     */
    fun owe(prefs: SharedPreferences, userId: String, spreadsheetId: String, nowMillis: Long) {
        synchronized(LocalCounters) {
            val next = pending(prefs) + Pending(userId, nowMillis, spreadsheetId)
            prefs.edit().putString(KEY_PENDING, encodePending(next)).commit()
        }
    }

    // ---- Sheet writes on the wire (#340) ------------------------------

    /**
     * A sheet write [process] began at [startedAtMillis] for [userId] on
     * [spreadsheetId], by work that had seen [disconnects] disconnects.
     */
    data class SheetWrite(
        val id: String,
        val process: String,
        val userId: String,
        val spreadsheetId: String,
        val disconnects: Long,
        val startedAtMillis: Long,
    )

    /**
     * Notes, on disk, a sheet write about to go out, by work that began when
     * [seenDisconnects] disconnects had been made; answers the note's id for
     * [endSheetWrite].
     */
    fun beginSheetWrite(
        prefs: SharedPreferences,
        userId: String,
        spreadsheetId: String,
        nowMillis: Long,
        seenDisconnects: Long = disconnects(prefs),
        process: String = PROCESS,
    ): String = synchronized(LocalCounters) {
        val write = SheetWrite(UUID.randomUUID().toString(), process, userId, spreadsheetId, seenDisconnects, nowMillis)
        prefs.edit().putString(KEY_SHEET_WRITES, encodeSheetWrites(sheetWrites(prefs) + write)).commit()
        write.id
    }

    /**
     * The write noted as [id] has answered or failed. When a disconnect came
     * since its work began, its user's rows are owed again, up to [nowMillis];
     * answers whether they are, so the caller can [schedule] the deletion.
     */
    fun endSheetWrite(prefs: SharedPreferences, id: String, nowMillis: Long): Boolean = synchronized(LocalCounters) {
        val writes = sheetWrites(prefs)
        val write = writes.firstOrNull { it.id == id } ?: return@synchronized false
        val owed = write.disconnects != disconnects(prefs)
        val editor = prefs.edit().putString(KEY_SHEET_WRITES, encodeSheetWrites(writes - write))
        if (owed) {
            editor.putString(
                KEY_PENDING,
                encodePending(pending(prefs) + Pending(write.userId, nowMillis, write.spreadsheetId)),
            )
        }
        editor.commit()
        owed
    }

    /**
     * Settles the notes left by processes that died with a write on the wire;
     * this [process]'s own are left to end. A dead write that a disconnect
     * came across is owed up to the latest it can have landed, not up to now:
     * rows written after connecting again are new data. Answers whether any
     * deletion was queued.
     */
    fun recoverSheetWrites(prefs: SharedPreferences, nowMillis: Long, process: String = PROCESS): Boolean =
        synchronized(LocalCounters) {
            val writes = sheetWrites(prefs)
            val dead = writes.filter { it.process != process }
            if (dead.isEmpty()) return@synchronized false
            val count = disconnects(prefs)
            val owed = dead.filter { it.disconnects != count }.map {
                Pending(it.userId, minOf(nowMillis, it.startedAtMillis + SHEET_WRITE_MAX_MS), it.spreadsheetId)
            }
            val editor = prefs.edit().putString(KEY_SHEET_WRITES, encodeSheetWrites(writes - dead.toSet()))
            if (owed.isNotEmpty()) editor.putString(KEY_PENDING, encodePending(pending(prefs) + owed))
            editor.commit()
            owed.isNotEmpty()
        }

    fun sheetWrites(prefs: SharedPreferences): List<SheetWrite> {
        val array = runCatching { JSONArray(prefs.getString(KEY_SHEET_WRITES, null) ?: "[]") }.getOrDefault(JSONArray())
        return (0 until array.length()).mapNotNull { i ->
            val entry = array.optJSONObject(i) ?: return@mapNotNull null
            val id = entry.optString("id").takeIf { it.isNotEmpty() } ?: return@mapNotNull null
            val userId = entry.optString("userId").takeIf { it.isNotEmpty() } ?: return@mapNotNull null
            val sheet = entry.optString("spreadsheetId").takeIf { it.isNotEmpty() } ?: return@mapNotNull null
            SheetWrite(id, entry.optString("process"), userId, sheet, entry.optLong("disconnects"), entry.optLong("at"))
        }
    }

    private fun encodeSheetWrites(writes: List<SheetWrite>): String = JSONArray(
        writes.map {
            JSONObject().put("id", it.id).put("process", it.process).put("userId", it.userId)
                .put("spreadsheetId", it.spreadsheetId).put("disconnects", it.disconnects).put("at", it.startedAtMillis)
        },
    ).toString()

    /**
     * [prefs] as seen by a job that began when [seenDisconnects] disconnects
     * had been made: reads pass through, and every write is dropped once a
     * disconnect has happened since. The check and the write are one step
     * under [LocalCounters]' lock, which [forgetLocal] holds too, so no write
     * of the job lands after the deletion.
     */
    fun guarded(prefs: SharedPreferences, seenDisconnects: Long): SharedPreferences =
        GuardedPrefs(prefs, seenDisconnects)

    private class GuardedPrefs(
        private val base: SharedPreferences,
        private val seenDisconnects: Long,
    ) : SharedPreferences by base {
        override fun edit(): SharedPreferences.Editor = GuardedEditor(base, base.edit(), seenDisconnects)
    }

    /** Every setter answers this editor, so a chained `.apply()` still goes through the check. */
    private class GuardedEditor(
        private val prefs: SharedPreferences,
        private val base: SharedPreferences.Editor,
        private val seenDisconnects: Long,
    ) : SharedPreferences.Editor {
        override fun putString(key: String, value: String?): SharedPreferences.Editor {
            base.putString(key, value)
            return this
        }

        override fun putStringSet(key: String, values: MutableSet<String>?): SharedPreferences.Editor {
            base.putStringSet(key, values)
            return this
        }

        override fun putInt(key: String, value: Int): SharedPreferences.Editor {
            base.putInt(key, value)
            return this
        }

        override fun putLong(key: String, value: Long): SharedPreferences.Editor {
            base.putLong(key, value)
            return this
        }

        override fun putFloat(key: String, value: Float): SharedPreferences.Editor {
            base.putFloat(key, value)
            return this
        }

        override fun putBoolean(key: String, value: Boolean): SharedPreferences.Editor {
            base.putBoolean(key, value)
            return this
        }

        override fun remove(key: String): SharedPreferences.Editor {
            base.remove(key)
            return this
        }

        override fun clear(): SharedPreferences.Editor {
            base.clear()
            return this
        }

        override fun commit(): Boolean = synchronized(LocalCounters) {
            if (SpotifyDataPurge.disconnects(prefs) != seenDisconnects) false else base.commit()
        }

        override fun apply() {
            synchronized(LocalCounters) {
                if (SpotifyDataPurge.disconnects(prefs) == seenDisconnects) base.apply()
            }
        }
    }

    fun pending(prefs: SharedPreferences): List<Pending> = parsePending(prefs.getString(KEY_PENDING, null))

    fun parsePending(raw: String?): List<Pending> {
        val array = runCatching { JSONArray(raw ?: "[]") }.getOrDefault(JSONArray())
        return (0 until array.length()).mapNotNull { i ->
            val entry = array.optJSONObject(i) ?: return@mapNotNull null
            val userId = entry.optString("userId").takeIf { it.isNotEmpty() } ?: return@mapNotNull null
            val sheet = entry.optString("spreadsheetId").trim().takeIf { it.isNotEmpty() }
            Pending(userId, entry.optLong("at", Long.MAX_VALUE), sheet)
        }
    }

    fun encodePending(entries: List<Pending>): String = JSONArray(
        entries.map { owed ->
            JSONObject().put("userId", owed.userId).put("at", owed.disconnectedAtMillis).also { json ->
                owed.spreadsheetId?.let { json.put("spreadsheetId", it) }
            }
        },
    ).toString()

    // ---- The sheet ----------------------------------------------

    /**
     * The sheet rows (1-based, header at 1) of [userId] in a `values.get`
     * body, stamped at or before [notAfterMillis] in column [stampColumn].
     * A row whose stamp does not read as a time is the user's and cannot be
     * dated, so it is included. Tombstones hold no user id and never match.
     */
    fun userRows(body: String?, userId: String, stampColumn: Int, notAfterMillis: Long): List<Int> {
        val values = runCatching { JSONObject(body.orEmpty()).optJSONArray("values") }.getOrNull()
            ?: return emptyList()
        return (1 until values.length()).filter { offset ->
            val row = values.optJSONArray(offset) ?: return@filter false
            if (row.optString(0) != userId || row.optString(1).isEmpty()) return@filter false
            val stamped = parseSheetTime(row.optString(stampColumn))
            stamped == null || stamped <= notAfterMillis
        }.map { it + 1 }
    }

    private fun parseSheetTime(value: String): Long? = runCatching {
        val format = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
        format.timeZone = TimeZone.getTimeZone("UTC")
        format.isLenient = false
        format.parse(value)?.time
    }.getOrNull()

    /**
     * Clears every pending user's rows on both tabs of the sheet each entry
     * names; answers whether nothing is pending any more. A user whose rows
     * could not be cleared stays pending for the next run. An entry that
     * names no sheet, from before sheets were recorded, goes to the one
     * configured now, and is dropped when there is none: no sheet is known
     * to hold its rows. Blocking.
     */
    fun runPending(
        prefs: SharedPreferences,
        connect: (String) -> HttpURLConnection = LikeCounter.NETWORK,
    ): Boolean {
        val owed = pending(prefs)
        if (owed.isEmpty()) return true
        val configured = prefs.getString(AppConstants.KEY_COUNTER_SPREADSHEET_ID, null)?.trim().orEmpty()
        val cleared = owed.filter { entry ->
            val spreadsheetId = entry.spreadsheetId ?: configured
            spreadsheetId.isEmpty() || clearSheetRows(prefs, spreadsheetId, entry, connect) == null
        }.toSet()
        // Re-read under the lock: a disconnect may have queued another user meanwhile.
        return synchronized(LocalCounters) {
            val left = pending(prefs).filterNot { it in cleared }
            prefs.edit().putString(KEY_PENDING, encodePending(left)).commit()
            left.isEmpty()
        }
    }

    /**
     * Clears [owed]'s rows on both tabs in one call; answers why it could
     * not, or null. A spreadsheet that answers 404 is gone, and its rows with
     * it: nothing is left to clear, so that is null too.
     */
    fun clearSheetRows(
        prefs: SharedPreferences,
        spreadsheetId: String,
        owed: Pending,
        connect: (String) -> HttpURLConnection = LikeCounter.NETWORK,
    ): String? {
        val token = try {
            GoogleTokens.fresh(prefs, GoogleTokens.COUNTER)
        } catch (e: Exception) {
            return "the counter's Google sign-in did not give a token: ${e.javaClass.simpleName}"
        }
        return try {
            val likes = read(token, spreadsheetId, CounterSheetSchema.LIKES_TAB, connect)
                ?: return "the counter sheet's ${CounterSheetSchema.LIKES_TAB} tab could not be read"
            // A sheet made before follow-artist has no ArtistTracks tab: the
            // read answers 400 and there is nothing on it to clear.
            val artists = read(token, spreadsheetId, CounterSheetSchema.ARTIST_TRACKS_TAB, connect, missingOk = true)
                ?: return "the counter sheet's ${CounterSheetSchema.ARTIST_TRACKS_TAB} tab could not be read"
            val ranges = ranges(CounterSheetSchema.LIKES_TAB, CounterSheetSchema.LIKES_HEADER, "updated_at", likes, owed) +
                ranges(CounterSheetSchema.ARTIST_TRACKS_TAB, CounterSheetSchema.ARTIST_TRACKS_HEADER, "created_at", artists, owed)
            if (ranges.isEmpty()) return null
            val status = batchClear(token, spreadsheetId, ranges, connect)
            if (status in 200..299) null else "the counter sheet refused to clear the rows (HTTP $status)"
        } catch (e: SheetGone) {
            null
        } catch (e: Exception) {
            "the counter sheet could not be reached: ${e.javaClass.simpleName}"
        }
    }

    /** `Tab!A<n>:<last id column><n>` for each of [owed]'s rows: the cells left of the timestamp. */
    private fun ranges(tab: String, header: List<String>, stamp: String, body: String, owed: Pending): List<String> {
        val stampAt = header.indexOf(stamp)
        val last = CounterSheetSchema.columnOf(header, header[stampAt - 1])
        return userRows(body, owed.userId, stampAt, owed.disconnectedAtMillis).map { "$tab!A$it:$last$it" }
    }

    private fun read(
        token: String,
        spreadsheetId: String,
        tab: String,
        connect: (String) -> HttpURLConnection,
        missingOk: Boolean = false,
    ): String? {
        val connection = open(token, "$API_BASE/$spreadsheetId/values/${encode(tab)}", "GET", connect)
        val status = connection.responseCode
        if (status == 404) throw SheetGone()
        if (missingOk && status == 400) return "{}"
        if (status !in 200..299) return null
        return BufferedReader(connection.inputStream.reader()).use { it.readText() }
    }

    private fun batchClear(
        token: String,
        spreadsheetId: String,
        ranges: List<String>,
        connect: (String) -> HttpURLConnection,
    ): Int {
        val connection = open(token, "$API_BASE/$spreadsheetId/values:batchClear", "POST", connect)
        connection.doOutput = true
        connection.setRequestProperty("Content-Type", "application/json")
        OutputStreamWriter(connection.outputStream).use {
            it.write(JSONObject().put("ranges", JSONArray(ranges)).toString())
        }
        return connection.responseCode
    }

    private fun open(
        token: String,
        url: String,
        method: String,
        connect: (String) -> HttpURLConnection,
    ): HttpURLConnection {
        val connection = connect(url)
        connection.requestMethod = method
        connection.connectTimeout = HTTP_TIMEOUT_MS
        connection.readTimeout = HTTP_TIMEOUT_MS
        connection.setRequestProperty("Authorization", "Bearer $token")
        return connection
    }

    private fun encode(range: String): String = URLEncoder.encode(range, Charsets.UTF_8.name())

    /** The Sheets API answered 404 for the spreadsheet: it was deleted, or never existed. */
    private class SheetGone : Exception()

    // ---- Scheduling ----------------------------------------------

    /**
     * Queues [PurgeWorker] if a sheet deletion is pending; a run already
     * queued is kept. Called on disconnect, at every start of the app and of
     * a like job, and whenever the app asks whether a deletion is pending,
     * so a run lost to a force-stop is queued again. Settles first what a
     * dead process left on the wire ([recoverSheetWrites]).
     */
    fun schedule(context: Context) {
        val prefs = context.getSharedPreferences(AppConstants.PREFS, Context.MODE_PRIVATE)
        recoverSheetWrites(prefs, System.currentTimeMillis())
        if (pending(prefs).isEmpty()) return
        val request = OneTimeWorkRequestBuilder<PurgeWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            // Doubling from 30 minutes, capped by WorkManager at five hours:
            // well inside "at least daily" and the five days the terms allow.
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.MINUTES)
            .build()
        WorkManager.getInstance(context).enqueueUniqueWork(WORK_NAME, ExistingWorkPolicy.KEEP, request)
    }

    /** Runs [runPending]; retries until nothing is pending. */
    class PurgeWorker(appContext: Context, params: WorkerParameters) : Worker(appContext, params) {
        override fun doWork(): Result {
            val prefs = applicationContext.getSharedPreferences(AppConstants.PREFS, Context.MODE_PRIVATE)
            recoverSheetWrites(prefs, System.currentTimeMillis())
            return if (runPending(prefs)) Result.success() else Result.retry()
        }
    }
}
