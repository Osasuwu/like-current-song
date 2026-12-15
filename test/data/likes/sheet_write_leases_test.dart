import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:like_spotify_mobile_app/core/app_constants.dart';
import 'package:like_spotify_mobile_app/data/likes/sheet_write_leases.dart';

/// The Dart half of a counter-sheet write's note (#340). The method names
/// and arguments are what MainActivity answers; a wrong one leaves a write
/// made across a disconnect unowed.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel(AppConstants.serviceMethodChannel);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const leases = NativeSheetWriteLeases();
  late List<MethodCall> calls;

  void nativeAnswers(Object? Function(MethodCall call) answer) {
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return answer(call);
    });
  }

  setUp(() => calls = <MethodCall>[]);
  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  test('a write is noted with its user and sheet, and its end by the note',
      () async {
    nativeAnswers((call) => call.method == 'beginSpotifySheetWrite' ? 'lease-1' : null);

    final lease = await leases.begin(userId: 'user-1', spreadsheetId: 'sheet-1');
    await leases.end(lease);

    expect(lease, 'lease-1');
    expect(calls.map((call) => call.method),
        <String>['beginSpotifySheetWrite', 'endSpotifySheetWrite']);
    expect(calls.first.arguments,
        <String, dynamic>{'userId': 'user-1', 'spreadsheetId': 'sheet-1'});
    expect(calls.last.arguments, <String, dynamic>{'lease': 'lease-1'});
  });

  test('a native half that cannot note it lets the write go ahead unnoted',
      () async {
    nativeAnswers((_) => throw PlatformException(code: 'notImplemented'));

    final lease = await leases.begin(userId: 'user-1', spreadsheetId: 'sheet-1');
    await leases.end(lease);

    expect(lease, isNull);
    expect(calls.map((call) => call.method), <String>['beginSpotifySheetWrite']);
  });
}
