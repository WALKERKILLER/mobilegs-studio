import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'service.dart';
import 'ui.dart';
import 'viewer.dart';

/// One soft Gaussian footprint, tinted per point by the atlas colours.
final ui.Image splatSprite = () {
  final recorder = ui.PictureRecorder();
  const r = 32.0;
  Canvas(recorder).drawCircle(
    const Offset(r, r),
    r,
    Paint()
      ..shader = ui.Gradient.radial(
        const Offset(r, r),
        r,
        const [Color(0xffffffff), Color(0x99ffffff), Color(0x00ffffff)],
        const [0, .38, 1],
      ),
  );
  return recorder.endRecording().toImageSync(64, 64);
}();

/// Where the viewer stands: shared by the painter and the gestures that move it.
class Orbit extends ChangeNotifier {
  double yaw = .7, pitch = -.42, distance = 3.6;

  /// Seconds since the stage opened; staged entrances are timed against it.
  double time = 0;
  void changed() => notifyListeners();
}

double _ease(double t) {
  final x = t.clamp(0.0, 1.0);
  return 1 - math.pow(1 - x, 3).toDouble();
}

/// Draws a live reconstruction: a turntable floor, the cloud as soft splats
/// sorted back to front, and every view as a frustum carrying its own photo.
class CloudPainter extends CustomPainter {
  CloudPainter({
    required this.orbit,
    required this.scheme,
    this.cloud,
    this.previous,
    this.sheet,
    this.arrived = -9,
    this.posed = -9,
    this.bloom = -9,
    this.still = false,
  }) : super(repaint: still ? null : orbit);

  final Orbit orbit;
  final ColorScheme scheme;
  final Preview? cloud, previous;
  final ui.Image? sheet;

  /// Orbit times at which the cloud arrived, cameras were solved and the scene finished.
  final double arrived, posed, bloom;
  final bool still;

  late double _cy, _sy, _cp, _sp, _f, _ox, _oy, _d;

  // Rotate about +Y, tilt about X, then project. Returns depth; writes screen into _p.
  final _p = Float64List(2);
  double _project(double x, double y, double z) {
    final x1 = _cy * x + _sy * z;
    final z1 = -_sy * x + _cy * z;
    final y2 = _cp * y - _sp * z1;
    final depth = _sp * y + _cp * z1 + _d;
    _p[0] = _ox + _f * x1 / depth;
    _p[1] = _oy - _f * y2 / depth;
    return depth;
  }

  @override
  void paint(Canvas canvas, Size size) {
    final t = orbit.time;
    _cy = math.cos(orbit.yaw);
    _sy = math.sin(orbit.yaw);
    _cp = math.cos(orbit.pitch);
    _sp = math.sin(orbit.pitch);
    _d = orbit.distance;
    _f = size.shortestSide * 1.1;
    _ox = size.width / 2;
    _oy = size.height * (still ? .5 : .4);
    canvas.clipRect(Offset.zero & size);
    _floor(canvas);
    final cameras = _cameras(t);
    final far = [
      for (final c in cameras)
        if (c.$1 > _d) c,
    ];
    final near = [
      for (final c in cameras)
        if (c.$1 <= _d) c,
    ];
    _drawCameras(canvas, far);
    final grow = _ease((t - arrived) / .9);
    final pulse = bloom < 0
        ? 0.0
        : math.sin(math.pi * ((t - bloom) / .9).clamp(0.0, 1.0));
    if (previous != null && grow < 1) _points(canvas, previous!, 1 - grow, 1);
    if (cloud != null) _points(canvas, cloud!, grow, 1 + .35 * pulse);
    _drawCameras(canvas, near);
  }

