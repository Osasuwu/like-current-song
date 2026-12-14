package com.osasuwu.like_spotify

import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject

/**
 * The per-install like bookkeeping: how often each track and each artist has
 * been liked, when each track was last liked, which artists have already been
 * auto-followed, and which tracks have already been promoted to the best
 * playlist.
 *
 * All of them live in [AppConstants.PREFS] and nowhere else. The Flutter layer
 * used to keep its own copies in the `shared_preferences` store, so a like made
 * in the app and a like made with the media button counted into two maps that
 * never met -- the follow-artist threshold and the like cooldown both stopped
 * working for anyone who used both (#197). Dart now reaches these maps over the
 * service method channel instead, which makes this the only copy.
 *
 * The counts, the last-liked stamps and the distinct tracks per artist expire
 * 180 days after the last like that wrote them ([expire], #328); the
 * followed-artist and promoted-track sets do not.
 *
 * The JSON shaping is pure and unit-tested; the [SharedPreferences] shell
 * around it is a thin wrapper, the same split [BackgroundLog] uses. Every
 * read-modify-write is synchronized, because the background worker and the
 * Flutter engine can be counting the same like from two threads.
 */
object LocalCounters {

    /**
     * Which count map an id belongs to. [id] is the value carried on the
     * channel; [stampsKey] dates each entry of [prefsKey] (#328).
     */
    enum class Kind(val id: String, val prefsKey: String, val stampsKey: String) {
        TRACK("track", AppConstants.KEY_TRACK_LIKE_COUNTS, AppConstants.KEY_TRACK_LIKE_COUNTS_UPDATED_AT),
        ARTIST("artist", AppConstants.KEY_ARTIST_LIKE_COUNTS, AppConstants.KEY_ARTIST_LIKE_COUNTS_UPDATED_AT);

        companion object {
            /** Null for anything but the two spellings above -- a caller typo is not a track. */
            fun fromId(id: String?): Kind? = values().firstOrNull { it.id == id }
        }
    }

    // ---- Pure shaping ----------------------------------------------

    /**
     * The stored count map. Anything unreadable -- truncated by a kill
     * mid-write, or written in a shape a past version used -- degrades to
     * empty, because losing a count is better than failing a like over it.
     */
    fun parseCounts(raw: String?): Map<String, Int> = parse(raw) { json, key -> json.optInt(key, 0) }

    /** The stored last-liked map, epoch milliseconds UTC. Degrades like [parseCounts]. */
    fun parseTimestamps(raw: String?): Map<String, Long> = parse(raw) { json, key -> json.optLong(key, 0L) }

    fun encode(values: Map<String, Number>): String {
        val json = JSONObject()
        values.forEach { (id, value) -> json.put(id, value) }
        return json.toString()
    }

    /** [raw] with [id] counted once more; an id that was never counted lands on 1. */
    fun incremented(raw: String?, id: String): Map<String, Int> {
        val counts = parseCounts(raw)
        return counts + (id to (counts[id] ?: 0) + 1)
    }

    /**
     * [existing] with [incoming] added on per key.
     *
     * The two stores this folds together never shared a like: before #197 a
     * like counted into the Dart store *or* into this one, never both, so a
     * track liked three times in the app and twice with the media button is
     * genuinely five likes and has to migrate as five. Keeping the larger of
     * the two would throw the smaller half away -- and it is the users who
     * used both halves, the ones this fixes, who would lose the most.
     *
     * Adding is only right once, which is why [merge] will not do it twice.
     */
    fun summed(existing: Map<String, Int>, incoming: Map<String, Int>): Map<String, Int> {
        val out = LinkedHashMap(existing)
        incoming.forEach { (id, value) -> out[id] = (out[id] ?: 0) + value }
        return out
    }

    /**
     * [existing] with [incoming] folded in, keeping the larger value per key --
     * for the last-liked map, where that reads as "the later like wins".
     *
     * Counts use [summed] instead: two likes are two likes, but a track has
     * only ever been last liked once.
     */
    fun <T : Comparable<T>> merged(existing: Map<String, T>, incoming: Map<String, T>): Map<String, T> {
        val out = LinkedHashMap(existing)
        incoming.forEach { (id, value) ->
            val current = out[id]
            if (current == null || value > current) out[id] = value
        }
        return out
    }

