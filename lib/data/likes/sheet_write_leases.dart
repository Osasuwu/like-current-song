import 'package:flutter/services.dart';

import '../../core/app_constants.dart';

/// A note, kept on the native side, that a counter-sheet write for a Spotify
/// user is on the wire (#340).
///
/// A disconnect clears the user's rows once the sheet answers (#323), but a
/// write sent just before it can land after that clear read the sheet. So
/// each write is bracketed: [begin] before it is sent, [end] once it has
/// answered. When a disconnect came in between, [end] has the native side
/// owe the user's rows again, on the same sheet. The note is written to disk
/// before the write goes out, so an app killed mid-write is caught up with
/// at the next start.
abstract class SheetWriteLeases {
  /// Notes a write for [userId] on [spreadsheetId]; answers the note's id,
  /// or null when none could be kept (the write then goes ahead unnoted).
  Future<String?> begin({required String userId, required String spreadsheetId});

  /// The write noted as [lease] has answered or failed.
  Future<void> end(String? lease);
}

/// [SheetWriteLeases] kept by `SpotifyDataPurge` on the native side.
class NativeSheetWriteLeases implements SheetWriteLeases {
  const NativeSheetWriteLeases();

  static const _channel = MethodChannel(AppConstants.serviceMethodChannel);

  @override
  Future<String?> begin({
    required String userId,
    required String spreadsheetId,
  }) async {
    try {
      return await _channel.invokeMethod<String>(
        'beginSpotifySheetWrite',
        <String, dynamic>{'userId': userId, 'spreadsheetId': spreadsheetId},
      );
    } catch (_) {
      // An older native half, or no channel at all: the like still counts.
      return null;
    }
  }

  @override
  Future<void> end(String? lease) async {
    if (lease == null) return;
    try {
      await _channel.invokeMethod<void>(
        'endSpotifySheetWrite',
        <String, dynamic>{'lease': lease},
      );
    } catch (_) {
      // The note stays; the next start settles it.
    }
  }
}