  void _floor(Canvas canvas) {
    for (final (radius, alpha) in [(1.5, .5), (.75, .3)]) {
      final path = Path();
      for (var i = 0; i <= 72; i++) {
        final a = i / 72 * 2 * math.pi;
        _project(radius * math.cos(a), -1.05, radius * math.sin(a));
        i == 0 ? path.moveTo(_p[0], _p[1]) : path.lineTo(_p[0], _p[1]);
      }
      canvas.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1
          ..color = scheme.outlineVariant.withValues(alpha: alpha),
      );
    }
  }

  void _points(Canvas canvas, Preview cloud, double fade, double swell) {
    final n = cloud.count;
    if (n == 0 || fade <= 0) return;
    final depth = Float64List(n);
    final sx = Float64List(n), sy = Float64List(n);
    final order = <int>[];
    for (var i = 0; i < n; i++) {
      final z = _project(
        cloud.xyz[i * 3],
        cloud.xyz[i * 3 + 1],
        cloud.xyz[i * 3 + 2],
      );
      if (z < .08) continue;
      depth[i] = z;
      sx[i] = _p[0];
      sy[i] = _p[1];
      order.add(i);
    }
    order.sort((a, b) => depth[b].compareTo(depth[a]));
    final m = order.length;
    final transforms = Float32List(m * 4);
    final rects = Float32List(m * 4);
    final colors = Int32List(m);
    final min = still ? .7 : (cloud.splats ? 1.0 : 1.5);
    for (var j = 0; j < m; j++) {
      final i = order[j];
      final raw = _f * 1.6 * cloud.sizes[i] * swell / depth[i];
      final r = raw.clamp(min, 14.0);
      // Splats too large to draw honestly fade with their footprint instead
      // of fogging the scene, as their area would spread the same colour.
      final thin = raw > 14 ? 196 / (raw * raw) : 1.0;
      final scale = r / 18;
      transforms[j * 4] = scale;
      transforms[j * 4 + 2] = sx[i] - 32 * scale;
      transforms[j * 4 + 3] = sy[i] - 32 * scale;
      rects[j * 4 + 2] = 64;
      rects[j * 4 + 3] = 64;
      final c = cloud.colors[i];
      colors[j] = ((c >>> 24) * fade * thin).round() << 24 | (c & 0xffffff);
    }
    canvas.drawRawAtlas(
      splatSprite,
      transforms,
      rects,
      colors,
      BlendMode.modulate,
      null,
      Paint()..filterQuality = FilterQuality.low,
    );
  }

  /// Each camera as (depth, view, corners): solved poses once known, else an orbit ring.
  List<(double, int, List<Offset>)> _cameras(double t) {
    final solved = cloud?.cameras.isNotEmpty == true
        ? cloud!.cameras
        : previous?.cameras ?? const [];
    final views = math.max(cloud?.views ?? 0, solved.length);
    if (views == 0 || still && solved.isEmpty) return const [];
    final out = <(double, int, List<Offset>)>[];
    for (var i = 0; i < views; i++) {
      final a = i / views * 2 * math.pi;
      var c = [1.75 * math.cos(a), .1, 1.75 * math.sin(a)];
      var fw = [-math.cos(a), -.06, -math.sin(a)];
      var up = [0.0, 1.0, 0.0];
      var scale = 1.9;
      final pose = i < solved.length ? solved[i] : null;
      if (pose != null) {
        final k = _ease((t - posed - i * .05) / 1.1);
        List<double> mix(List<double> from, int at) => [
          for (var j = 0; j < 3; j++) from[j] + (pose[at + j] - from[j]) * k,
        ];
        c = mix(c, 1);
        fw = mix(fw, 4);
        up = mix(up, 7);
        scale = 1.9 + (1 - 1.9) * k;
      }
      final right = [
        fw[1] * up[2] - fw[2] * up[1],
        fw[2] * up[0] - fw[0] * up[2],
        fw[0] * up[1] - fw[1] * up[0],
      ];
      final norm = math.sqrt(
        right[0] * right[0] + right[1] * right[1] + right[2] * right[2],
      );
      final d = .15 * scale,
          w = .1 * scale / (norm == 0 ? 1 : norm),
          h = .075 * scale;
      final corners = <Offset>[];
      final depth = _project(c[0], c[1], c[2]);
      if (depth < .1) continue;
      corners.add(Offset(_p[0], _p[1]));
      for (final (sx, sy) in [(-1, 1), (1, 1), (1, -1), (-1, -1)]) {
        final z = _project(
          c[0] + fw[0] * d + right[0] * w * sx + up[0] * h * sy,
          c[1] + fw[1] * d + right[1] * w * sx + up[1] * h * sy,
          c[2] + fw[2] * d + right[2] * w * sx + up[2] * h * sy,
        );
        if (z < .1) break;
        corners.add(Offset(_p[0], _p[1]));
      }
      if (corners.length == 5) {
        out.add((depth, pose == null ? i : pose[0].round(), corners));
      }
    }
    out.sort((a, b) => b.$1.compareTo(a.$1));
    return out;
  }

  void _drawCameras(Canvas canvas, List<(double, int, List<Offset>)> cameras) {
    if (cameras.isEmpty) return;
    final image = sheet;
    if (image != null && cloud != null) {
      final tile = cloud!.info['tile'] as List? ?? const [120, 90];
      final columns = cloud!.info['columns'] as int? ?? 10;
      final tw = (tile[0] as num).toDouble(), th = (tile[1] as num).toDouble();
      final positions = <Offset>[], uv = <Offset>[];
      for (final (_, view, q) in cameras) {
        final u = view % columns * tw, v = view ~/ columns * th;
        final tl = Offset(u, v), tr = Offset(u + tw, v);
        final br = Offset(u + tw, v + th), bl = Offset(u, v + th);
        positions.addAll([q[1], q[2], q[3], q[1], q[3], q[4]]);
        uv.addAll([tl, tr, br, tl, br, bl]);
      }
      canvas.drawVertices(
        ui.Vertices(VertexMode.triangles, positions, textureCoordinates: uv),
        BlendMode.srcOver,
        Paint()
          ..color = const Color(0xebffffff)
          ..filterQuality = FilterQuality.medium
          ..shader = ImageShader(
            image,
            TileMode.clamp,
            TileMode.clamp,
            Matrix4.identity().storage,
          ),
      );
    }
    final lines = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = still ? .6 : 1.1
      ..strokeJoin = StrokeJoin.round
      ..color = scheme.primary.withValues(alpha: .9);
    final frustum = Path();
    for (final (_, _, q) in cameras) {
      frustum.addPolygon(q.sublist(1), true);
      for (final corner in q.sublist(1)) {
        frustum
          ..moveTo(q[0].dx, q[0].dy)
          ..lineTo(corner.dx, corner.dy);
      }
    }
    canvas.drawPath(frustum, lines);
  }

  @override
  bool shouldRepaint(CloudPainter old) =>
      old.cloud != cloud ||
      old.previous != previous ||
      old.sheet != sheet ||
      old.arrived != arrived ||
      old.posed != posed ||
      old.bloom != bloom ||
      old.scheme != scheme;
}