    /** The followed-artist and promoted-track sets, stored as JSON arrays. Degrades to empty. */
    fun parseIds(raw: String?): Set<String> {
        val parsed = runCatching { JSONArray(raw ?: "[]") }.getOrDefault(JSONArray())
        val out = LinkedHashSet<String>(parsed.length())
        for (i in 0 until parsed.length()) {
            parsed.optString(i).takeIf { it.isNotEmpty() }?.let { out.add(it) }
        }
        return out
    }

    fun encodeIds(ids: Set<String>): String {
        val json = JSONArray()
        ids.forEach { json.put(it) }
        return json.toString()
    }

    /**
     * Channel arguments arrive as whatever integer width the codec picked, so
     * a count can turn up as either an Int or a Long. Non-numeric values are
     * dropped rather than guessed at.
     */
    fun numbersFrom(raw: Map<*, *>?): Map<String, Long> {
        val out = LinkedHashMap<String, Long>()
        raw?.forEach { (key, value) ->
            val id = key as? String ?: return@forEach
            val number = value as? Number ?: return@forEach
            out[id] = number.toLong()
        }
        return out
    }

    // ---- Counts ----------------------------------------------

    fun counts(prefs: SharedPreferences, kind: Kind): Map<String, Int> =
        parseCounts(prefs.getString(kind.prefsKey, null))

    fun count(prefs: SharedPreferences, kind: Kind, id: String): Int = counts(prefs, kind)[id] ?: 0

    /**
     * The count for [id], one higher than before, stored and returned. The
     * entry is dated [now], so it lives [CounterRetention.RETENTION_MILLIS]
     * from this like (#328).
     */
    @Synchronized
    fun increment(prefs: SharedPreferences, kind: Kind, id: String, now: Long = System.currentTimeMillis()): Int {
        val updated = incremented(prefs.getString(kind.prefsKey, null), id)
        val stamps = parseTimestamps(prefs.getString(kind.stampsKey, null)) + (id to now)
        prefs.edit()
            .putString(kind.prefsKey, encode(updated))
            .putString(kind.stampsKey, encode(stamps))
            .apply()
        return updated.getValue(id)
    }

    /**
     * The count for [id], one lower, stored and returned (#272): the undo of
     * an [increment]. Never below zero, and a count that reaches zero leaves
     * the map, so an undone first like reads exactly as before the press.
     *
     * A count that stays is dated [now], the way the sheet's decrement
     * rewrites `updated_at`; one that leaves takes its date along. An id with
     * no count -- never liked, or swept by [expire] -- writes nothing, so an
     * undo of an expired like fails soft.
     */
    @Synchronized
    fun decrement(prefs: SharedPreferences, kind: Kind, id: String, now: Long = System.currentTimeMillis()): Int {
        val counts = parseCounts(prefs.getString(kind.prefsKey, null))
        val current = counts[id] ?: return 0
        val next = current - 1
        val updated = if (next > 0) counts + (id to next) else counts - id
        val stamps = parseTimestamps(prefs.getString(kind.stampsKey, null))
        val restamped = if (next > 0) stamps + (id to now) else stamps - id
        prefs.edit()
            .putString(kind.prefsKey, encode(updated))
            .putString(kind.stampsKey, encode(restamped))
            .apply()
        return next.coerceAtLeast(0)
    }

    // ---- Last liked ----------------------------------------------

    /** When [id] was last liked, or null when it never was. */
    fun lastLikedAt(prefs: SharedPreferences, id: String): Long? =
        parseTimestamps(prefs.getString(AppConstants.KEY_TRACK_LAST_LIKED_AT, null))[id]
            ?.takeIf { it > 0L }

    @Synchronized
    fun recordLikedAt(prefs: SharedPreferences, id: String, atEpochMillis: Long) {
        val updated = parseTimestamps(prefs.getString(AppConstants.KEY_TRACK_LAST_LIKED_AT, null)) +
            (id to atEpochMillis)
        prefs.edit().putString(AppConstants.KEY_TRACK_LAST_LIKED_AT, encode(updated)).apply()
    }

