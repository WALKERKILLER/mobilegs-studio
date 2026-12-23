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
  test('A multi-GiB upload gets time to finish on a slow link', () {
    expect(uploadTimeout(1024), const Duration(minutes: 15));
    expect(
      uploadTimeout(4 * 1024 * 1024 * 1024),
      greaterThan(const Duration(hours: 2)),
    );
  });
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
  testWidgets(
    'Prompt dialog keeps its controller alive while closing as keyboard retracts',
    (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);

      late BuildContext hostContext;
      await tester.pumpWidget(
        MaterialApp(
          theme: studioTheme(Brightness.light),
          darkTheme: studioTheme(Brightness.dark),
          builder: (_, child) => BackdropGroup(child: child!),
          home: Theme(
            data: studioTheme(Brightness.dark),
            child: Scaffold(
              body: Builder(
                builder: (ctx) {
                  hostContext = ctx;
                  return const SizedBox.shrink();
                },
              ),
            ),
          ),
        ),
      );

      // Submit via button while keyboard viewInsets change mid-exit animation.
      final calibrated = showPromptDialog(
        hostContext,
        title: '校准尺寸',
        body: '最后一段（当前 1.20 单位）在现实中有多长？',
        action: '校准',
        label: '实际长度',
        suffix: '厘米',
        keyboardType: const TextInputType.numberWithOptions(decimal: true),
      );
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '25.5');
      await tester.pump();
      await tester.tap(find.widgetWithText(FilledButton, '校准'));
      tester.view.viewInsets = const FakeViewPadding(bottom: 300);
      await tester.pump(const Duration(milliseconds: 50));
      tester.view.viewInsets = FakeViewPadding.zero;
      await tester.pumpAndSettle();
      expect(await calibrated, '25.5');

      // Cancel while keyboard viewInsets change mid-exit animation.
      final renamed = showPromptDialog(
        hostContext,
        title: '重命名场景',
        action: '保存',
        label: '场景名称',
        initial: '旧名称',
        maxLength: 80,
      );
      await tester.pumpAndSettle();
      expect(find.text('旧名称'), findsOneWidget);
      await tester.tap(find.widgetWithText(TextButton, '取消'));
      tester.view.viewInsets = const FakeViewPadding(bottom: 300);
      await tester.pump(const Duration(milliseconds: 50));
      tester.view.viewInsets = FakeViewPadding.zero;
      await tester.pumpAndSettle();
      expect(await renamed, isNull);

      // Submit via keyboard action while keyboard viewInsets retract.
      final noted = showPromptDialog(
        hostContext,
        title: '添加标注',
        action: '添加标注',
        label: '名称',
        hint: '例如：把手',
        maxLength: 60,
      );
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '把手');
      await tester.testTextInput.receiveAction(TextInputAction.done);
      tester.view.viewInsets = const FakeViewPadding(bottom: 300);
      await tester.pump(const Duration(milliseconds: 50));
      tester.view.viewInsets = FakeViewPadding.zero;
      await tester.pumpAndSettle();
      expect(await noted, '把手');
    },
  );
}