const _trackShapes = [
  (Icons.schedule_rounded, '排队'),
  (Icons.filter_frames_outlined, '选帧'),
  (Icons.photo_camera_outlined, '定位'),
  (Icons.blur_on_rounded, '训练'),
  (Icons.inventory_2_outlined, '打包'),
];

/// Position on the five-step track; 5 once the scene is ready, -1 when stopped.
int trackIndex(String stage) =>
    const {
      'queued': 0,
      'dispatching': 0,
      'selecting': 1,
      'poses': 2,
      'training': 3,
      'packing': 4,
      'ready': 5,
    }[stage] ??
    -1;

/// The reconstruction's path as five expressive shapes: settled shapes for
/// finished steps, a living one for the current step, quiet dots ahead.
class StageTrack extends StatelessWidget {
  const StageTrack({
    super.key,
    required this.stage,
    this.progress,
    this.labels = false,
  });
  final String stage;

  /// Fraction of the current step, drawn as a ring around its shape.
  final double? progress;
  final bool labels;

  static final _shapes = [
    MaterialShapes.cookie4Sided,
    MaterialShapes.clover4Leaf,
    MaterialShapes.pentagon,
    MaterialShapes.sunny,
    MaterialShapes.cookie9Sided,
  ];

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final c = t.colorScheme;
    final at = trackIndex(stage);
    final size = labels ? 30.0 : 20.0;
    Widget node(int i) {
      final (icon, _) = _trackShapes[i];
      if (i < at) {
        return ShapeBadge(
          icon: Icons.check_rounded,
          shape: _shapes[i],
          size: size,
          background: c.primary,
          foreground: c.onPrimary,
        );
      }
      if (i == at) {
        final badge = ShapeBadge(
          icon: icon,
          shape: _shapes[i],
          size: size + (labels ? 14 : 8),
          background: c.tertiaryContainer,
          foreground: c.onTertiaryContainer,
        );
        if (progress == null) return badge;
        return Stack(
          alignment: Alignment.center,
          children: [
            SizedBox.square(
              dimension: size + (labels ? 24 : 14),
              child: CircularProgressIndicator(
                value: progress,
                strokeWidth: labels ? 3 : 2,
                strokeCap: StrokeCap.round,
                color: c.tertiary,
                backgroundColor: c.tertiary.withValues(alpha: .16),
              ),
            ),
            badge,
          ],
        );
      }
      return SizedBox.square(
        dimension: size,
        child: Center(
          child: DecoratedBox(
            decoration: ShapeDecoration(
              shape: CircleBorder(
                side: BorderSide(color: c.outline, width: 1.5),
              ),
            ),
            child: SizedBox.square(dimension: size * .42),
          ),
        ),
      );
    }

