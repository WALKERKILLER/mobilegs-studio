import 'dart:math' as math;

import 'package:camera/camera.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mobilegs/capture.dart';
import 'package:mobilegs/scan.dart';

Luma texture(int shiftX, int shiftY) {
  final f = Luma(96, 128);
  final random = math.Random(7);
  final noise = List.generate(160 * 160, (_) => random.nextInt(256));
  for (var y = 0; y < f.height; y++) {
    for (var x = 0; x < f.width; x++) {
      // Blocky noise: corners with texture, like a real surface.
      final u = (x - shiftX + 40) ~/ 3, v = (y - shiftY + 20) ~/ 3;
      f.px[y * f.width + x] = noise[v * 160 + u];
    }
  }
  return f;
}

/// A smooth random surface rolled by [angle] radians and zoomed by [scale]
/// about the frame centre, as when the phone orbits over the top of the subject.
Luma rolled(double angle, double scale) {
  final f = Luma(96, 128);
  final random = math.Random(11);
  const cell = 5.0, n = 64;
  final noise = List.generate(n * n, (_) => random.nextInt(256).toDouble());
  double at(double x, double y) {
    final (gx, gy) = (x / cell + 20, y / cell + 20);
    final (i, j) = (gx.floor(), gy.floor());
    final (u, v) = (gx - i, gy - j);
    double g(int a, int b) => noise[(b % n) * n + a % n];
    return (g(i, j) * (1 - u) + g(i + 1, j) * u) * (1 - v) +
        (g(i, j + 1) * (1 - u) + g(i + 1, j + 1) * u) * v;
  }

  final (c, s) = (math.cos(angle) / scale, math.sin(angle) / scale);
  for (var y = 0; y < f.height; y++) {
    for (var x = 0; x < f.width; x++) {
      final (dx, dy) = (x - 48.0, y - 64.0);
      f.px[y * f.width + x] = at(c * dx + s * dy, -s * dx + c * dy).round();
    }
  }
  return f;
}

/// Attitude of a portrait phone whose rear camera looks [heading] radians
/// around the vertical and [pitch] radians down.
(double, double, double, double) attitude(double heading, double pitch) {
  // Upright portrait looking along world +Y is a quarter turn about X.
  final tilt = (math.pi / 2 - pitch) / 2;
  final (x0, w0) = (math.sin(tilt), math.cos(tilt));
  final (z1, w1) = (math.sin(heading / 2), math.cos(heading / 2));
  // q_yaw · q_tilt
  return (w1 * x0, z1 * x0, z1 * w0, w1 * w0);
}