    /**
     * Puts back the stamp [id] had before a like that was then undone (#267):
     * [previous], or no stamp at all when the undone like was the first. Left
     * in place, the undone like's stamp would make the cooldown skip the next
     * like of the same track.
     */
    @Synchronized
    fun restoreLikedAt(prefs: SharedPreferences, id: String, previous: Long?) {
        val stamps = parseTimestamps(prefs.getString(AppConstants.KEY_TRACK_LAST_LIKED_AT, null))
        val restored = if (previous == null) stamps - id else stamps + (id to previous)
        prefs.edit().putString(AppConstants.KEY_TRACK_LAST_LIKED_AT, encode(restored)).apply()
    }

    // ---- Followed artists ----------------------------------------------

    /**
     * The artists this app has already auto-followed. The threshold rule fires
     * on "liked often enough and not followed yet", so without this set a
     * threshold tested with `>=` would re-follow on every later like.
     */
    fun followedArtists(prefs: SharedPreferences): Set<String> =
        parseIds(prefs.getString(AppConstants.KEY_FOLLOWED_ARTISTS, null))

    /**
     * Whether the follow rule should fire for [id] right now: its count is at
     * or past [threshold], and it is not in [followed] already.
     *
     * The one decision both background paths make, kept here so it is made the
     * same way in both and can be tested without an Android runtime. The test
     * used to be `count == threshold`, which needed the count to land on the
     * threshold exactly -- so a like counted in a store this one could not see
     * meant the artist was never followed at all, not merely followed late
     * (#197). `>=` also covers a threshold the user lowers below a count they
     * already have, and the migration pushing a count past it in one jump.
     */
    fun shouldFollow(count: Int, threshold: Int, followed: Set<String>, id: String): Boolean =
        count >= threshold && id !in followed

    @Synchronized
    fun markArtistFollowed(prefs: SharedPreferences, id: String) {
        val updated = followedArtists(prefs) + id
        prefs.edit().putString(AppConstants.KEY_FOLLOWED_ARTISTS, encodeIds(updated)).apply()
    }

    /**
     * Forgets that [id] was auto-followed, for a follow that was then undone
     * (#273), so the rule follows it again once it qualifies.
     */
    @Synchronized
    fun forgetFollowed(prefs: SharedPreferences, id: String) {
        val updated = followedArtists(prefs) - id
        prefs.edit().putString(AppConstants.KEY_FOLLOWED_ARTISTS, encodeIds(updated)).apply()
    }

    // ---- Distinct tracks per artist (#243) ----------------------------------------------

    /**
     * The distinct tracks liked per artist, stored as a JSON object of arrays.
     * Degrades to empty like [parseCounts].
     */
    fun parseArtistTracks(raw: String?): Map<String, Set<String>> {
        val json = runCatching { JSONObject(raw ?: "{}") }.getOrDefault(JSONObject())
        val out = LinkedHashMap<String, Set<String>>(json.length())
        json.keys().forEach { key -> out[key] = parseIds(json.optJSONArray(key)?.toString()) }
        return out
    }

    fun encodeArtistTracks(tracks: Map<String, Set<String>>): String {
        val json = JSONObject()
        tracks.forEach { (artist, ids) -> json.put(artist, JSONArray(encodeIds(ids))) }
        return json.toString()
    }