    final row = Row(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        for (var i = 0; i < 5; i++) ...[
          if (i > 0)
            Expanded(
              child: AnimatedContainer(
                duration: Durations.long2,
                curve: Easing.emphasizedDecelerate,
                height: labels ? 3 : 2,
                margin: const EdgeInsets.symmetric(horizontal: 4),
                decoration: ShapeDecoration(
                  shape: const StadiumBorder(),
                  color: i <= at ? c.primary : c.outlineVariant,
                ),
              ),
            ),
          SizedBox(
            width: size + (labels ? 24 : 14),
            height: size + (labels ? 24 : 14),
            child: Center(
              child: AnimatedSwitcher(
                duration: Durations.medium4,
                switchInCurve: Easing.emphasizedDecelerate,
                transitionBuilder: (child, a) =>
                    ScaleTransition(scale: a, child: child),
                child: KeyedSubtree(
                  key: ValueKey((i, i.compareTo(at))),
                  child: node(i),
                ),
              ),
            ),
          ),
        ],
      ],
    );
    final names = [for (final (_, name) in _trackShapes) name];
    return Semantics(
      label: at >= 5
          ? '五个步骤全部完成'
          : at < 0
          ? '重建已结束'
          : '第 ${at + 1} 步，共 5 步：${names[at]}',
      excludeSemantics: true,
      child: !labels
          ? row
          : Column(
              children: [
                row,
                const SizedBox(height: 4),
                Row(
                  children: [
                    for (var i = 0; i < 5; i++) ...[
                      if (i > 0) const Spacer(),
                      SizedBox(
                        width: size + 24,
                        child: Text(
                          names[i],
                          textAlign: TextAlign.center,
                          style: t.textTheme.labelSmall?.copyWith(
                            color: i == at ? c.tertiary : c.onSurfaceVariant,
                            fontWeight: i == at ? FontWeight.w600 : null,
                          ),
                        ),
                      ),
                    ],
                  ],
                ),
              ],
            ),
    );
  }
}

const stageHints = {
  'queued': '前面的重建完成后，计算节点会接手这一个。',
  'dispatching': '正在把素材传到计算节点。',
  'selecting': '按清晰度和视角差异，从素材里挑出最有用的画面。',
  'poses': '匹配画面间的特征点，求出每张照片是在哪里拍的。',
  'training': '成千上万个彩色 Gaussian 不断调整形状和颜色，细节会逐渐浮现。',
  'packing': '压缩模型，并准备手机上的流畅画质。',
  'ready': '可以打开场景，环绕查看、测量和标注了。',
  'canceled': '这次重建没有保留进度，可以重新开始。',
};

