import 'dart:math' as math;
import 'dart:typed_data';

/// A small grayscale copy of a camera frame, enough to coach a capture.
class Luma {
  Luma(this.width, this.height) : px = Uint8List(width * height);
  final int width, height;
  final Uint8List px;
  int at(int x, int y) => px[y * width + x];

  /// Share of near-black or blown-out pixels.
  double get clipped {
    var n = 0;
    for (final v in px) {
      if (v < 15 || v > 240) n++;
    }
    return n / px.length;
  }

  /// Mean absolute Laplacian: low on blur and on featureless walls.
  double get sharpness {
    var sum = 0;
    for (var y = 1; y < height - 1; y++) {
      for (var x = 1; x < width - 1; x++) {
        final i = y * width + x;
        sum +=
            (4 * px[i] - px[i - 1] - px[i + 1] - px[i - width] - px[i + width])
                .abs();
      }
    }
    return sum / ((width - 2) * (height - 2));
  }
}

const _patch = 3;

/// Strongest Shi–Tomasi corners, kept [spacing] pixels apart: the texture SfM will match.
List<(int, int)> corners(Luma f, {int max = 48, int spacing = 9}) {
  final found = <(double, int, int)>[];
  for (var y = _patch + 1; y < f.height - _patch - 1; y += 2) {
    for (var x = _patch + 1; x < f.width - _patch - 1; x += 2) {
      var xx = 0.0, yy = 0.0, xy = 0.0;
      for (var j = -1; j <= 1; j++) {
        for (var i = -1; i <= 1; i++) {
          final gx = f.at(x + i + 1, y + j) - f.at(x + i - 1, y + j);
          final gy = f.at(x + i, y + j + 1) - f.at(x + i, y + j - 1);
          xx += gx * gx;
          yy += gy * gy;
          xy += gx * gy;
        }
      }
      final half = (xx - yy) / 2;
      final score = (xx + yy) / 2 - math.sqrt(half * half + xy * xy);
      if (score > 600) found.add((score, x, y));
    }
  }
  found.sort((a, b) => b.$1.compareTo(a.$1));
  final kept = <(int, int)>[];
  for (final (_, x, y) in found) {
    if (kept.every((k) => (k.$1 - x).abs() + (k.$2 - y).abs() >= spacing)) {
      kept.add((x, y));
      if (kept.length == max) break;
    }
  }
  return kept;
}

int _sad(Luma a, int ax, int ay, Luma b, int bx, int by, int limit) {
  var sum = 0;
  for (var j = -_patch; j <= _patch; j++) {
    final ra = (ay + j) * a.width, rb = (by + j) * b.width;
    for (var i = -_patch; i <= _patch; i++) {
      sum += (a.px[ra + ax + i] - b.px[rb + bx + i]).abs();
    }
    if (sum >= limit) return sum;
  }
  return sum;
}

/// Follows [points] from [previous] into [next] by patch matching, frame to
/// frame. Lost points and points moving against the crowd become null.
///
/// The share still alive since a keyframe says how much of its texture the
/// current view shares with it: COLMAP chains poses only through that overlap.
List<(int, int)?> follow(
  Luma previous,
  List<(int, int)?> points,
  Luma next, {
  int reach = 10,
}) {
  const accept = 49 * 18;
  final moved = List<(int, int)?>.filled(points.length, null);
  for (final (n, p) in points.indexed) {
    if (p == null) continue;
    final (x, y) = p;
    var best = accept, bx = 0, by = 0;
    void probe(int dx, int dy) {
      final tx = x + dx, ty = y + dy;
      if (tx < _patch ||
          ty < _patch ||
          tx >= next.width - _patch ||
          ty >= next.height - _patch) {
        return;
      }
      final s = _sad(previous, x, y, next, tx, ty, best);
      if (s < best) (best, bx, by) = (s, dx, dy);
    }

    for (var dy = -reach; dy <= reach; dy++) {
      for (var dx = -reach; dx <= reach; dx++) {
        probe(dx, dy);
      }
    }
    if (best >= accept) continue;
    moved[n] = (x + bx, y + by);
  }
  final shifts = [
    for (final (n, p) in moved.indexed)
      if (p != null) (p.$1 - points[n]!.$1, p.$2 - points[n]!.$2),
  ];
  if (shifts.isEmpty) return moved;
  int median(Iterable<int> v) => (v.toList()..sort())[shifts.length ~/ 2];
  final mx = median(shifts.map((s) => s.$1));
  final my = median(shifts.map((s) => s.$2));
  // Parallax spreads motion while orbiting; drop only clear outliers.
  for (final (n, p) in moved.indexed) {
    if (p == null) continue;
    final (dx, dy) = (p.$1 - points[n]!.$1, p.$2 - points[n]!.$2);
    if ((dx - mx).abs() + (dy - my).abs() > 6) moved[n] = null;
  }
  return moved;
}

