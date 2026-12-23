import 'dart:async';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:camera/camera.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'scan.dart';
import 'ui.dart';

const _attitude = EventChannel('mobilegs/attitude');

const captureResolutions = [
  ResolutionPreset.veryHigh,
  ResolutionPreset.ultraHigh,
  ResolutionPreset.high,
];

ResolutionPreset nextCaptureResolution(ResolutionPreset current) {
  final idx = captureResolutions.indexOf(current);
  return captureResolutions[(idx + 1) % captureResolutions.length];
}

String captureResolutionLabel(ResolutionPreset preset) => switch (preset) {
  ResolutionPreset.veryHigh => '1080p',
  ResolutionPreset.ultraHigh => '4K',
  ResolutionPreset.high => '720p',
  _ => '标清',
};

/// Frame rate asked of the camera. A frame cannot expose for longer than its
/// frame period, so 60 fps keeps exposures within 1/60 s where indoor auto
/// exposure at 30 fps often runs to 1/30 s. The plugin cannot set the shutter
/// itself; on Android `camera_android_camerax` applies `fps` via Camera2Interop
/// (`CONTROL_AE_TARGET_FPS_RANGE`) and keeps the last non-null range across
/// re-initialisations, so Android falls back to [fallbackCaptureFps] instead of
/// `null`.
const captureFps = 60, fallbackCaptureFps = 30;

/// Target frame rate to pass to [CameraController].
int? requestedCaptureFps({required bool fastFrames, required bool android}) =>
    fastFrames ? captureFps : (android ? fallbackCaptureFps : null);

/// Fallback limits used when the server's `/capture-limits` response has not
/// arrived yet, matching the defaults in `shared/protocol.py`.
const defaultMaxUploadBytes = 4 * 1024 * 1024 * 1024;
const defaultMaxVideoSeconds = 600;

/// Video bit rate for each preset, in bits per second.
int captureBitrate(ResolutionPreset preset) => switch (preset) {
  ResolutionPreset.ultraHigh => 40000000,
  ResolutionPreset.veryHigh => 20000000,
  _ => 10000000,
};

/// Longest recording, in whole seconds, that fits [maxBytes] at [preset]'s
/// bit rate, keeping a tenth for the container and encoder overshoot, and
/// that the worker still accepts ([maxSeconds]).
int recordingLimit(
  int maxBytes,
  ResolutionPreset preset, {
  int maxSeconds = defaultMaxVideoSeconds,
}) => math.min(
  maxSeconds,
  (maxBytes * 8 * .9 / captureBitrate(preset)).floor(),
);

/// Countdown prompt shown during the last 15 seconds before auto-stop, or null.
String? recordingCountdownNotice(int elapsed, int limit) {
  final remaining = limit - elapsed;
  if (remaining > 15) return null;
  return remaining > 0 ? '还剩 $remaining 秒，到时自动结束录像' : '正在结束录像';
}

/// A camera that coaches a reconstruction-grade capture: a dial fills as the
/// phone circles the subject, tracked texture shows how well each view
/// overlaps the last one, and photos take themselves when a new angle is steady.
///
/// A recording stops by itself before it outgrows [maxBytes], the server's
/// upload limit, or runs longer than [maxSeconds], the longest video it accepts.
class CapturePage extends StatefulWidget {
  const CapturePage({
    super.key,
    this.maxBytes = defaultMaxUploadBytes,
    this.maxSeconds = defaultMaxVideoSeconds,
  });
  final int? maxBytes;
  final int maxSeconds;
  @override
  State<CapturePage> createState() => _CaptureState();
}

enum _Tone { good, fair, poor }