String grouped(num value) => value.round().toString().replaceAllMapped(
  RegExp(r'\B(?=(\d{3})+(?!\d))'),
  (_) => ',',
);

/// The facts worth reading at each step, from the latest preview.
String? stageFacts(String stage, Preview? p) {
  if (p == null) return null;
  final i = p.info;
  return switch (stage) {
    'selecting' || 'poses'
        when i['candidates'] != null && i['registered'] == null =>
      '从 ${grouped(i['candidates'])} 个候选画面中选出 ${p.views} 帧',
    'poses' || 'training' when !p.splats && i['registered'] != null =>
      '${i['registered']}/${p.views} 张照片已定位 · ${grouped(p.count)} 个特征点',
    'training' || 'packing' when p.splats =>
      '第 ${grouped(i['step'] ?? 0)} / ${grouped(i['steps'] ?? 0)} 步 · ${grouped(i['splats'] ?? p.count)} 个 Gaussian',
    _ => null,
  };
}

/// A small still of the latest preview for list rows.
class PreviewThumb extends StatelessWidget {
  const PreviewThumb({super.key, required this.preview, this.size = 56});
  final Preview preview;
  final double size;
  @override
  Widget build(BuildContext context) {
    final c = Theme.of(context).colorScheme;
    return ClipRSuperellipse(
      borderRadius: BorderRadius.circular(16),
      child: ColoredBox(
        color: const Color(0xff101412),
        child: SizedBox.square(
          dimension: size,
          child: CustomPaint(
            painter: CloudPainter(
              orbit: Orbit()..distance = 3.2,
              scheme: c,
              cloud: preview,
              still: true,
            ),
          ),
        ),
      ),
    );
  }
}

/// Watch a reconstruction happen: views gather on an orbit, fly to the poses
/// COLMAP solves, and Gaussians bloom out of the sparse cloud while training.
class LiveScene extends StatefulWidget {
  const LiveScene(this.api, this.scene, {super.key});
  final StudioApi api;
  final Map<String, dynamic> scene;
  @override
  State<LiveScene> createState() => _LiveSceneState();
}