void main() {
  test('follows texture as the camera pans', () {
    final a = texture(0, 0), b = texture(5, -3);
    final points = corners(a);
    expect(points.length, greaterThan(20));
    final moved = follow(a, points, b);
    final alive = moved.whereType<(int, int)>().length;
    expect(alive / points.length, greaterThan(.8));
    for (final (n, p) in moved.indexed) {
      if (p != null) {
        expect((p.$1 - points[n].$1, p.$2 - points[n].$2), (5, -3));
      }
    }
    expect(a.sharpness, greaterThan(10));
  });

  test('keeps the chain while the view rolls and zooms', () {
    // 8° of roll between analysed frames (about 70°/s at nine frames a
    // second), 120° in total: a pure-shift outlier test loses the chain here.
    var previous = rolled(0, 1);
    final seeded = corners(previous);
    var points = <(int, int)?>[...seeded];
    for (var step = 1; step <= 15; step++) {
      final next = rolled(step * 8 * math.pi / 180, 1);
      points = follow(previous, points, next);
      previous = next;
    }
    final overlap = points.whereType<(int, int)>().length / seeded.length;
    expect(overlap, greaterThan(.5));
  });

  test('loses a view that shares nothing', () {
    final a = texture(0, 0);
    final blank = Luma(96, 128)..px.fillRange(0, 96 * 128, 128);
    final moved = follow(a, corners(a), blank);
    expect(moved.whereType<(int, int)>(), isEmpty);
  });

  test('coverage fills as the phone circles the subject', () {
    final scan = ScanTracker();
    var (x, y, z, w) = attitude(0, 0);
    scan.orient(x, y, z, w, 0, 0, .1);
    expect(scan.heading, closeTo(0, 1e-6));
    expect(scan.elevation, closeTo(0, 1e-6));
    expect(scan.band, ScanTracker.eyeLevel);
    expect(shortfall(scan, 30), Shortfall.orbit);
    void circle(double pitch, int cells, {int? until}) {
      for (var step = 0; step < (until ?? cells); step++) {
        (x, y, z, w) = attitude((step + .5) * 2 * math.pi / cells, pitch);
        scan.orient(x, y, z, w, .2, .1, .5);
        expect(scan.steady, isTrue);
        scan.mark(1, step.toDouble());
      }
    }

    circle(0, ScanTracker.bands[ScanTracker.eyeLevel].$3);
    expect(scan.coverage(ScanTracker.eyeLevel), 1);
    expect(scan.gap(ScanTracker.eyeLevel), 0);
    // A full eye-level orbit is not enough: the subject is unseen from above.
    expect(shortfall(scan, 30), Shortfall.high);
    expect(shortfall(scan, 12), Shortfall.views);

    circle(math.pi / 4, ScanTracker.bands[ScanTracker.high].$3, until: 9);
    expect(scan.elevation, closeTo(45, 1e-6));
    expect(scan.band, ScanTracker.high);
    // The steep and low orbits are advised, so the capture is ready without them.
    expect(shortfall(scan, 30), isNull);
    expect(scan.coverage(ScanTracker.steep), 0);
    expect(scan.coverage(ScanTracker.low), 0);
    expect(scan.total, lessThan(1));
  });

  test('counts views from below, steeply above and straight down', () {
    final scan = ScanTracker();
    var (x, y, z, w) = attitude(0, 0);
    scan.orient(x, y, z, w, 0, 0, .1);
    // Looking up at the subject from a crouch.
    (x, y, z, w) = attitude(1, -30 * math.pi / 180);
    scan.orient(x, y, z, w, 0, 0, .1);
    expect(scan.elevation, closeTo(-30, 1e-6));
    expect(scan.band, ScanTracker.low);
    expect(scan.mark(1, 0), isTrue);
    (x, y, z, w) = attitude(2, 70 * math.pi / 180);
    scan.orient(x, y, z, w, 0, 0, .1);
    expect(scan.band, ScanTracker.steep);
    expect(scan.mark(1, 1), isTrue);
    // Straight down onto the top still counts on the steep orbit.
    (x, y, z, w) = attitude(3, 88 * math.pi / 180);
    scan.orient(x, y, z, w, 0, 0, .1);
    expect(scan.band, ScanTracker.steep);
    expect(scan.nearestGap(), isNotNull);
    // Looking up more steeply than the low orbit is off the guide.
    (x, y, z, w) = attitude(4, -60 * math.pi / 180);
    scan.orient(x, y, z, w, 0, 0, .1);
    expect(scan.band, isNull);
    expect(scan.mark(1, 2), isFalse);
  });

  test('a video asks for a slower turn than photos', () {
    final scan = ScanTracker();
    final (x, y, z, w) = attitude(0, 0);
    // About 26 degrees per second: steady for photos, too fast for a video.
    for (var i = 0; i < 10; i++) {
      scan.orient(x, y, z, w, .45, .1, .1);
    }
    expect(scan.steady, isTrue);
    scan.turnLimit = videoTurnLimit;
    scan.orient(x, y, z, w, .45, .1, .1);
    expect(scan.steady, isFalse);
  });

  test('points to the nearest hole', () {
    final scan = ScanTracker();
    final (x0, y0, z0, w0) = attitude(0, 0);
    scan.orient(x0, y0, z0, w0, 0, 0, 1);
    for (var step = 0; step < 10; step++) {
      final (x, y, z, w) = attitude(
        (step + .5) * 2 * math.pi / ScanTracker.bands[ScanTracker.eyeLevel].$3,
        0,
      );
      scan.orient(x, y, z, w, 0, 0, 1);
      scan.mark(.8, 0);
    }
    expect(
      scan.gap(ScanTracker.eyeLevel),
      ScanTracker.bands[ScanTracker.eyeLevel].$3 - 10,
    );
    expect(scan.nearestGap(), 1);
  });

  test('capture resolution presets cycle 1080p -> 4K -> 720p', () {
    expect(captureResolutions, [
      ResolutionPreset.veryHigh,
      ResolutionPreset.ultraHigh,
      ResolutionPreset.high,
    ]);
    expect(
      nextCaptureResolution(ResolutionPreset.veryHigh),
      ResolutionPreset.ultraHigh,
    );
    expect(
      nextCaptureResolution(ResolutionPreset.ultraHigh),
      ResolutionPreset.high,
    );
    expect(
      nextCaptureResolution(ResolutionPreset.high),
      ResolutionPreset.veryHigh,
    );
    expect(captureResolutionLabel(ResolutionPreset.veryHigh), '1080p');
    expect(captureResolutionLabel(ResolutionPreset.ultraHigh), '4K');
    expect(captureResolutionLabel(ResolutionPreset.high), '720p');
    expect(captureResolutionLabel(ResolutionPreset.medium), '标清');
  });

  test(
    'a recording at the default preset fits the upload limit for minutes',
    () {
      const maxBytes = 512 * 1024 * 1024;
      final seconds = recordingLimit(maxBytes, ResolutionPreset.veryHigh);
      expect(seconds, greaterThanOrEqualTo(180));
      expect(
        seconds * captureBitrate(ResolutionPreset.veryHigh) / 8,
        lessThan(maxBytes),
      );
      expect(
        recordingLimit(maxBytes, ResolutionPreset.ultraHigh),
        lessThan(seconds),
      );
    },
  );

  test('a large upload limit still stops at the longest video accepted', () {
    expect(
      recordingLimit(defaultMaxUploadBytes, ResolutionPreset.veryHigh),
      defaultMaxVideoSeconds,
    );
    expect(
      recordingLimit(
        defaultMaxUploadBytes,
        ResolutionPreset.ultraHigh,
        maxSeconds: 300,
      ),
      300,
    );
  });

  test(
    'Android FPS fallback passes an explicit 30 fps to override CameraX state',
    () {
      expect(
        requestedCaptureFps(fastFrames: true, android: true),
        captureFps,
      );
      expect(
        requestedCaptureFps(fastFrames: false, android: true),
        fallbackCaptureFps,
      );
      expect(requestedCaptureFps(fastFrames: false, android: false), isNull);
    },
  );

  test('recording countdown never shows zero or negative seconds', () {
    expect(recordingCountdownNotice(10, 30), isNull);
    expect(recordingCountdownNotice(15, 30), '还剩 15 秒，到时自动结束录像');
    expect(recordingCountdownNotice(29, 30), '还剩 1 秒，到时自动结束录像');
    expect(recordingCountdownNotice(30, 30), '正在结束录像');
    expect(recordingCountdownNotice(32, 30), '正在结束录像');
  });
}
