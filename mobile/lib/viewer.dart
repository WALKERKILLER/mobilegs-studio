import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:share_plus/share_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:webview_flutter/webview_flutter.dart';

import 'service.dart';
import 'ui.dart';

/// Viewer presets. Smooth loads `lite.html`, the decimated first-order SH
/// asset; smooth and balanced render at the viewer's reduced resolution.
enum Quality {
  auto('自动', '先用完整模型，持续卡顿时自动切换到流畅'),
  smooth('流畅', '减量模型，适合中低端手机'),
  balanced('均衡', '完整模型，降低渲染分辨率'),
  high('高清', '完整模型，按屏幕分辨率渲染');

  const Quality(this.label, this.hint);
  final String label, hint;

  String get assetName => this == smooth ? 'lite.html' : 'viewer.html';
}

class _FrameRateBadge extends StatelessWidget {
  const _FrameRateBadge(this.fps, this.quality);

  /// Zero means the renderer is idle. A viewer without a sample shows a dash.
  final int? fps;
  final Quality quality;

  @override
  Widget build(BuildContext context) {
    final color = switch (fps) {
      null || 0 => null,
      >= 45 => const Color(0xff91e8b7),
      >= 25 => const Color(0xffffd47a),
      _ => const Color(0xffff9992),
    };
    final label = Theme.of(context).textTheme.labelMedium!;
    final reading = fps == 0
        ? const TextSpan(text: '静止')
        : TextSpan(
            children: [
              TextSpan(
                text: '${fps ?? '—'}',
                style: TextStyle(
                  color: color,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
              const TextSpan(text: ' FPS'),
            ],
          );
    return Glass(
      radius: 18,
      opaque: true,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          // Reserve room for three digits so the quality label stays still.
          SizedBox(
            width:
                MediaQuery.textScalerOf(context).scale(label.fontSize!) * 4.2,
            child: Text.rich(
              reading,
              textAlign: TextAlign.center,
              style: label,
            ),
          ),
          Text(' · ${quality.label}', style: label),
        ],
      ),
    );
  }
}

/// What a tap on the model does.
enum Tool {
  view('查看', Icons.threed_rotation_rounded),
  measure('测量', Icons.straighten_rounded),
  note('标注', Icons.push_pin_outlined),
  crop('选区', Icons.crop_free_rounded);

  const Tool(this.label, this.icon);
  final String label;
  final IconData icon;
}

class ViewerPage extends StatefulWidget {
  const ViewerPage(this.api, this.scene, {super.key});
  final StudioApi api;
  final Map scene;
  @override
  State<ViewerPage> createState() => _ViewerState();
}

class _ViewerState extends State<ViewerPage> {
  WebViewController? controller;
  HttpServer? server;
  Quality quality = Quality.auto;
  Quality renderedQuality = Quality.high;
  static const fpsKey = 'viewer-show-fps';
  bool showFps = false;
  final fps = ValueNotifier<int?>(null);
  String? problem;
  int version = 0;
  bool switched = false, ready = false, hinting = true;
  Timer? hintTimer, readyTimer;
  Tool tool = Tool.view;

  /// The page's tool state, as last reported on the ToolEvent channel.
  Map tools = const {};
  String get scaleKey => 'scale-${widget.scene['id']}';

  @override
  void initState() {
    super.initState();
    SharedPreferences.getInstance().then((prefs) {
      if (!mounted || prefs.getBool(fpsKey) != true) return;
      setState(() => showFps = true);
      if (ready) syncFps();
    });
    load();
    hintTimer = Timer(const Duration(seconds: 4), () {
      if (mounted) setState(() => hinting = false);
    });
    if (widget.api.connected) {
      widget.api.asset(widget.scene, 'cover.jpg').ignore();
    }
  }

  @override
  void dispose() {
    version++;
    hintTimer?.cancel();
    readyTimer?.cancel();
    fps.dispose();
    server?.close(force: true);
    super.dispose();
  }