class _LiveSceneState extends State<LiveScene>
    with SingleTickerProviderStateMixin {
  late Map<String, dynamic> scene = widget.scene;
  final orbit = Orbit();
  late final Ticker ticker = createTicker(advance);
  Preview? cloud, previous;
  ui.Image? sheet;
  double arrived = -9, posed = -9, bloom = -9, idleUntil = 0, zoom = 3.6;
  Duration last = Duration.zero;
  Timer? poll, clock;
  bool fetching = false;

  String get id => scene['id'] as String;
  String get stage => scene['stage'] as String;

  @override
  void initState() {
    super.initState();
    ticker.start();
    refresh();
    poll = Timer.periodic(const Duration(milliseconds: 2500), (_) => refresh());
    clock = Timer.periodic(const Duration(seconds: 1), (_) => setState(() {}));
  }

  @override
  void dispose() {
    poll?.cancel();
    clock?.cancel();
    ticker.dispose();
    orbit.dispose();
    super.dispose();
  }

  void advance(Duration now) {
    final dt = (now - last).inMicroseconds / 1e6;
    last = now;
    orbit.time += dt;
    if (orbit.time > idleUntil && !MediaQuery.disableAnimationsOf(context)) {
      orbit.yaw += dt * .18;
    }
    orbit.changed();
  }

  Future<void> refresh() async {
    if (fetching) return;
    fetching = true;
    try {
      final next = Map<String, dynamic>.from(
        await widget.api.json('GET', '/$id'),
      );
      if (!mounted) return;
      final was = stage;
      setState(() => scene = next);
      if (next['stage'] == 'ready' && was != 'ready') {
        bloom = orbit.time;
        HapticFeedback.mediumImpact();
      }
      if (finished.contains(next['stage'])) poll?.cancel();
      final rev = next['preview'] as int? ?? 0;
      if (rev > (cloud?.rev ?? 0)) {
        final fresh = await widget.api.preview(id, rev);
        if (!mounted) return;
        setState(() {
          if (fresh.cameras.isNotEmpty && cloud?.cameras.isEmpty != false) {
            posed = orbit.time;
          }
          previous = cloud;
          cloud = fresh;
          arrived = orbit.time;
        });
        if (fresh.views > 0 && sheet == null) {
          final image = await widget.api.viewSheet(id);
          if (mounted) setState(() => sheet = image);
        }
      }
    } catch (_) {
      // The next poll retries; the stage keeps showing the last good state.
    } finally {
      fetching = false;
    }
  }

  Future<void> stop() async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('停止重建「${scene['name']}」？'),
        content: const Text('当前进度不会保留，之后可以重试。'),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('继续重建'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: Theme.of(ctx).colorScheme.error,
              foregroundColor: Theme.of(ctx).colorScheme.onError,
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('停止重建'),
          ),
        ],
      ),
    );
    if (yes != true) return;
    try {
      await widget.api.json('POST', '/$id/cancel');
    } catch (e) {
      if (mounted) say(explain(e));
    }
    await refresh();
  }

  Future<void> retry() async {
    try {
      await widget.api.json('POST', '/$id/retry');
      setState(() {
        cloud = previous = null;
        sheet = null;
        arrived = posed = bloom = -9;
      });
      poll?.cancel();
      poll = Timer.periodic(
        const Duration(milliseconds: 2500),
        (_) => refresh(),
      );
    } catch (e) {
      if (mounted) say(explain(e));
    }
    await refresh();
  }

  void say(String text) => ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(text)));

  /// Time since the node picked the job up, from the server's stage history.
  String? elapsed() {
    final history = scene['history'] as List? ?? const [];
    DateTime? at(Map h) =>
        DateTime.tryParse('${h['at']}Z'.replaceFirst(' ', 'T'));
    final start = history
        .cast<Map>()
        .where((h) => h['stage'] != 'queued')
        .map(at)
        .firstOrNull;
    if (start == null) return null;
    final end = finished.contains(stage)
        ? at(history.last as Map) ?? DateTime.now()
        : DateTime.now();
    final s = end.toUtc().difference(start).inSeconds.clamp(0, 359999);
    String two(int n) => n.toString().padLeft(2, '0');
    return s >= 3600
        ? '${s ~/ 3600}:${two(s ~/ 60 % 60)}:${two(s % 60)}'
        : '${two(s ~/ 60)}:${two(s % 60)}';
  }

  @override
  Widget build(BuildContext context) {
    final dark = studioTheme(Brightness.dark);
    final t = dark.textTheme;
    final c = dark.colorScheme;
    final p = cloud;
    final training = stage == 'training' && p?.splats == true;
    final progress = training
        ? ((p!.info['step'] as num? ?? 0) / (p.info['steps'] as num? ?? 1))
              .toDouble()
        : null;
    final facts = stageFacts(stage, p);
    final time = elapsed();
    final waiting = p == null && !finished.contains(stage);
    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: barStyle(Brightness.dark),
      child: Theme(
        data: dark,
        child: Scaffold(
          backgroundColor: const Color(0xff0b0f0d),
          body: Stack(
            fit: StackFit.expand,
            children: [
              DecoratedBox(
                decoration: BoxDecoration(
                  gradient: RadialGradient(
                    center: const Alignment(0, -.25),
                    radius: .9,
                    colors: [
                      c.primary.withValues(alpha: .16),
                      Colors.transparent,
                    ],
                  ),
                ),
              ),
              Semantics(
                label: '重建预览。单指拖动旋转，双指缩放，双击复位。',
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onScaleStart: (_) {
                    idleUntil = double.infinity;
                    zoom = orbit.distance;
                  },
                  onScaleUpdate: (d) {
                    if (d.pointerCount == 1) {
                      orbit.yaw += d.focalPointDelta.dx * .008;
                      orbit.pitch = (orbit.pitch - d.focalPointDelta.dy * .006)
                          .clamp(-1.3, .5);
                    } else {
                      orbit.distance = (zoom / d.scale).clamp(1.6, 9.0);
                    }
                  },
                  onScaleEnd: (_) => idleUntil = orbit.time + 2.5,
                  onDoubleTap: () {
                    orbit
                      ..pitch = -.42
                      ..distance = 3.6;
                    HapticFeedback.selectionClick();
                  },
                  child: RepaintBoundary(
                    child: CustomPaint(
                      painter: CloudPainter(
                        orbit: orbit,
                        scheme: c,
                        cloud: p,
                        previous: previous,
                        sheet: sheet,
                        arrived: arrived,
                        posed: posed,
                        bloom: bloom,
                      ),
                    ),
                  ),
                ),
              ),
              if (waiting)
                IgnorePointer(
                  child: Align(
                    alignment: const Alignment(0, -.25),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const ShapeLoader(size: 72),
                        const SizedBox(height: 16),
                        Text(
                          stage == 'queued' ? '等待计算节点' : '画面马上出现',
                          style: t.titleMedium,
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
                              scene['name'],
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: t.titleMedium,
                            ),
                          ),
                        ),
                      ),
                    ),
                    if (!finished.contains(stage)) ...[
                      const SizedBox(width: 8),
                      GlassButton(
                        icon: Icons.stop_rounded,
                        tooltip: '停止重建',
                        onPressed: stop,
                      ),
                    ],
                  ],
                ),
              ),
              Positioned(
                left: 12,
                right: 12,
                bottom: MediaQuery.paddingOf(context).bottom + 12,
                child: Glass(
                  radius: 32,
                  opaque: true,
                  padding: const EdgeInsets.fromLTRB(20, 16, 20, 20),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (trackIndex(stage) >= 0) ...[
                        StageTrack(
                          stage: stage,
                          progress: progress,
                          labels: true,
                        ),
                        const SizedBox(height: 16),
                      ],
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.baseline,
                        textBaseline: TextBaseline.alphabetic,
                        children: [
                          Expanded(
                            child: Semantics(
                              liveRegion: true,
                              child: Text(
                                stageNames[stage] ?? stage,
                                style: t.headlineSmall,
                              ),
                            ),
                          ),
                          if (time != null)
                            Text(
                              time,
                              style: t.titleMedium?.copyWith(
                                color: c.onSurfaceVariant,
                                fontFeatures: const [
                                  FontFeature.tabularFigures(),
                                ],
                              ),
                            ),
                        ],
                      ),
                      const SizedBox(height: 4),
                      Text(
                        stage == 'failed'
                            ? scene['error'] ?? '重建失败'
                            : stageHints[stage] ?? '',
                        style: t.bodyMedium?.copyWith(
                          color: stage == 'failed'
                              ? c.error
                              : c.onSurfaceVariant,
                        ),
                      ),
                      if (facts != null) ...[
                        const SizedBox(height: 12),
                        Text(
                          facts,
                          style: t.labelLarge?.copyWith(
                            color: c.primary,
                            fontFeatures: const [FontFeature.tabularFigures()],
                          ),
                        ),
                      ],
                      if (stage == 'ready' ||
                          stage == 'failed' ||
                          stage == 'canceled') ...[
                        const SizedBox(height: 16),
                        FilledButton(
                          style: FilledButton.styleFrom(
                            minimumSize: const Size.fromHeight(52),
                          ),
                          onPressed: stage == 'ready'
                              ? () => Navigator.pushReplacement(
                                  context,
                                  MaterialPageRoute(
                                    builder: (_) =>
                                        ViewerPage(widget.api, scene),
                                  ),
                                )
                              : retry,
                          child: Text(stage == 'ready' ? '打开场景' : '重试'),
                        ),
                      ],
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