    /**
     * Records that [trackId] by the artist stored under [artistKey] was liked,
     * and returns how many distinct tracks of that artist this device has
     * seen liked. Liking a track again adds nothing.
     *
     * This is what the follow-artist rule counts when there is no shared
     * sheet. It used to count the artist's like tally instead, so one track
     * liked five times followed the artist at a threshold of five (#243). The
     * tally stays as it is: the stats screen reads it as likes per artist.
     *
     * The set starts empty on an upgraded install and is never seeded from
     * the tally -- a tally says nothing about how many tracks it covers, and
     * an inflated one is exactly what must not follow anyone.
     *
     * [onAdded] runs only when the track was new to the artist here, so an
     * undo journals (#273) a track it may take away, never one the artist
     * already had.
     *
     * The pair is dated [now] on every like, a repeat included, so a track
     * stays in the set [CounterRetention.RETENTION_MILLIS] past its last like
     * (#328).
     */
    @Synchronized
    fun recordArtistTrack(
        prefs: SharedPreferences,
        artistKey: String,
        trackId: String,
        onAdded: () -> Unit = {},
        now: Long = System.currentTimeMillis(),
    ): Int {
        val all = parseArtistTracks(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS, null))
        val known = all[artistKey] ?: emptySet()
        val tracks = known + trackId
        val stamps = parseArtistTrackStamps(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT, null))
        val artistStamps = (stamps[artistKey] ?: emptyMap()) + (trackId to now)
        prefs.edit()
            .putString(AppConstants.KEY_ARTIST_LIKED_TRACKS, encodeArtistTracks(all + (artistKey to tracks)))
            .putString(
                AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT,
                encodeArtistTrackStamps(stamps + (artistKey to artistStamps)),
            )
            .apply()
        if (trackId !in known) onAdded()
        return tracks.size
    }

    /**
     * The count the follow-artist rule compares with its threshold, for a like
     * of [trackId] by the artist under [artistKey]: [shared] -- the counter
     * sheet's distinct-track count -- when it answers, else this device's
     * distinct-track count. Both background paths ask this, so a missing sheet
     * never falls back on likes.
     *
     * The track is recorded here either way, so a device that loses its sheet
     * later falls back on a set that is short rather than inflated.
     * [onAdded] is [recordArtistTrack]'s.
     */
    fun artistFollowCount(
        prefs: SharedPreferences,
        artistKey: String,
        trackId: String,
        onAdded: () -> Unit = {},
        shared: () -> Int?,
    ): Int {
        val local = recordArtistTrack(prefs, artistKey, trackId, onAdded)
        return shared() ?: local
    }

    /**
     * Takes [trackId] back out of the artist's distinct tracks, for the like
     * that added it and was then undone (#273). Its date goes with it. An
     * artist [expire] swept already writes nothing.
     */
    @Synchronized
    fun forgetArtistTrack(prefs: SharedPreferences, artistKey: String, trackId: String) {
        val all = parseArtistTracks(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS, null))
        val tracks = all[artistKey] ?: return
        val stamps = parseArtistTrackStamps(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT, null))
        val artistStamps = (stamps[artistKey] ?: emptyMap()) - trackId
        prefs.edit()
            .putString(AppConstants.KEY_ARTIST_LIKED_TRACKS, encodeArtistTracks(all + (artistKey to (tracks - trackId))))
            .putString(
                AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT,
                encodeArtistTrackStamps(stamps + (artistKey to artistStamps)),
            )
            .apply()
    }

    // ---- Promoted tracks ----------------------------------------------

    /**
     * The tracks this app has already put in the best playlist, keyed the way
     * the track count is (`ytmusic:`-prefixed for YouTube Music). The twin of
     * [followedArtists] for the best-playlist rule (#245).
     */
    fun promotedTracks(prefs: SharedPreferences): Set<String> =
        parseIds(prefs.getString(AppConstants.KEY_PROMOTED_TRACKS, null))

    /**
     * Whether the best-playlist rule should fire for [id] right now: its count
     * is at or past [threshold], and it is not in [promoted] already.
     *
     * The same shape as [shouldFollow], for the same reason: the rule used to
     * be `count == threshold`, so a count that landed past the threshold --
     * the user lowered it, or a like was counted where this device could not
     * see it -- never promoted the track at all (#245).
     */
    fun shouldPromote(count: Int, threshold: Int, promoted: Set<String>, id: String): Boolean =
        count >= threshold && id !in promoted

    @Synchronized
    fun markTrackPromoted(prefs: SharedPreferences, id: String) {
        val updated = promotedTracks(prefs) + id
        prefs.edit().putString(AppConstants.KEY_PROMOTED_TRACKS, encodeIds(updated)).apply()
    }

    /**
     * Forgets that [id] was promoted, for a promotion that was then undone
     * (#273), so the next like that qualifies promotes it again.
     */
    @Synchronized
    fun forgetPromoted(prefs: SharedPreferences, id: String) {
        val updated = promotedTracks(prefs) - id
        prefs.edit().putString(AppConstants.KEY_PROMOTED_TRACKS, encodeIds(updated)).apply()
    }

    // ---- Retention (#328) ----------------------------------------------
    //
    // Every entry of the track and artist counts, of the artist-track set and
    // of the last-liked map lives CounterSheetSchema.RETENTION_DAYS (180)
    // after the last like or undo that wrote it, like the sheet's rows (#321).
    // The counts and the set keep their dates in a map beside them, keyed the
    // same way; the last-liked map is its own date. The followed-artist and
    // promoted-track sets are not swept: the owner kept them as long as their
    // feature is on, and after it is turned off, because they are what stops
    // the app following again an artist the user unfollowed (#328).

    /** The dates of [AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT], artist -> track -> epoch ms. Degrades to empty. */
    fun parseArtistTrackStamps(raw: String?): Map<String, Map<String, Long>> {
        val json = runCatching { JSONObject(raw ?: "{}") }.getOrDefault(JSONObject())
        val out = LinkedHashMap<String, Map<String, Long>>(json.length())
        json.keys().forEach { key -> out[key] = parseTimestamps(json.optJSONObject(key)?.toString()) }
        return out
    }

    fun encodeArtistTrackStamps(stamps: Map<String, Map<String, Long>>): String {
        val json = JSONObject()
        stamps.forEach { (artist, dates) -> json.put(artist, JSONObject(encode(dates))) }
        return json.toString()
    }

    /**
     * [counts] without the entries past retention at [now], and the dates of
     * those that stay.
     *
     * An entry [stamps] does not date was written before dates were kept (or
     * its date map was unreadable). It is dated [legacyDate] when that knows
     * better -- a track's last like -- and otherwise [now], so it lives 180
     * days from the first sweep instead of being dropped unseen.
     */
    fun sweptCounts(
        counts: Map<String, Int>,
        stamps: Map<String, Long>,
        now: Long,
        legacyDate: (String) -> Long? = { null },
    ): Pair<Map<String, Int>, Map<String, Long>> {
        val keptCounts = LinkedHashMap<String, Int>()
        val keptStamps = LinkedHashMap<String, Long>()
        counts.forEach { (id, count) ->
            val stampedAt = stamps[id]?.takeIf { it > 0L } ?: legacyDate(id) ?: now
            if (CounterRetention.isExpired(stampedAt, now)) return@forEach
            keptCounts[id] = count
            keptStamps[id] = stampedAt
        }
        return keptCounts to keptStamps
    }

    /**
     * [tracks] without the pairs past retention at [now], and the dates of
     * those that stay; an artist left with no track leaves the map. An
     * undated pair is dated [now], as in [sweptCounts].
     */
    fun sweptArtistTracks(
        tracks: Map<String, Set<String>>,
        stamps: Map<String, Map<String, Long>>,
        now: Long,
    ): Pair<Map<String, Set<String>>, Map<String, Map<String, Long>>> {
        val keptTracks = LinkedHashMap<String, Set<String>>()
        val keptStamps = LinkedHashMap<String, Map<String, Long>>()
        tracks.forEach { (artist, ids) ->
            val dated = LinkedHashMap<String, Long>()
            ids.forEach { id ->
                val stampedAt = stamps[artist]?.get(id)?.takeIf { it > 0L } ?: now
                if (!CounterRetention.isExpired(stampedAt, now)) dated[id] = stampedAt
            }
            if (dated.isEmpty()) return@forEach
            keptTracks[artist] = LinkedHashSet(dated.keys)
            keptStamps[artist] = dated
        }
        return keptTracks to keptStamps
    }

    /** The last-liked map without the stamps past retention at [now], or unreadable ones. */
    fun sweptLastLiked(stamps: Map<String, Long>, now: Long): Map<String, Long> =
        stamps.filterValues { it > 0L && !CounterRetention.isExpired(it, now) }

    /**
     * Drops every local entry past retention at [now], and dates the undated
     * ones, in one write; writes nothing when nothing changed.
     *
     * Run at every app start, at the start of every background like or undo,
     * and before each counter read the app makes over the channel, so the
     * like result and the diagnostics export never show an expired count.
     */
    @Synchronized
    fun expire(prefs: SharedPreferences, now: Long) {
        val editor = prefs.edit()
        var changed = false
        fun put(key: String, value: String) {
            editor.putString(key, value)
            changed = true
        }

        // Read before it is swept: it dates the undated track counts.
        val lastLiked = parseTimestamps(prefs.getString(AppConstants.KEY_TRACK_LAST_LIKED_AT, null))

        Kind.values().forEach { kind ->
            val counts = counts(prefs, kind)
            val stamps = parseTimestamps(prefs.getString(kind.stampsKey, null))
            val legacyDate = { id: String -> if (kind == Kind.TRACK) lastLiked[id]?.takeIf { it > 0L } else null }
            val (keptCounts, keptStamps) = sweptCounts(counts, stamps, now, legacyDate)
            if (keptCounts != counts) put(kind.prefsKey, encode(keptCounts))
            if (keptStamps != stamps) put(kind.stampsKey, encode(keptStamps))
        }

        val keptLiked = sweptLastLiked(lastLiked, now)
        if (keptLiked != lastLiked) put(AppConstants.KEY_TRACK_LAST_LIKED_AT, encode(keptLiked))

        val tracks = parseArtistTracks(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS, null))
        val trackStamps = parseArtistTrackStamps(prefs.getString(AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT, null))
        val (keptTracks, keptTrackStamps) = sweptArtistTracks(tracks, trackStamps, now)
        if (keptTracks != tracks) put(AppConstants.KEY_ARTIST_LIKED_TRACKS, encodeArtistTracks(keptTracks))
        if (keptTrackStamps != trackStamps) {
            put(AppConstants.KEY_ARTIST_LIKED_TRACKS_UPDATED_AT, encodeArtistTrackStamps(keptTrackStamps))
        }

        if (changed) editor.apply()
    }

    // ---- Migration ----------------------------------------------

    /**
     * Folds the counters Dart kept in its own store before #197 into this one:
     * counts are added ([summed]), last-liked times take the later ([merged]).
     *
     * Returns false, having done nothing, if that fold already happened. Adding
     * is the honest arithmetic -- the two stores never shared a like -- but it
     * is right exactly once, so the flag that records it is written in the same
     * commit as the counts and guards every later call. Dart may therefore call
     * this whenever it is unsure rather than having to prove it ran once, which
     * it cannot: the process can die between this write and Dart clearing its
     * own copy.
     */
    @Synchronized
    fun merge(
        prefs: SharedPreferences,
        tracks: Map<String, Int>,
        artists: Map<String, Int>,
        lastLikedAt: Map<String, Long>,
    ): Boolean {
        if (prefs.getBoolean(AppConstants.KEY_COUNTERS_MERGED, false)) return false

        val editor = prefs.edit()
        mapOf(Kind.TRACK to tracks, Kind.ARTIST to artists).forEach { (kind, incoming) ->
            editor.putString(kind.prefsKey, encode(summed(counts(prefs, kind), incoming)))
        }

        val existingStamps = parseTimestamps(prefs.getString(AppConstants.KEY_TRACK_LAST_LIKED_AT, null))
        editor.putString(AppConstants.KEY_TRACK_LAST_LIKED_AT, encode(merged(existingStamps, lastLikedAt)))

        editor.putBoolean(AppConstants.KEY_COUNTERS_MERGED, true)
        editor.apply()
        return true
    }

    private fun <T> parse(raw: String?, read: (JSONObject, String) -> T): Map<String, T> {
        val json = runCatching { JSONObject(raw ?: "{}") }.getOrDefault(JSONObject())
        val out = LinkedHashMap<String, T>(json.length())
        json.keys().forEach { key -> out[key] = read(json, key) }
        return out
    }
}