  void say(String text) => ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(text)));

  Future<void> toggleFps() async {
    setState(() => showFps = !showFps);
    fps.value = null;
    if (ready) syncFps();
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool(fpsKey, showFps);
  }

  Future<void> syncFps() async {
    final ctl = controller;
    if (ctl == null) return;
    if (!showFps) {
      await ctl.runJavaScript('window.mgsStopFps?.()');
      return;
    }
    final script = await rootBundle.loadString('assets/viewer_fps.js');
    if (mounted && ctl == controller && showFps) {
      await ctl.runJavaScript(script);
    }
  }

  Future<void> load() async {
    final current = ++version;
    var preset = quality == Quality.auto
        ? (switched ? Quality.smooth : Quality.high)
        : quality;
    readyTimer?.cancel();
    fps.value = null;
    setState(() {
      controller = null;
      problem = null;
      ready = false;
      tool = Tool.view;
      tools = const {};
    });
    try {
      File file;
      try {
        file = await widget.api.asset(widget.scene, preset.assetName);
      } catch (_) {
        if (current != version || quality != Quality.auto) rethrow;
        // Offline auto mode may have only one file. If the lite file is
        // missing, still reduce resolution on the full model.
        preset = switched ? Quality.balanced : Quality.smooth;
        file = await widget.api.asset(widget.scene, preset.assetName);
      }
      if (!mounted || current != version) return;
      await server?.close(force: true);
      final srv = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      if (!mounted || current != version) {
        await srv.close(force: true);
        return;
      }
      server = srv;
      renderedQuality = preset;
      if (switched) {
        say('画面持续卡顿，已切换到${renderedQuality.label}画质');
        showHint();
      }
      final url = Uri.http('127.0.0.1:${srv.port}', '/viewer', {
        'lang': 'zh-CN',
        'webgl': '',
        'quality': renderedQuality == Quality.high ? 'high' : 'performance',
        'stochastic': 'off',
        'noui': '',
      });
      srv.listen((r) async {
        try {
          if (r.method == 'GET' && r.uri.path == '/notes.json') {
            final notes = File('${file.parent.path}/notes.json');
            r.response.headers.contentType = ContentType.json;
            r.response.write(
              await notes.exists() ? await notes.readAsString() : '[]',
            );
          } else if (r.uri.path != '/viewer' || r.method != 'GET') {
            r.response.statusCode = 404;
          } else {
            r.response.headers.contentType = ContentType.html;
            r.response.contentLength = await file.length();
            await r.response.addStream(file.openRead());
          }
          await r.response.close();
        } on IOException {
          /* Viewer closed while streaming. */
        }
      });
      final ctl = WebViewController();
      await ctl.setJavaScriptMode(JavaScriptMode.unrestricted);
      await ctl.setBackgroundColor(Colors.black);
      await ctl.addJavaScriptChannel(
        'FrameRate',
        onMessageReceived: (m) {
          if (!mounted || current != version) return;
          if (m.message == 'slow') {
            if (quality == Quality.auto && renderedQuality == Quality.high) {
              switched = true;
              load();
            }
          } else if (showFps && ready) {
            final value = int.tryParse(m.message);
            if (value != null && value >= 0) fps.value = value;
          }
        },
      );
      await ctl.addJavaScriptChannel(
        'SceneReady',
        onMessageReceived: (m) {
          if (!mounted || current != version) return;
          setState(() => ready = true);
          if (showFps && m.message == 'ready') syncFps();
        },
      );
      await ctl.addJavaScriptChannel(
        'ToolEvent',
        onMessageReceived: (m) {
          if (!mounted || current != version) return;
          final event = jsonDecode(m.message);
          if (event is! Map) return;
          switch (event['type']) {
            case 'state':
              setState(() => tools = event);
            case 'placed':
              HapticFeedback.selectionClick();
              if (event['mode'] == 'note') name();
            case 'miss':
              HapticFeedback.lightImpact();
              say('没有点到模型表面，换个位置再试');
            case 'failed':
              say('没有完成，请等场景加载完再试');
          }
        },
      );
      await ctl.addJavaScriptChannel(
        'Snapshot',
        onMessageReceived: (m) async {
          const prefix = 'data:image/jpeg;base64,';
          if (!m.message.startsWith(prefix)) return;
          try {
            final out = File('${file.parent.path}/snapshot.jpg');
            await out.writeAsBytes(
              base64Decode(m.message.substring(prefix.length)),
            );
            await shareFile(out);
          } catch (_) {
            if (mounted) say('无法保存截图，请检查剩余空间');
          }
        },
      );
      await ctl.addJavaScriptChannel(
        'Annotations',
        onMessageReceived: (m) async {
          if (m.message.length > 50000) return;
          final items = jsonDecode(m.message);
          if (items is! List || items.length > 100) return;
          await File('${file.parent.path}/notes.json')
              .writeAsString(jsonEncode(items));
        },
      );
      await ctl.addJavaScriptChannel(
        'ViewMetrics',
        onMessageReceived: (m) async {
          if (m.message.length > 2048) return;
          try {
            final report = jsonDecode(m.message);
            if (report is! Map || report['frames'] != 120) return;
            final out = File('${file.parent.path}/viewer-metrics.json');
            await out.writeAsString(jsonEncode(report));
            if (mounted) {
              say(
                '${(report['avg_fps'] as num).toStringAsFixed(1)} FPS · '
                'p95 ${(report['p95_frame_ms'] as num).toStringAsFixed(1)} ms',
              );
            }
            await shareFile(out);
          } catch (_) {
            if (mounted) say('无法保存测评结果，请检查剩余空间');
          }
        },
      );
      if (widget.api.connected) {
        await ctl.addJavaScriptChannel(
          'CropExport',
          onMessageReceived: (m) async {
            try {
              if (m.message.length > 1000) return;
              final req =
                  http.Request(
                      'POST',
                      widget.api.uri('/${widget.scene['id']}/crop'),
                    )
                    ..headers.addAll(widget.api.headers)
                    ..headers['Content-Type'] = 'application/json'
                    ..body = m.message;
              final r = await widget.api.client.send(req);
              await widget.api.check(r);
              final out = File('${file.parent.path}/selection.ply');
              await r.stream.pipe(out.openWrite());
              await shareFile(out);
            } catch (e) {
              if (mounted) say(explain(e));
            }
          },
        );
      }
      await ctl.setNavigationDelegate(
        NavigationDelegate(
          onNavigationRequest: (r) => r.url == url.toString() || !r.isMainFrame
              ? NavigationDecision.navigate
              : NavigationDecision.prevent,
          onPageFinished: (_) async {
            if (current != version) return;
            // Keep auto quality independent of the optional badge: an idle
            // scene draws no frames and must not trigger a downgrade.
            if (quality == Quality.auto && preset == Quality.high) {
              await ctl.runJavaScript(
                '''let t=performance.now(), n=0, slow=0;function sample(now){n++;if(now-t>2000){slow=(n*1000/(now-t)<22)?slow+1:0;n=0;t=now;if(slow>=3){FrameRate.postMessage('slow');return;}}requestAnimationFrame(sample);}setTimeout(()=>requestAnimationFrame(sample),3000);''',
              );
            }
            final scale = (await SharedPreferences.getInstance()).getDouble(
              scaleKey,
            );
            if (scale != null) {
              await ctl.runJavaScript('window.mgs?.setScale($scale)');
            }
            showGestureHint();
            // Never trap the reader behind the cover if the page stays silent.
            readyTimer = Timer(const Duration(seconds: 15), () {
              if (mounted && current == version) setState(() => ready = true);
            });
          },
        ),
      );
      await ctl.loadRequest(url);
      if (mounted && current == version) {
        setState(() => controller = ctl);
        if (ready && showFps) syncFps();
      }
    } catch (e) {
      if (mounted && current == version) setState(() => problem = explain(e));
    }
  }

  void showHint() {
    hintTimer?.cancel();
    setState(() => hinting = true);
    hintTimer = Timer(const Duration(seconds: 3), () {
      if (mounted) setState(() => hinting = false);
    });
  }

  Future<void> showGestureHint() async {
    final prefs = await SharedPreferences.getInstance();
    if (prefs.getBool('viewer-hint') == true || !mounted) return;
    await prefs.setBool('viewer-hint', true);
    say('单指拖动旋转，双指缩放或平移；测量和标注在底部工具里');
  }

  void use(Tool next) {
    setState(() => tool = next);
    controller?.runJavaScript("window.mgs?.setMode('${next.name}')");
  }

  void run(String call) => controller?.runJavaScript('window.mgs?.$call');

  /// Names the point just placed in note mode; cancelling drops the point.
  Future<void> name() async {
    final field = TextEditingController();
    final label = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('添加标注'),
        content: TextField(
          controller: field,
          autofocus: true,
          maxLength: 60,
          decoration: const InputDecoration(labelText: '名称', hintText: '例如：把手'),
          onSubmitted: (v) => Navigator.pop(ctx, v),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, field.text),
            child: const Text('添加标注'),
          ),
        ],
      ),
    );
    field.dispose();
    if (label == null || label.trim().isEmpty) return run('undo()');
    run('addNote(${jsonEncode(label)})');
  }

  /// Turns the last measured segment into a ruler for every later reading.
  Future<void> calibrate() async {
    final field = TextEditingController();
    final cm = await showDialog<double>(
      context: context,
      builder: (ctx) {
        void submit() => Navigator.pop(ctx, double.tryParse(field.text));
        return AlertDialog(
          title: const Text('校准尺寸'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('最后一段（当前 ${tools['last']}）在现实中有多长？之后的测量都按这个比例换算。'),
              const SizedBox(height: 16),
              TextField(
                controller: field,
                autofocus: true,
                keyboardType: const TextInputType.numberWithOptions(
                  decimal: true,
                ),
                decoration: const InputDecoration(
                  labelText: '实际长度',
                  suffixText: '厘米',
                ),
                onSubmitted: (_) => submit(),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('取消'),
            ),
            FilledButton(onPressed: submit, child: const Text('校准')),
          ],
        );
      },
    );
    field.dispose();
    final ctl = controller;
    if (cm == null || cm <= 0 || ctl == null) return;
    final scale = await ctl.runJavaScriptReturningResult(
      'window.mgs?.calibrate(${cm / 100}) ?? 0',
    );
    final value = scale is num ? scale.toDouble() : double.tryParse('$scale');
    if (value == null || value <= 0) return;
    await (await SharedPreferences.getInstance()).setDouble(scaleKey, value);
    HapticFeedback.mediumImpact();
  }

  void snapshot() => run(
    'snapshot().then(u => Snapshot.postMessage(u))'
    ".catch(() => ToolEvent.postMessage('{\"type\":\"failed\"}'))",
  );

  void benchmark() {
    say('正在沿固定路径采样 120 帧…');
    run(
      'benchmark().then(r => ViewMetrics.postMessage(JSON.stringify(r)))'
      ".catch(() => ToolEvent.postMessage('{\"type\":\"failed\"}'))",
    );
  }

  Future<void> export(String name) async {
    try {
      await shareFile(await widget.api.asset(widget.scene, name));
    } catch (e) {
      if (mounted) say(explain(e));
    }
  }

  Future<void> shareFile(File f) async {
    if (!mounted) return;
    final bounds = context.findRenderObject() as RenderBox;
    await SharePlus.instance.share(
      ShareParams(
        files: [XFile(f.path)],
        subject: widget.scene['name'],
        sharePositionOrigin: bounds.localToGlobal(Offset.zero) & bounds.size,
      ),
    );
  }

  Future<void> shareLink(bool enable) async {
    try {
      final result = await widget.api.json(
        'PUT',
        '/${widget.scene['id']}/sharing?enabled=$enable',
      );
      if (!mounted) return;
      if (!enable) return say('公开链接已关闭，之前分享的链接不能再打开');
      final bounds = context.findRenderObject() as RenderBox;
      await SharePlus.instance.share(
        ShareParams(
          text: '${widget.api.origin}${result['path']}',
          sharePositionOrigin: bounds.localToGlobal(Offset.zero) & bounds.size,
        ),
      );
    } catch (e) {
      if (mounted) say(explain(e));
    }
  }

  Widget cover() {
    final id = widget.scene['id'];
    const blank = SizedBox.expand();
    final image = widget.api.connected
        ? Image.network(
            widget.api.uri('/$id/assets/cover.jpg').toString(),
            headers: widget.api.headers,
            fit: BoxFit.cover,
            errorBuilder: (_, _, _) => blank,
          )
        : FutureBuilder<File?>(
            future: widget.api.cachedCover(id),
            builder: (_, snap) => snap.data == null
                ? blank
                : Image.file(snap.data!, fit: BoxFit.cover),
          );
    return Hero(tag: 'cover-$id', child: image);
  }

  /// The card above the tool selector: what the current tool has found and
  /// what it can do next.
  Widget inspector(TextTheme t, ColorScheme c) {
    final points = tools['points'] as int? ?? 0;
    final corners = tools['corners'] as int? ?? 0;
    final notes = tools['notes'] as int? ?? 0;
    final quiet = t.bodyMedium?.copyWith(color: c.onSurfaceVariant);
    const tabular = [FontFeature.tabularFigures()];
    Widget card(List<Widget> children) => Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 420),
        child: Glass(
          radius: 28,
          opaque: true,
          padding: const EdgeInsets.fromLTRB(20, 12, 8, 12),
          child: Row(children: children),
        ),
      ),
    );
    Widget icon(IconData i, String tip, VoidCallback? f) =>
        IconButton(tooltip: tip, onPressed: f, icon: Icon(i));
    switch (tool) {
      case Tool.view:
        return AnimatedOpacity(
          opacity: hinting ? 1 : 0,
          duration: Durations.medium2,
          child: Glass(
            radius: 16,
            opaque: true,
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
            child: Text(
              switched
                  ? '已切换到${renderedQuality.label}画质'
                  : '${quality.label} · ${quality.hint}',
              style: t.bodySmall,
            ),
          ),
        );
      case Tool.measure:
        final total = tools['total'] as String?;
        return card([
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  total ?? (points == 1 ? '再点一处' : '轻点放下起点'),
                  style: (total == null ? t.titleMedium : t.headlineMedium)
                      ?.copyWith(fontFeatures: tabular),
                ),
                Text(
                  total == null
                      ? '在模型表面依次轻点，量出折线长度'
                      : tools['calibrated'] == true
                      ? '${tools['segments']} 段 · 已按实际尺寸校准'
                      : '${tools['segments']} 段 · 校准后显示实际尺寸',
                  style: quiet,
                ),
              ],
            ),
          ),
          icon(
            Icons.undo_rounded,
            '撤销上一个点',
            points > 0 ? () => run('undo()') : null,
          ),
          icon(
            Icons.square_foot_rounded,
            '用最后一段校准尺寸',
            points > 1 ? calibrate : null,
          ),
          icon(
            Icons.delete_sweep_outlined,
            '清除测量',
            points > 0 ? () => run('clear()') : null,
          ),
        ]);
      case Tool.note:
        return card([
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  notes == 0 ? '还没有标注' : '$notes 条标注',
                  style: t.titleMedium?.copyWith(fontFeatures: tabular),
                ),
                Text('轻点模型表面，给那个位置起个名字', style: quiet),
              ],
            ),
          ),
          icon(
            Icons.undo_rounded,
            '撤销上一条标注',
            notes > 0 ? () => run('undo()') : null,
          ),
        ]);
      case Tool.crop:
        return card([
          Expanded(
            child: corners < 2
                ? Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        corners == 0 ? '轻点选区的一角' : '再点对角',
                        style: t.titleMedium,
                      ),
                      Text('两点围出一个盒子，导出其中或其外的高斯点', style: quiet),
                    ],
                  )
                : Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      FilledButton.tonal(
                        onPressed: () => run('crop(false)'),
                        child: const Text('导出选区内'),
                      ),
                      OutlinedButton(
                        onPressed: () => run('crop(true)'),
                        child: const Text('导出选区外'),
                      ),
                    ],
                  ),
          ),
          icon(
            Icons.delete_sweep_outlined,
            '清除选区',
            corners > 0 ? () => run('clear()') : null,
          ),
        ]);
    }
  }

  @override
  Widget build(BuildContext context) {
    final dark = studioTheme(Brightness.dark);
    final t = dark.textTheme;
    final c = dark.colorScheme;
    final online = widget.api.connected;
    final covered = !ready || problem != null;
    final status = problem == null
        ? Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const ShapeLoader(size: 64),
              const SizedBox(height: 24),
              Text('正在打开场景', style: t.titleMedium),
              const SizedBox(height: 4),
              Text(
                '首次打开需要下载，之后没有网络也能查看',
                textAlign: TextAlign.center,
                style: t.bodyMedium?.copyWith(color: c.onSurfaceVariant),
              ),
            ],
          )
        : Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(
                Icons.view_in_ar_outlined,
                size: 40,
                color: c.onSurfaceVariant,
              ),
              const SizedBox(height: 16),
              Text('场景没有打开', style: t.titleMedium),
              const SizedBox(height: 4),
              Text(
                problem!,
                textAlign: TextAlign.center,
                style: t.bodyMedium?.copyWith(color: c.onSurfaceVariant),
              ),
              const SizedBox(height: 24),
              FilledButton.tonal(onPressed: load, child: const Text('重试')),
            ],
          );
    final share = PopupMenuButton<VoidCallback>(
      tooltip: '分享与导出',
      icon: const Icon(Icons.ios_share_rounded),
      onSelected: (action) => action(),
      itemBuilder: (_) => [
        if (online) ...[
          PopupMenuItem(
            value: () => shareLink(true),
            child: const Text('分享公开链接'),
          ),
          PopupMenuItem(
            value: () => shareLink(false),
            child: const Text('关闭公开链接'),
          ),
          const PopupMenuDivider(),
        ],
        PopupMenuItem(
          value: () => export('viewer.html'),
          child: const Text('分享离线查看器'),
        ),
        PopupMenuItem(
          value: () => export('scene.ply'),
          child: const Text('导出 PLY'),
        ),
        PopupMenuItem(
          value: () => export('scene.sog'),
          child: const Text('导出 SOG'),
        ),
        PopupMenuItem(
          value: () => export('metrics.json'),
          child: const Text('导出重建指标'),
        ),
        const PopupMenuDivider(),
        PopupMenuItem(
          enabled: !covered,
          value: snapshot,
          child: const Text('分享截图'),
        ),
        PopupMenuItem(
          enabled: !covered,
          value: benchmark,
          child: const Text('测评渲染性能'),
        ),
      ],
    );
    final picker = PopupMenuButton<Quality>(
      tooltip: '画质',
      icon: const Icon(Icons.tune_rounded),
      initialValue: quality,
      onSelected: (q) {
        quality = q;
        switched = false;
        showHint();
        load();
      },
      itemBuilder: (_) => [
        for (final q in Quality.values)
          CheckedPopupMenuItem(
            value: q,
            checked: q == quality,
            child: ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(q.label),
              subtitle: Text(q.hint),
            ),
          ),
        const PopupMenuDivider(),
        CheckedPopupMenuItem(
          checked: showFps,
          onTap: toggleFps,
          child: const Text('显示实时帧率'),
        ),
      ],
    );
    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: barStyle(Brightness.dark),
      child: Theme(
        data: dark,
        child: Scaffold(
          backgroundColor: Colors.black,
          extendBody: true,
          body: Stack(
            fit: StackFit.expand,
            children: [
              if (controller != null) WebViewWidget(controller: controller!),
              IgnorePointer(
                ignoring: !covered,
                child: AnimatedOpacity(
                  opacity: covered ? 1 : 0,
                  duration: Durations.long2,
                  curve: Easing.standard,
                  child: Stack(
                    fit: StackFit.expand,
                    children: [
                      const ColoredBox(color: Colors.black),
                      cover(),
                      const DecoratedBox(
                        decoration: BoxDecoration(
                          gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            colors: [Color(0x99000000), Color(0xcc000000)],
                          ),
                        ),
                      ),
                      Center(
                        child: Padding(
                          padding: const EdgeInsets.all(32),
                          child: status,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              Positioned(
                left: 12,
                right: 12,
                top: MediaQuery.paddingOf(context).top + 8,
                child: Row(
                  children: [
                    GlassButton(
                      icon: Icons.arrow_back_rounded,
                      tooltip: '返回',
                      onPressed: () => Navigator.maybePop(context),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Glass(
                        radius: 24,
                        opaque: true,
                        padding: const EdgeInsets.symmetric(horizontal: 16),
                        child: SizedBox(
                          height: 48,
                          child: Align(
                            alignment: AlignmentDirectional.centerStart,
                            child: Text(
                              widget.scene['name'],
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: t.titleMedium,
                            ),
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    GlassButton(
                      icon: Icons.center_focus_strong_outlined,
                      tooltip: '回到初始视角',
                      onPressed: covered
                          ? null
                          : () => controller?.runJavaScript(
                              'window.mgsResetView?.()',
                            ),
                    ),
                    const SizedBox(width: 8),
                    Glass(radius: 24, opaque: true, child: picker),
                    const SizedBox(width: 8),
                    Glass(radius: 24, opaque: true, child: share),
                  ],
                ),
              ),
              if (showFps && !covered)
                Positioned(
                  left: 12,
                  top: MediaQuery.paddingOf(context).top + 64,
                  child: IgnorePointer(
                    child: ValueListenableBuilder<int?>(
                      valueListenable: fps,
                      builder: (_, value, _) =>
                          _FrameRateBadge(value, renderedQuality),
                    ),
                  ),
                ),
            ],
          ),
          bottomNavigationBar: SafeArea(
            minimum: const EdgeInsets.only(bottom: 16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                AnimatedSwitcher(
                  duration: Durations.medium2,
                  switchInCurve: Easing.emphasizedDecelerate,
                  switchOutCurve: Easing.emphasizedAccelerate,
                  transitionBuilder: (child, a) => FadeTransition(
                    opacity: a,
                    child: SlideTransition(
                      position: Tween(
                        begin: const Offset(0, .15),
                        end: Offset.zero,
                      ).animate(a),
                      child: child,
                    ),
                  ),
                  child: KeyedSubtree(
                    key: ValueKey(tool),
                    child: inspector(t, c),
                  ),
                ),
                const SizedBox(height: 8),
                PillSelector<Tool>(
                  values: [
                    for (final v in Tool.values)
                      if (v != Tool.crop || online) v,
                  ],
                  selected: tool,
                  itemWidth: 76,
                  icon: (v, _) => v.icon,
                  label: (v) => v.label,
                  onChanged: covered ? null : use,
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
