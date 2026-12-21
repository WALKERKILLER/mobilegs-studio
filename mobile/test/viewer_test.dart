import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:mobilegs/service.dart';
import 'package:mobilegs/viewer.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _OfflineApi extends StudioApi {
  _OfflineApi() : super('http://localhost', '');

  @override
  Future<File?> cachedCover(String id) async => null;

  @override
  Future<File> asset(Map scene, String name) async =>
      throw StateError('这个画质还没有下载。');
}

void main() {
  testWidgets('FPS preference survives reopening without changing quality', (
    tester,
  ) async {
    SharedPreferences.setMockInitialValues({});
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final api = _OfflineApi();
    addTearDown(api.client.close);
    Finder option(String label) =>
        find.widgetWithText(CheckedPopupMenuItem<Quality>, label);

    Future<void> open(String id, {required bool enabled}) async {
      await tester.pumpWidget(
        MaterialApp(
          home: ViewerPage(api, {'id': id, 'name': id}, key: ValueKey(id)),
        ),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('画质'));
      await tester.pumpAndSettle();
      bool checked(String label) =>
          tester.widget<CheckedPopupMenuItem<Quality>>(option(label)).checked;
      expect(checked('自动'), isTrue);
      expect(checked('显示实时帧率'), enabled);
    }

    await open('A', enabled: false);
    await tester.tap(option('显示实时帧率'));
    await tester.pumpAndSettle();
    await open('B', enabled: true);
    await tester.tap(option('显示实时帧率'));
    await tester.pumpAndSettle();
    await open('C', enabled: false);
    await tester.pumpWidget(const SizedBox());
  });
}
