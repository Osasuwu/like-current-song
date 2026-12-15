import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/data/likes/counter_retention.dart';

/// Counter rows expire 180 days after their timestamp (#321, #327). The twin
/// of `CounterRetentionTest.kt`; keep the two in step.
void main() {
  // EXPIRED is 181 days before now, KEPT 179.
  final now = DateTime.utc(2026, 9, 20);
  const expired = '2026-03-23T00:00:00Z';
  const kept = '2026-03-25T00:00:00Z';

  test('a row past 180 days is cleared up to its timestamp and one inside is '
      'kept', () {
    final values = <Object?>[
      <Object?>['user_id', 'track_id', 'count', 'backfilled', 'updated_at'],
      <Object?>['me', 't-expired', '7', 'FALSE', expired],
      <Object?>['me', 't-kept', '4', 'FALSE', kept],
    ];

    final sweep = CounterRetention.sweep(values, CounterRetention.likes, now);

    // Header, then the expired row: sheet row 2, cleared from A to D.
    expect(sweep.ranges, <String>['Likes!A2:D2']);
    expect(sweep.values[1], <Object?>['', '', '', '', expired]);
    expect(sweep.values[2], <Object?>['me', 't-kept', '4', 'FALSE', kept]);
  });

  test('tombstones, short rows and timestamps that do not parse are left '
      'alone', () {
    final values = <Object?>[
      <Object?>['user_id', 'track_id', 'count', 'backfilled', 'updated_at'],
      <Object?>['', '', '', '', expired],
      <Object?>['me', 't1', '5', 'FALSE', 'last spring'],
      <Object?>['me', 't2', '5', 'FALSE', '2026-02-30T00:00:00Z'],
      <Object?>['me', 't3', '5', 'FALSE', '2026-03-23'],
      <Object?>['me', 't4'],
    ];

    final sweep = CounterRetention.sweep(values, CounterRetention.likes, now);

    expect(sweep.ranges, isEmpty);
    expect(sweep.values, values);
  });

  test('an artist track is cleared up to its created_at', () {
    final values = <Object?>[
      <Object?>['user_id', 'artist_id', 'track_id', 'created_at'],
      <Object?>['me', 'artist-a', 't-kept', kept],
      <Object?>['me', 'artist-a', 't-expired', expired],
    ];

    final sweep =
        CounterRetention.sweep(values, CounterRetention.artistTracks, now);

    expect(sweep.ranges, <String>['ArtistTracks!A3:C3']);
    expect(sweep.values[2], <Object?>['', '', '', expired]);
  });

  test('the cut-off is 180 days to the millisecond', () {
    // The owner's decision on #321: 180 days since the row's last update.
    final stampedAt = CounterRetention.parseSheetTime(kept)!;
    const days180 = Duration(days: 180);

    expect(CounterRetention.isExpired(stampedAt, stampedAt.add(days180)),
        isFalse);
    expect(
      CounterRetention.isExpired(
        stampedAt,
        stampedAt.add(days180 + const Duration(milliseconds: 1)),
      ),
      isTrue,
    );
    expect(stampedAt, DateTime.utc(2026, 3, 25));
  });
}