class _CaptureState extends State<CapturePage>
    with WidgetsBindingObserver, SingleTickerProviderStateMixin {
  CameraController? camera;
  ResolutionPreset resolution = ResolutionPreset.veryHigh;
  bool busy = false, video = true, auto = true, aeAfLocked = false;
  bool confirmingLeave = false;

  /// Whether to ask for [captureFps]; dropped when the device refuses it.
  bool fastFrames = true;
  String? failure;
  int generation = 0;
  DateTime? recordingSince;
  Timer? clock;
  final photos = <File>[];

  final scan = ScanTracker();
  StreamSubscription<dynamic>? attitude;
  double? sensorTime;
  late final Ticker ticker;
  final now = ValueNotifier<double>(0);

  /// Tracking against the latest keyframe, in [Luma] pixels.
  Luma? frame;
  List<(int, int)?> tracked = const [];
  List<(int, int)> texture = const [];
  int seeded = 0, marks = 0, breaks = 0;
  double overlap = 1, sharpness = 0, clipped = 0, shift = 0, quality = 0;
  double lastAnalysis = -1, lastMark = -1;
  double? readyAt;
  bool lost = false;

  bool get recording => camera?.value.isRecordingVideo ?? false;
  bool get started => video ? recording : photos.isNotEmpty;
  int get views => video ? marks : photos.length;
  Shortfall? get missing => shortfall(scan, views);
  int? get limit => widget.maxBytes == null
      ? widget.maxSeconds
      : recordingLimit(
          widget.maxBytes!,
          resolution,
          maxSeconds: widget.maxSeconds,
        );
  int get seconds => recordingSince == null
      ? 0
      : math.max(0, DateTime.now().difference(recordingSince!).inSeconds);
  bool get steady => scan.steady && shift < 7;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    ticker = createTicker((t) => now.value = t.inMicroseconds / 1e6)..start();
    attitude = _attitude.receiveBroadcastStream().listen(
      orient,
      onError: (_) {},
    );
    open();
  }

  @override
  void dispose() {
    generation++;
    clock?.cancel();
    attitude?.cancel();
    ticker.dispose();
    now.dispose();
    WidgetsBinding.instance.removeObserver(this);
    camera?.dispose();
    super.dispose();
  }

  void orient(dynamic event) {
    final v = event as Float64List;
    final dt = sensorTime == null ? 0.0 : (v[6] - sensorTime!).clamp(0.0, .2);
    sensorTime = v[6];
    scan.turnLimit = video ? videoTurnLimit : photoTurnLimit;
    scan.orient(v[0], v[1], v[2], v[3], v[4], v[5], dt);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.inactive) {
      generation++;
      final c = camera;
      camera = null;
      c?.dispose();
      clock?.cancel();
      recordingSince = null;
      if (mounted) setState(() {});
    }
    if (state == AppLifecycleState.resumed && camera == null) open();
  }

  Future<void> _setCameraLock(CameraController c, bool locked) async {
    var ok = false;
    try {
      await c.setExposureMode(locked ? ExposureMode.locked : ExposureMode.auto);
      ok = true;
    } catch (_) {}
    try {
      await c.setFocusMode(locked ? FocusMode.locked : FocusMode.auto);
      ok = true;
    } catch (_) {}
    if (!mounted || camera != c) return;
    if (!locked || ok) setState(() => aeAfLocked = locked && ok);
  }

  /// Keeps the optics identical across views, since SfM shares one set of intrinsics:
  /// no flash, the main lens at 1×, and no electronic stabilization warping frames.
  Future<void> _fixOptics(CameraController c) async {
    try {
      await c.setFlashMode(FlashMode.off);
    } catch (_) {}
    try {
      final low = await c.getMinZoomLevel();
      final high = await c.getMaxZoomLevel();
      await c.setZoomLevel(1.0.clamp(low, high));
    } catch (_) {}
    try {
      await c.setVideoStabilizationMode(
        VideoStabilizationMode.off,
        allowFallback: false,
      );
    } catch (_) {}
  }

  Future<void> open() async {
    final version = ++generation;
    final old = camera;
    camera = null;
    aeAfLocked = false;
    await old?.dispose();
    if (!mounted || version != generation) return;
    setState(() => failure = null);
    CameraController? c;
    try {
      final all = await availableCameras();
      if (!mounted || version != generation) return;
      final lens = all.firstWhere(
        (v) => v.lensDirection == CameraLensDirection.back,
        orElse: () => all.first,
      );
      c = CameraController(
        lens,
        resolution,
        enableAudio: false,
        fps: requestedCaptureFps(
          fastFrames: fastFrames,
          android: Platform.isAndroid,
        ),
        videoBitrate: captureBitrate(resolution),
        imageFormatGroup: Platform.isIOS
            ? ImageFormatGroup.bgra8888
            : ImageFormatGroup.yuv420,
      );
      await c.initialize();
      if (!mounted || version != generation) {
        await c.dispose();
        return;
      }
      await _fixOptics(c);
      camera = c;
      if (c.supportsImageStreaming()) await c.startImageStream(analyze);
      if (mounted) setState(() {});
    } catch (_) {
      await c?.dispose();
      if (mounted && generation == version && fastFrames) {
        fastFrames = false;
        await open();
        return;
      }
      if (mounted &&
          generation == version &&
          resolution != ResolutionPreset.high) {
        resolution = ResolutionPreset.high;
        await open();
        return;
      }
      if (mounted && generation == version) {
        setState(() {
          camera = null;
          failure = '相机无法打开。请在系统设置里允许使用相机，或返回后从相册选择素材。';
        });
      }
    }
  }

  /// A small upright grayscale copy of [im], averaged 2×2 to tame aliasing.
  Luma upright(CameraImage im, int turn) {
    final plane = im.planes.first;
    final bytes = plane.bytes;
    final bgra = im.format.group == ImageFormatGroup.bgra8888;
    final stride = plane.bytesPerPixel ?? (bgra ? 4 : 1);
    final quarter = turn % 180 != 0;
    final aspect = quarter ? im.width / im.height : im.height / im.width;
    final out = Luma(96, (96 * aspect).round());
    int sample(double u, double v) {
      final (rx, ry) = switch (turn) {
        90 => (v, 1 - u),
        180 => (1 - u, 1 - v),
        270 => (1 - v, u),
        _ => (u, v),
      };
      final x = (rx * im.width).floor().clamp(0, im.width - 1);
      final y = (ry * im.height).floor().clamp(0, im.height - 1);
      final pos = y * plane.bytesPerRow + x * stride;
      if (!bgra) return bytes[pos];
      return (bytes[pos] * 29 + bytes[pos + 1] * 150 + bytes[pos + 2] * 77) >>
          8;
    }

    final (du, dv) = (.25 / out.width, .25 / out.height);
    for (var y = 0; y < out.height; y++) {
      final v = (y + .5) / out.height;
      for (var x = 0; x < out.width; x++) {
        final u = (x + .5) / out.width;
        out.px[y * out.width + x] =
            (sample(u - du, v - dv) +
                sample(u + du, v - dv) +
                sample(u - du, v + dv) +
                sample(u + du, v + dv)) >>
            2;
      }
    }
    return out;
  }

  /// Re-anchors tracking on [f]: the next keyframe must overlap this one.
  void seed(Luma f) {
    final found = corners(f);
    tracked = found;
    seeded = found.length;
    overlap = found.length >= 12 ? 1 : found.length / 12;
    lost = false;
  }

  /// Reads about nine frames a second: exposure, focus, motion, overlap with
  /// the last keyframe, and whether this angle earns a new one.
  void analyze(CameraImage im) {
    final c = camera;
    final t = now.value;
    if (!mounted || c == null || t - lastAnalysis < .11 || im.planes.isEmpty) {
      return;
    }
    lastAnalysis = t;
    final f = upright(im, c.description.sensorOrientation);
    final k = lastMark < 0 ? 1.0 : .45;
    sharpness += (f.sharpness - sharpness) * k;
    clipped += (f.clipped - clipped) * k;
    if (started && frame != null && seeded > 0) {
      final before = tracked;
      tracked = follow(frame!, tracked, f);
      final moves = [
        for (final (n, p) in tracked.indexed)
          if (p != null)
            (p.$1 - before[n]!.$1).abs() + (p.$2 - before[n]!.$2).abs(),
      ]..sort();
      shift = moves.isEmpty ? shift : moves[moves.length ~/ 2].toDouble();
      overlap = tracked.whereType<(int, int)>().length / seeded;
      if (overlap < .25 && !lost) {
        lost = true;
        breaks++;
        HapticFeedback.heavyImpact();
      }
    } else {
      shift = 0;
      texture = corners(f);
    }
    frame = f;
    quality =
        ((sharpness - 3) / 8).clamp(0.0, 1.0) *
        (1 - ((clipped - .2) / .3).clamp(0.0, 1.0));

    // A lost chain re-anchors once the view holds still on good texture.
    final settled = scan.oriented ? scan.steadyFor > 1 : shift < 3;
    if (lost && steady && quality > .4 && settled) seed(f);
    final fresh = scan.oriented ? !scan.covered : false;
    final due =
        started &&
        !lost &&
        steady &&
        quality >= .35 &&
        t - lastMark > .7 &&
        (fresh || overlap < .6) &&
        (!scan.oriented || scan.band != null);
    if (due && video) {
      marks++;
      keyframe(f);
    } else if (due && auto && !busy) {
      capture(auto: true);
    }
    final done = started && missing == null;
    if (done && readyAt == null) {
      readyAt = t;
      HapticFeedback.heavyImpact();
    } else if (!done) {
      readyAt = null;
    }
    setState(() {});
  }

  /// Counts the current view on the dial and tracks from it onwards.
  void keyframe(Luma f) {
    lastMark = now.value;
    if (scan.mark(quality, now.value)) HapticFeedback.selectionClick();
    seed(f);
  }

  Future<void> capture({bool auto = false}) async {
    final c = camera;
    if (c == null || busy) return;
    setState(() => busy = true);
    try {
      final x = await c.takePicture();
      if (!mounted) return;
      final first = photos.isEmpty;
      if (first) scan.restart();
      photos.add(File(x.path));
      if (!auto) HapticFeedback.mediumImpact();
      if (frame != null) keyframe(frame!);
      if (first) await _setCameraLock(c, true);
    } catch (_) {
      // A missed frame is retried from the next analysis.
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> shoot() async {
    final c = camera;
    if (c == null || busy) return;
    if (!video) return capture();
    setState(() => busy = true);
    try {
      if (c.value.isRecordingVideo) {
        clock?.cancel();
        clock = null;
        final clip = await c.stopVideoRecording();
        recordingSince = null;
        await _setCameraLock(c, false);
        if (mounted) Navigator.pop(context, [File(clip.path)]);
        return;
      }
      if (c.value.isStreamingImages) await c.stopImageStream();
      await c.startVideoRecording(
        onAvailable: c.supportsImageStreaming() ? analyze : null,
      );
      recordingSince = DateTime.now();
      clock?.cancel();
      clock = Timer.periodic(const Duration(seconds: 1), (_) {
        if (!mounted) return;
        final end = limit;
        if (end != null && seconds >= end && !busy && !confirmingLeave) {
          shoot();
        } else {
          setState(() {});
        }
      });
      scan.restart();
      marks = 1;
      if (frame != null) keyframe(frame!);
      await _setCameraLock(c, true);
    } catch (_) {
      // Nothing was recorded. A device that cannot record at 60 fps falls back
      // to 30 fps on Android (or device default elsewhere) for the next try.
      if (!mounted || camera != c) return;
      if (!c.value.isRecordingVideo) {
        clock?.cancel();
        clock = null;
        recordingSince = null;
        if (fastFrames) {
          fastFrames = false;
          unawaited(open());
        } else if (c.supportsImageStreaming() && !c.value.isStreamingImages) {
          unawaited(c.startImageStream(analyze).catchError((_) {}));
        }
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> leave() async {
    final c = camera;
    confirmingLeave = true;
    bool? discard;
    try {
      discard = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text(recording ? '放弃这段录像？' : '放弃 ${photos.length} 张照片？'),
          content: const Text('离开后需要重新拍摄。'),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('继续拍摄'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('放弃'),
            ),
          ],
        ),
      );
    } finally {
      confirmingLeave = false;
    }
    if (!mounted) return;
    if (discard != true) {
      final end = limit;
      if (recording && end != null && seconds >= end && !busy) {
        unawaited(shoot());
      }
      return;
    }
    clock?.cancel();
    clock = null;
    recordingSince = null;
    if (recording) await c!.stopVideoRecording().catchError((_) => XFile(''));
    if (c != null) await _setCameraLock(c, false);
    if (mounted) Navigator.pop(context);
  }

  String elapsed() {
    String clockText(int s) =>
        '${(s ~/ 60).toString().padLeft(2, '0')}:${(s % 60).toString().padLeft(2, '0')}';
    final end = limit;
    return end == null
        ? clockText(seconds)
        : '${clockText(seconds)} / ${clockText(end)}';
  }

  /// The one thing to do next, most urgent first.
  (_Tone, IconData, String) guidance() {
    if (clipped > .42) {
      return (_Tone.poor, Icons.wb_sunny_outlined, '光线不均，避开直射光或补一点光');
    }
    if (!started) {
      return (
        _Tone.fair,
        Icons.center_focus_strong_outlined,
        video ? '对准物体，开始录制后平视慢慢绕它一圈' : '对准物体，拍下第一张',
      );
    }
    if (lost) {
      return (_Tone.poor, Icons.link_off_rounded, '配准中断，退回上一张附近，停稳后接上');
    }
    final end = limit;
    final countdown = recording && end != null
        ? recordingCountdownNotice(seconds, end)
        : null;
    if (countdown != null) {
      return (_Tone.fair, Icons.timer_outlined, countdown);
    }
    if (!steady) return (_Tone.fair, Icons.speed_rounded, '移动太快，放慢一些');
    if (quality < .35) {
      return (_Tone.fair, Icons.blur_on_rounded, '画面模糊或缺少纹理，靠近一点');
    }
    if (scan.oriented && scan.band == null) {
      return (_Tone.fair, Icons.swap_vert_rounded, '仰得太高了，把手机放平一些');
    }
    if (missing == null) {
      if (scan.coverage(ScanTracker.steep) < advisedCoverage) {
        return (_Tone.good, Icons.north_rounded, '已达到重建标准，再举高向下俯拍半圈以上，顶部会更完整');
      }
      if (scan.coverage(ScanTracker.low) < advisedCoverage) {
        return (_Tone.good, Icons.south_rounded, '已达到重建标准，再蹲低向上仰拍半圈以上，底部会更完整');
      }
      return (_Tone.good, Icons.check_circle_rounded, '已达到重建标准');
    }
    if (missing == Shortfall.high &&
        (scan.band == ScanTracker.eyeLevel || scan.band == ScanTracker.low)) {
      return (_Tone.good, Icons.north_rounded, '平视一圈已完成，举高手机向下俯拍，再绕半圈以上');
    }
    final gap = scan.nearestGap();
    if (gap != null && gap != 0) {
      return gap > 0
          ? (_Tone.good, Icons.east_rounded, '向右继续绕行')
          : (_Tone.good, Icons.west_rounded, '向左补上空缺');
    }
    return (
      _Tone.good,
      Icons.motion_photos_on_outlined,
      video ? '慢慢绕行，新的角度会自动记下' : (auto ? '保持速度绕行，新的角度会自动记下' : '保持速度绕行，每走几步拍一张'),
    );
  }

  @override
  Widget build(BuildContext context) {
    final c = camera;
    final dark = studioTheme(Brightness.dark);
    final scheme = dark.colorScheme;
    final text = dark.textTheme;
    final canShoot = c != null && !busy;
    final (tone, icon, hint) = guidance();
    Color shade(_Tone t) => switch (t) {
      _Tone.good => scheme.primary,
      _Tone.fair => scheme.tertiary,
      _Tone.poor => scheme.error,
    };
    // Readouts stay neutral until there is a capture to judge.
    Color judge(_Tone t) => started ? shade(t) : scheme.onSurface;
    _Tone grade(double v, double fair, double good) =>
        v >= good ? _Tone.good : (v >= fair ? _Tone.fair : _Tone.poor);
    final orbit = scan.coverage(ScanTracker.eyeLevel);
    final precision = quality * (steady ? 1 : .7);
    final ready = started && missing == null;
    final points = started ? [for (final p in tracked) ?p] : texture;
    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: barStyle(Brightness.dark),
      child: Theme(
        data: dark,
        child: PopScope(
          canPop: photos.isEmpty && !recording,
          onPopInvokedWithResult: (didPop, _) {
            if (!didPop) leave();
          },
          child: Scaffold(
            backgroundColor: Colors.black,
            body: Stack(
              fit: StackFit.expand,
              children: [
                Center(
                  child: failure != null
                      ? Padding(
                          padding: const EdgeInsets.all(32),
                          child: Text(
                            failure!,
                            textAlign: TextAlign.center,
                            style: text.bodyLarge,
                          ),
                        )
                      : c == null
                      ? const ShapeLoader()
                      : CameraPreview(
                          c,
                          child: IgnorePointer(
                            child: CustomPaint(
                              painter: _TexturePainter(
                                points: points,
                                frame: frame,
                                color: started
                                    ? shade(
                                        lost
                                            ? _Tone.poor
                                            : grade(overlap, .25, .45),
                                      )
                                    : scheme.onSurface,
                              ),
                            ),
                          ),
                        ),
                ),
                const Align(
                  alignment: Alignment.bottomCenter,
                  child: SizedBox(
                    height: 320,
                    width: double.infinity,
                    child: DecoratedBox(
                      decoration: BoxDecoration(
                        gradient: LinearGradient(
                          begin: Alignment.topCenter,
                          end: Alignment.bottomCenter,
                          colors: [Color(0x00000000), Color(0xaa000000)],
                        ),
                      ),
                    ),
                  ),
                ),
                SafeArea(
                  child: Column(
                    children: [
                      Padding(
                        padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
                        child: Row(
                          children: [
                            GlassButton(
                              icon: Icons.arrow_back_rounded,
                              tooltip: '返回',
                              onPressed: () => Navigator.maybePop(context),
                            ),
                            const Spacer(),
                            if (started && c != null) ...[
                              GlassButton(
                                icon: aeAfLocked
                                    ? Icons.lock_rounded
                                    : Icons.lock_open_rounded,
                                tooltip: aeAfLocked
                                    ? '已锁定曝光和对焦（点击解锁）'
                                    : '点击锁定曝光和对焦',
                                onPressed: () => _setCameraLock(c, !aeAfLocked),
                              ),
                              const SizedBox(width: 8),
                            ],
                            if (!video) ...[
                              GlassButton(
                                icon: auto
                                    ? Icons.motion_photos_auto_outlined
                                    : Icons.motion_photos_paused_outlined,
                                tooltip: auto ? '暂停自动拍摄' : '开启自动拍摄',
                                onPressed: () => setState(() => auto = !auto),
                              ),
                              const SizedBox(width: 8),
                            ],
                            Glass(
                              radius: 24,
                              opaque: true,
                              child: TextButton.icon(
                                onPressed: recording || busy || started
                                    ? null
                                    : () {
                                        resolution = nextCaptureResolution(
                                          resolution,
                                        );
                                        fastFrames = true;
                                        open();
                                      },
                                icon: const Icon(Icons.hd_outlined),
                                label: Text(captureResolutionLabel(resolution)),
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 8),
                      if (failure == null)
                        Semantics(
                          liveRegion: true,
                          child: Glass(
                            radius: 20,
                            opaque: true,
                            padding: const EdgeInsets.symmetric(
                              horizontal: 14,
                              vertical: 10,
                            ),
                            child: AnimatedSize(
                              duration: Durations.short4,
                              curve: Easing.emphasizedDecelerate,
                              child: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Icon(icon, size: 18, color: shade(tone)),
                                  const SizedBox(width: 8),
                                  Flexible(
                                    child: Text(hint, style: text.labelLarge),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      Expanded(
                        child: failure != null || c == null
                            ? const SizedBox()
                            : Padding(
                                padding: const EdgeInsets.all(28),
                                child: Center(
                                  child: AspectRatio(
                                    aspectRatio: 1,
                                    child: Semantics(
                                      label: scan.oriented
                                          ? '环绕覆盖 ${(orbit * 100).round()}%，已记下 $views 个视角'
                                          : '已记下 $views 个视角',
                                      child: CustomPaint(
                                        painter: CoverageDial(
                                          scan: scan,
                                          views: views,
                                          started: started,
                                          steady: steady,
                                          readyAt: readyAt,
                                          now: now,
                                          scheme: scheme,
                                          still: MediaQuery.disableAnimationsOf(
                                            context,
                                          ),
                                        ),
                                        child: Center(
                                          child: AnimatedScale(
                                            scale: ready ? 1 : .25,
                                            duration: Durations.medium4,
                                            curve: Easing.emphasizedDecelerate,
                                            child: AnimatedOpacity(
                                              opacity: ready ? 1 : 0,
                                              duration: Durations.medium2,
                                              child: Icon(
                                                Icons.check_rounded,
                                                size: 64,
                                                color: scheme.primary,
                                              ),
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                      ),
                      if (failure == null && c != null)
                        Padding(
                          padding: const EdgeInsets.only(bottom: 12),
                          child: Glass(
                            radius: 24,
                            opaque: true,
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 10,
                            ),
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                _Stat(
                                  label: '视角',
                                  value: '$views',
                                  color: judge(
                                    grade(views.toDouble(), 8, minViews * 1.0),
                                  ),
                                ),
                                _Stat(
                                  label: '环绕',
                                  value: scan.oriented
                                      ? '${(orbit * 100).round()}%'
                                      : '—',
                                  color: judge(
                                    grade(orbit, .4, eyeLevelCoverage),
                                  ),
                                ),
                                _Stat(
                                  label: '精度',
                                  value: '${(precision * 100).round()}',
                                  color: judge(grade(precision, .35, .6)),
                                ),
                                _Stat(
                                  label: '配准',
                                  value: started
                                      ? '${(overlap * 100).round()}%'
                                      : '—',
                                  color: judge(
                                    lost
                                        ? _Tone.poor
                                        : grade(overlap, .25, .45),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      if (recording)
                        Padding(
                          padding: const EdgeInsets.only(bottom: 16),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Icon(
                                Icons.fiber_manual_record,
                                size: 12,
                                color: scheme.error,
                              ),
                              const SizedBox(width: 6),
                              Text(
                                elapsed(),
                                style: text.titleMedium?.copyWith(
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        )
                      else
                        Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: PillSelector<bool>(
                            values: const [false, true],
                            selected: video,
                            itemWidth: 72,
                            height: 40,
                            label: (v) => v ? '视频' : '照片',
                            onChanged: photos.isNotEmpty || busy
                                ? null
                                : (v) => setState(() => video = v),
                          ),
                        ),
                      Padding(
                        padding: const EdgeInsets.fromLTRB(24, 8, 24, 24),
                        child: Row(
                          children: [
                            Expanded(
                              child: Align(
                                alignment: AlignmentDirectional.centerStart,
                                child: photos.isEmpty
                                    ? null
                                    : Badge.count(
                                        count: photos.length,
                                        child: AnimatedSwitcher(
                                          duration: Durations.short4,
                                          switchInCurve:
                                              Easing.emphasizedDecelerate,
                                          transitionBuilder: (child, a) =>
                                              ScaleTransition(
                                                scale: Tween(
                                                  begin: .6,
                                                  end: 1.0,
                                                ).animate(a),
                                                child: FadeTransition(
                                                  opacity: a,
                                                  child: child,
                                                ),
                                              ),
                                          child: ClipRSuperellipse(
                                            key: ValueKey(photos.length),
                                            borderRadius: BorderRadius.circular(
                                              16,
                                            ),
                                            child: Image.file(
                                              photos.last,
                                              width: 52,
                                              height: 52,
                                              fit: BoxFit.cover,
                                              cacheWidth: 156,
                                            ),
                                          ),
                                        ),
                                      ),
                              ),
                            ),
                            Shutter(
                              video: video,
                              recording: recording,
                              enabled: canShoot,
                              onPressed: shoot,
                            ),
                            Expanded(
                              child: Align(
                                alignment: AlignmentDirectional.centerEnd,
                                child: video
                                    ? null
                                    : _Finish(
                                        count: photos.length,
                                        ready: ready,
                                        onPressed: busy
                                            ? null
                                            : () => Navigator.pop(
                                                context,
                                                List<File>.of(photos),
                                              ),
                                      ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat({required this.label, required this.value, required this.color});
  final String label, value;
  final Color color;
  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return SizedBox(
      width: 72,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            value,
            style: text.titleMedium?.copyWith(
              color: color,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
          Text(
            label,
            style: text.labelSmall?.copyWith(
              color: Theme.of(context).colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }
}

/// Finishes a photo capture; the label counts down to the bare minimum, and
/// the button fills once the capture meets the reconstruction bar.
class _Finish extends StatelessWidget {
  const _Finish({
    required this.count,
    required this.ready,
    required this.onPressed,
  });
  final int count;
  final bool ready;
  final VoidCallback? onPressed;
  @override
  Widget build(BuildContext context) {
    final label = Text(count < 3 ? '还差 ${3 - count} 张' : '完成');
    final action = count < 3 ? null : onPressed;
    return ready
        ? FilledButton(onPressed: action, child: label)
        : FilledButton.tonal(onPressed: action, child: label);
  }
}

/// Texture the tracker holds on to, drawn over the preview: before the first
/// view it shows what SfM could match; afterwards, what still overlaps.
class _TexturePainter extends CustomPainter {
  _TexturePainter({
    required this.points,
    required this.frame,
    required this.color,
  });
  final List<(int, int)> points;
  final Luma? frame;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final f = frame;
    if (f == null || points.isEmpty) return;
    final sx = size.width / f.width, sy = size.height / f.height;
    final dot = Paint()..color = color.withValues(alpha: .85);
    final halo = Paint()..color = color.withValues(alpha: .18);
    for (final (x, y) in points) {
      final o = Offset((x + .5) * sx, (y + .5) * sy);
      canvas.drawCircle(o, 6, halo);
      canvas.drawCircle(o, 2.2, dot);
    }
  }

  @override
  bool shouldRepaint(_TexturePainter old) =>
      old.points != points || old.color != color || old.frame != frame;
}

/// The capture dial, a top-down map of the four orbits: low on the outside,
/// then eye level, high, and steep on the inside. Each tick lights up and
/// grows once that angle has a usable view; the dot is where the phone is now.
class CoverageDial extends CustomPainter {
  CoverageDial({
    required this.scan,
    required this.views,
    required this.started,
    required this.steady,
    required this.readyAt,
    required this.now,
    required this.scheme,
    required this.still,
  }) : super(repaint: now);
  final ScanTracker scan;
  final int views;
  final bool started, steady, still;
  final double? readyAt;
  final ValueNotifier<double> now;
  final ColorScheme scheme;

  static const ticks = 72;

  double _ease(double t) => 1 - math.pow(1 - t.clamp(0.0, 1.0), 3).toDouble();

  /// Screen angle of an orbit position: the start sits at the bottom, nearest
  /// the user, and walking right sweeps the marker to the right.
  double _angle(double heading) => math.pi / 2 - heading;

  @override
  void paint(Canvas canvas, Size size) {
    final t = now.value;
    final center = size.center(Offset.zero);
    final r = size.shortestSide / 2;
    // The orbits seen from above, lowest outside. The required eye-level and
    // high orbits use the primary colour, the advised low and steep ones the tertiary.
    final rings = [
      (r * .9, 1.0, scheme.tertiary),
      (r * .74, 1.0, scheme.primary),
      (r * .58, .8, scheme.primary),
      (r * .42, .64, scheme.tertiary),
    ];
    final idle = Paint()
      ..color = scheme.onSurface.withValues(alpha: .3)
      ..strokeCap = StrokeCap.round;
    final done = readyAt == null
        ? 0.0
        : (still ? 1.0 : _ease((t - readyAt!) / .9));

    // A dark underlay keeps every tick legible on bright scenes.
    final shadow = Paint()
      ..strokeCap = StrokeCap.round
      ..color = Colors.black.withValues(alpha: .22);
    for (final (band, (radius, weight, color)) in rings.indexed) {
      final row = scan.cells[band];
      final count =
          ticks * row.length ~/ ScanTracker.bands[ScanTracker.eyeLevel].$3;
      for (var i = 0; i < count; i++) {
        final heading = (i + .5) / count * 2 * math.pi;
        final sector = (i * row.length) ~/ count;
        double q;
        double grow;
        if (scan.oriented) {
          q = row[sector].toDouble();
          grow = q > 0
              ? (still ? 1.0 : _ease((t - scan.lit[band][sector]) / .45))
              : 0;
        } else {
          // Without attitude sensors the dial just counts views.
          final lit =
              band == ScanTracker.eyeLevel && i < views * count / minViews;
          q = lit ? 1 : 0;
          grow = q;
        }
        final a = _angle(heading);
        final dir = Offset(math.cos(a), math.sin(a));
        final length = (5 + 9 * grow) * weight;
        final inner = center + dir * (radius - 2 * weight);
        final outer = inner + dir * length;
        canvas.drawLine(
          inner,
          outer,
          shadow..strokeWidth = (q > 0 ? 2.6 : 2) * weight + 2,
        );
        if (q <= 0) {
          canvas.drawLine(inner, outer, idle..strokeWidth = 2 * weight);
          continue;
        }
        final glow = still ? 0.0 : (1 - grow) * .5;
        final lit = Color.lerp(color, Colors.white, glow + done * .15)!;
        canvas.drawLine(
          inner,
          outer,
          Paint()
            ..strokeCap = StrokeCap.round
            ..strokeWidth = 2.6 * weight
            ..color = lit.withValues(alpha: .55 + .45 * q),
        );
      }
    }

    if (done > 0) {
      final radius = r * .9 + 18;
      canvas.drawArc(
        Rect.fromCircle(center: center, radius: radius),
        math.pi / 2,
        -2 * math.pi * done,
        false,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 3
          ..strokeCap = StrokeCap.round
          ..color = scheme.primary.withValues(alpha: .9 - .4 * done),
      );
    }

    if (!scan.oriented || !started) return;
    final band = scan.band;
    // The marker slides inward as the phone rises, from the low ring to the steep one.
    const stops = [
      (-30.0, .9),
      (2.5, .74),
      (35.0, .58),
      (70.0, .42),
      (90.0, .3),
    ];
    var reach = .9 + 7 / r;
    for (var i = 1; i < stops.length; i++) {
      final (e0, r0) = stops[i - 1];
      final (e1, r1) = stops[i];
      if (scan.elevation <= e1) {
        reach =
            r0 +
            (r1 - r0) * ((scan.elevation - e0) / (e1 - e0)).clamp(0.0, 1.0);
        break;
      }
      reach = r1;
    }
    final radius = r * reach + (reach > .85 ? 7 : 0);
    final a = _angle(scan.heading);
    final at = center + Offset(math.cos(a), math.sin(a)) * radius;
    final tone = band == null || !steady ? scheme.tertiary : scheme.primary;
    final pulse = still ? 0.0 : (math.sin(t * 5) + 1) / 2;
    canvas.drawCircle(
      at,
      11 + 3 * pulse,
      Paint()..color = tone.withValues(alpha: .22),
    );
    canvas.drawCircle(at, 6, Paint()..color = scheme.onSurface);
    canvas.drawCircle(
      at,
      6,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2.5
        ..color = tone,
    );
  }

  @override
  bool shouldRepaint(CoverageDial old) => true;
}

/// The capture button; a recording dot morphs into a stop square.
class Shutter extends StatelessWidget {
  const Shutter({
    super.key,
    required this.video,
    required this.recording,
    required this.enabled,
    required this.onPressed,
  });
  final bool video, recording, enabled;
  final VoidCallback onPressed;
  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final fill = video ? const Color(0xffe5484d) : Colors.white;
    final size = recording ? 32.0 : 64.0;
    return Semantics(
      button: true,
      enabled: enabled,
      label: recording ? '结束录像' : (video ? '开始录像' : '拍照'),
      child: GestureDetector(
        onTap: enabled
            ? () {
                HapticFeedback.mediumImpact();
                onPressed();
              }
            : null,
        child: Opacity(
          opacity: enabled ? 1 : .38,
          child: Container(
            width: 80,
            height: 80,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              border: Border.all(color: scheme.onSurface, width: 4),
            ),
            alignment: Alignment.center,
            child: AnimatedContainer(
              duration: Durations.medium2,
              curve: Easing.emphasizedDecelerate,
              width: size,
              height: size,
              decoration: BoxDecoration(
                color: fill,
                borderRadius: BorderRadius.circular(recording ? 8 : 32),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
