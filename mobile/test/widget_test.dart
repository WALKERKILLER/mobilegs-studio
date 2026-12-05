import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:mobilegs/main.dart';
import 'package:mobilegs/service.dart';
import 'package:mobilegs/ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

class CaptureApi extends StudioApi {
  CaptureApi() : super('http://localhost', '');
  @override
  Future<dynamic> json(String verb, String path, [Object? data]) async {
    expect([verb, path], ['GET', '/capture-limits']);
    return {
      'images': ['.jpg'],
      'videos': ['.mp4'],
      'min_images': 3,
      'max_files': 4,
      'max_bytes': 32,
    };
  }
}

void main() {
  test('Remote credentials require HTTPS and an origin', () {
    expect(
      StudioApi.normalize('https://studio.example.org/'),
      'https://studio.example.org',
    );
    for (final unsafe in [
      'http://studio.example.org',
      'https://name@studio.example.org',
      'https://studio.example.org/path',
    ]) {
      expect(() => StudioApi.normalize(unsafe), throwsFormatException);
    }
  });
  test('Invalid selections stay editable before a draft is created', () async {
    final api = CaptureApi();
    addTearDown(api.client.close);
    await expectLater(
      api.checkedSizes([File('one.jpg'), File('two.jpg')]),
      throwsStateError,
    );
    await expectLater(
      api.checkedSizes([File('unsupported.heic')]),
      throwsStateError,
    );
  });
  testWidgets(
    'Compact navigation opens the offline library and connection dialog',
    (tester) async {
      SharedPreferences.setMockInitialValues({});
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(const Studio());
      await tester.pumpAndSettle();
      expect(find.byType(PillSelector<int>), findsOneWidget);
      expect(find.text('连接服务'), findsOneWidget);
      await tester.tap(find.text('离线'));
      await tester.pumpAndSettle();
      expect(find.text('还没有离线场景'), findsOneWidget);
      await tester.tap(find.byTooltip('连接重建服务'));
      await tester.pumpAndSettle();
      expect(find.text('客户端凭据'), findsOneWidget);
      await tester.enterText(
        find.widgetWithText(TextField, '服务器地址'),
        'http://studio.example.org',
      );
      await tester.tap(find.widgetWithText(FilledButton, '连接'));
      await tester.pumpAndSettle();
      expect(find.textContaining('本机调试'), findsOneWidget);
      expect(find.byType(BottomSheet), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    },
  );
}
