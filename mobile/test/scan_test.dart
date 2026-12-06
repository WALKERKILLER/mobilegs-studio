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
    expect(scan.band, 0);
    expect(shortfall(scan, 30), Shortfall.orbit);
    for (var step = 0; step < ScanTracker.sectors; step++) {
      (x, y, z, w) = attitude(
        (step + .5) * 2 * math.pi / ScanTracker.sectors,
        0,
      );
      scan.orient(x, y, z, w, .2, .1, .5);
      expect(scan.steady, isTrue);
      scan.mark(1, step.toDouble());
    }
    expect(scan.coverage(0), 1);
    expect(scan.gap(0), 0);
    expect(shortfall(scan, 30), isNull);
    expect(shortfall(scan, 12), Shortfall.views);

    (x, y, z, w) = attitude(1, math.pi / 4);
    scan.orient(x, y, z, w, 0, 0, .1);
    expect(scan.elevation, closeTo(45, 1e-6));
    expect(scan.band, 1);
    expect(scan.total, lessThan(1));
  });

  test('points to the nearest hole', () {
    final scan = ScanTracker();
    final (x0, y0, z0, w0) = attitude(0, 0);
    scan.orient(x0, y0, z0, w0, 0, 0, 1);
    for (var step = 0; step < 10; step++) {
      final (x, y, z, w) = attitude(
        (step + .5) * 2 * math.pi / ScanTracker.sectors,
        0,
      );
      scan.orient(x, y, z, w, 0, 0, 1);
      scan.mark(.8, 0);
    }
    expect(scan.gap(0), ScanTracker.sectors - 10);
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
}
