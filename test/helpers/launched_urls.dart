import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

/// The URLs handed to url_launcher, in tap order. On the test host the
/// plugin is the plain method channel, so this sees exactly the URL a
/// device would be asked to open.
List<String> captureLaunchedUrls() {
  const channel = MethodChannel('plugins.flutter.io/url_launcher');
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final launched = <String>[];
  messenger.setMockMethodCallHandler(channel, (call) async {
    if (call.method == 'launch') {
      final args = call.arguments as Map<Object?, Object?>;
      launched.add(args['url']! as String);
    }
    return true;
  });
  addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
  return launched;
}
