package com.osasuwu.like_spotify

/**
 * The shape of the shared counter spreadsheet, in one place.
 *
 * Three halves write this same sheet — this file, the Dart repository
 * (`lib/data/likes/counter_sheet_schema.dart`) and the desktop storage
 * extension (`like_spotify/extensions/google_sheets_storage/schema.py`).
 * Until the app created the sheet itself a drift between them only cost a
 * confusing bug report; now the app types the header, so a drift means one
 * half appends rows another half will never find.
 * `tests/test_counter_schema_parity.py` fails the build if the three stop
 * agreeing.
 *
 * Both tabs are described here: the native counter adds to [LIKES_TAB] on
 * every like and records a row on [ARTIST_TRACKS_TAB] whenever follow-artist
 * is on, exactly as the desktop does.
 */
object CounterSheetSchema {
    /** The tab the per-track counts live on. */
    const val LIKES_TAB = "Likes"

    /** Row 1 of [LIKES_TAB]. Data starts at row 2. */
    val LIKES_HEADER = listOf(
        "user_id",
        "track_id",
        "count",
        "backfilled",
        "updated_at",
    )

    /** The tab the (user, artist, track) triples follow-artist counts live on. */
    const val ARTIST_TRACKS_TAB = "ArtistTracks"

    /** Row 1 of [ARTIST_TRACKS_TAB]. Data starts at row 2. */
    val ARTIST_TRACKS_HEADER = listOf(
        "user_id",
        "artist_id",
        "track_id",
        "created_at",
    )

    /**
     * The A1 column letter [header] keeps [column] in — so that reordering
     * the header moves the writes with it instead of quietly writing the
     * wrong cell.
     */
    fun columnOf(header: List<String>, column: String): String {
        val index = header.indexOf(column)
        require(index in 0..25) { "$column is not an A1 column of $header" }
        return ('A' + index).toString()
    }

    /** `count` on the [LIKES_TAB]. */
    val COUNT_COLUMN = columnOf(LIKES_HEADER, "count")

    /** `updated_at` on the [LIKES_TAB]. */
    val UPDATED_AT_COLUMN = columnOf(LIKES_HEADER, "updated_at")

    /**
     * Days a row survives without a new like (#321). Past it the row is
     * expired: the first half to read the tab clears every cell left of its
     * timestamp, leaving a tombstone with no id in it. Readers skip a row
     * whose user or id cell is empty. All three halves apply it: the
     * desktop (#321), [LikeCounter] and the Dart repository (#327), each
     * through its own copy of [CounterRetention].
     */
    const val RETENTION_DAYS = 180
}