/// Where the camera has looked from, on an eye-level and a high orbit around
/// the subject, from the phone's gravity-aligned attitude.
class ScanTracker {
  static const sectors = 24;

  /// Height of the viewpoint above the subject, in degrees, for each orbit.
  static const bands = [(-15.0, 25.0), (25.0, 65.0)];

  final cells = [Float32List(sectors), Float32List(sectors)];

  /// Orbit time at which each cell was first covered, for the dial's entrance.
  final lit = [Float64List(sectors), Float64List(sectors)];
  double? _origin;
  double _azimuth = 0;
  bool oriented = false;

  /// Radians walked around the subject since the first reading, in [0, 2π).
  double heading = 0;

  /// Degrees the viewpoint sits above the subject.
  double elevation = 0;
  double spin = 0, shake = 0, steadyFor = 0;

  /// Updates from an attitude quaternion (device to world, +Z up), rotation
  /// rate in rad/s and linear acceleration in m/s², [dt] seconds apart.
  void orient(
    double x,
    double y,
    double z,
    double w,
    double rate,
    double accel,
    double dt,
  ) {
    // The rear camera looks along the device's −Z axis.
    final vx = -2 * (x * z + w * y);
    final vy = -2 * (y * z - w * x);
    final vz = -(1 - 2 * (x * x + y * y));
    _azimuth = math.atan2(vy, vx);
    _origin ??= _azimuth;
    heading = (_azimuth - _origin!) % (2 * math.pi);
    elevation = -math.asin(vz.clamp(-1.0, 1.0)) * 180 / math.pi;
    final k = (dt * 8).clamp(0.0, 1.0);
    spin += (rate - spin) * k;
    shake += (accel - shake) * k;
    steadyFor = spin < .6 && shake < 1.2 ? steadyFor + dt : 0;
    oriented = true;
  }

  /// Forgets coverage and counts heading from where the phone points now.
  void restart() {
    for (final row in [...cells, ...lit]) {
      row.fillRange(0, sectors, 0);
    }
    if (oriented) _origin = _azimuth;
    heading = 0;
  }

  bool get steady => !oriented || steadyFor >= .25;

  int get sector => (heading / (2 * math.pi) * sectors).floor() % sectors;

  /// The orbit the phone is on now, or null above or below both.
  int? get band {
    for (final (i, (low, high)) in bands.indexed) {
      if (elevation >= low && elevation < high) return i;
    }
    return null;
  }

  /// Records a usable view from here with [quality] in 0–1; true when it filled a new cell.
  bool mark(double quality, double now) {
    final b = band;
    if (!oriented || b == null) return false;
    final fresh = cells[b][sector] == 0;
    if (fresh) lit[b][sector] = now;
    cells[b][sector] = math.max(cells[b][sector], quality);
    return fresh;
  }

  bool get covered => band != null && cells[band!][sector] > 0;

  double coverage(int b) => cells[b].where((q) => q > 0).length / sectors;

  /// Covered share of the viewing sphere both orbits span, weighted by area.
  double get total {
    double weight((double, double) b) =>
        math.sin(b.$2 * math.pi / 180) - math.sin(b.$1 * math.pi / 180);
    final all = bands.map(weight).reduce((a, b) => a + b);
    return [
          for (var i = 0; i < bands.length; i++) coverage(i) * weight(bands[i]),
        ].reduce((a, b) => a + b) /
        all;
  }

  /// Longest run of empty sectors on an orbit, in sectors.
  int gap(int b) {
    final row = cells[b];
    if (row.every((q) => q == 0)) return sectors;
    var longest = 0, run = 0;
    for (var i = 0; i < sectors * 2; i++) {
      run = row[i % sectors] == 0 ? run + 1 : 0;
      longest = math.max(longest, math.min(run, sectors));
    }
    return longest;
  }

  /// Steps to the nearest empty sector on the current orbit: positive means
  /// keep walking to the right around the subject.
  int? nearestGap() {
    final b = band;
    if (b == null) return null;
    for (var d = 0; d <= sectors ~/ 2; d++) {
      if (cells[b][(sector + d) % sectors] == 0) return d;
      if (cells[b][(sector - d) % sectors] == 0) return -d;
    }
    return null;
  }
}

/// What still stands between a capture and a dependable reconstruction.
enum Shortfall { views, orbit, gap }

/// Minimums for a capture that usually registers: a near-complete eye-level
/// orbit without a wide hole and enough distinct sharp views.
const minViews = 20, maxGapSectors = 2, eyeLevelCoverage = .8;

Shortfall? shortfall(ScanTracker scan, int views) {
  if (views < minViews) return Shortfall.views;
  if (!scan.oriented) return null;
  if (scan.coverage(0) < eyeLevelCoverage) return Shortfall.orbit;
  if (scan.gap(0) > maxGapSectors) return Shortfall.gap;
  return null;
}
