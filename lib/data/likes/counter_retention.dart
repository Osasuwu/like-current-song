import 'counter_sheet_schema.dart';

/// One tab's shape as far as retention goes: its timestamp sits at
/// [stampAt], and its first [idWidth] cells are the user and the ids.
class CounterTab {
  const CounterTab(this.name, this.stampAt, this.idWidth);

  final String name;
  final int stampAt;
  final int idWidth;

  /// The last column a tombstone clears: the one before the timestamp.
  String get lastIdColumn => String.fromCharCode(0x41 + stampAt - 1);
}

/// How long the counter sheet keeps a Spotify id (#321, #327).
///
/// A row whose timestamp (`updated_at` on Likes, `created_at` on ArtistTracks)
/// is older than [CounterSheetSchema.retentionDays] is expired. Whichever half
/// reads the tab first clears every cell left of the timestamp, before it
/// counts anything, and keeps the timestamp: the result, a tombstone, holds no
/// id, but the row stays, so rows other devices hold by number do not move and
/// `values.append` cannot slide into it (#278 S4). Readers skip a row whose
/// user or id cell is empty.
///
/// The Dart half of `like_spotify/core/retention.py` and the twin of
/// `CounterRetention.kt`; their tests mirror each other.
abstract final class CounterRetention {
  static const Duration retention =
      Duration(days: CounterSheetSchema.retentionDays);

  /// A cached row is re-read this long before it expires, in case a device
  /// whose clock runs ahead has cleared it already. The desktop uses the same.
  static const Duration clockMargin = Duration(days: 1);

  static final CounterTab likes = CounterTab(
    CounterSheetSchema.likesTab,
    CounterSheetSchema.likesHeader.indexOf('updated_at'),
    2,
  );

  static final CounterTab artistTracks = CounterTab(
    CounterSheetSchema.artistTracksTab,
    CounterSheetSchema.artistTracksHeader.indexOf('created_at'),
    3,
  );

  static final RegExp _shape =
      RegExp(r'^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$');

  /// The time of a sheet timestamp (`2026-12-13T09:30:00Z`, the shape every
  /// half writes), in UTC; null when [value] is not one.
  ///
  /// A cell that does not parse is kept rather than treated as expired: an
  /// unreadable cell was typed by the user, and a counter does not delete what
  /// it cannot date.
  static DateTime? parseSheetTime(Object? value) {
    if (value is! String) return null;
    final match = _shape.firstMatch(value);
    if (match == null) return null;
    final parts = <int>[
      for (var group = 1; group <= 6; group++) int.parse(match.group(group)!),
    ];
    final at = DateTime.utc(
        parts[0], parts[1], parts[2], parts[3], parts[4], parts[5]);
    // DateTime.utc rolls a day that does not exist (30 February) into the
    // next month; the other halves refuse it, so this one does too.
    final rolled = at.month != parts[1] ||
        at.day != parts[2] ||
        at.hour != parts[3] ||
        at.minute != parts[4] ||
        at.second != parts[5];
    return rolled ? null : at;
  }

  /// Whether something stamped at [stampedAt] is past retention at [now].
  /// [margin] brings the deadline forward, for a cached copy.
  static bool isExpired(
    DateTime stampedAt,
    DateTime now, {
    Duration margin = Duration.zero,
  }) =>
      now.difference(stampedAt) > retention - margin;

  /// The expired rows of [values] (a `values.get` of [tab]) at [now]: the
  /// ranges that clear them, and the rows with each of them read as its
  /// tombstone. Row 1 is the header. A row that already holds no id (a
  /// tombstone, or a row an undo blanked) is not cleared again, and neither is
  /// one whose timestamp does not parse.
  static ({List<String> ranges, List<Object?> values}) sweep(
    List<Object?> values,
    CounterTab tab,
    DateTime now,
  ) {
    final ranges = <String>[];
    final swept = <Object?>[...values];
    for (var offset = 1; offset < values.length; offset++) {
      final row = values[offset];
      if (row is! List || !_holdsIds(row, tab.idWidth)) continue;
      if (row.length <= tab.stampAt) continue;
      final stampedAt = parseSheetTime(row[tab.stampAt]);
      if (stampedAt == null || !isExpired(stampedAt, now)) continue;
      final sheetRow = offset + 1;
      ranges.add('${tab.name}!A$sheetRow:${tab.lastIdColumn}$sheetRow');
      swept[offset] = <Object?>[
        for (var cell = 0; cell < tab.stampAt; cell++) '',
        row[tab.stampAt],
      ];
    }
    return (ranges: ranges, values: swept);
  }

  /// Whether a data row is a live one: three cells or more, and none of its
  /// first [width] (the user and the ids) empty.
  static bool _holdsIds(List<Object?> row, int width) {
    if (row.length < 3) return false;
    for (var cell = 0; cell < width; cell++) {
      if ('${row[cell]}'.isEmpty) return false;
    }
    return true;
  }
}
