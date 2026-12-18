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
  final pairs = [
    for (final (n, p) in moved.indexed)
      if (p != null) (points[n]!, p),
  ];
  if (pairs.length < 3) return moved;
  // Orbiting over the top rolls and zooms the image, so points move apart;
  // fit rotation, scale and shift together and drop only clear outliers.
  var keep = pairs;
  for (var pass = 0; pass < 2; pass++) {
    final fit = _similarity(keep);
    final next = [
      for (final pair in pairs)
        if (_residual(fit, pair) <= (pass == 0 ? 10 : 6)) pair,
    ];
    if (next.length < 3) break;
    keep = next;
  }
  final fit = _similarity(keep);
  for (final (n, p) in moved.indexed) {
    if (p != null && _residual(fit, (points[n]!, p)) > 6) moved[n] = null;
  }
  return moved;
}

typedef _Similarity = (double a, double b, double tx, double ty);

/// Least-squares x' = [a −b; b a]·x + t over matched points (Umeyama in 2-D).
_Similarity _similarity(List<((int, int), (int, int))> pairs) {
  var mx = 0.0, my = 0.0, nx = 0.0, ny = 0.0;
  for (final ((x, y), (u, v)) in pairs) {
    mx += x;
    my += y;
    nx += u;
    ny += v;
  }
  final k = pairs.length.toDouble();
  (mx, my, nx, ny) = (mx / k, my / k, nx / k, ny / k);
  var dot = 0.0, cross = 0.0, norm = 0.0;
  for (final ((x, y), (u, v)) in pairs) {
    final (px, py, qx, qy) = (x - mx, y - my, u - nx, v - ny);
    dot += px * qx + py * qy;
    cross += px * qy - py * qx;
    norm += px * px + py * py;
  }
  if (norm == 0) return (1, 0, nx - mx, ny - my);
  final a = dot / norm, b = cross / norm;
  return (a, b, nx - (a * mx - b * my), ny - (b * mx + a * my));
}

double _residual(_Similarity s, ((int, int), (int, int)) pair) {
  final (a, b, tx, ty) = s;
  final ((x, y), (u, v)) = pair;
  return (a * x - b * y + tx - u).abs() + (b * x + a * y + ty - v).abs();
}

/// One orbit around the subject: viewpoint heights in degrees and the number
/// of cells around it, so cells cover similar areas of the viewing dome.
typedef Band = (double low, double high, int cells);

/// Where the camera has looked from, on the dome of viewpoints over the
/// subject, from the phone's gravity-aligned attitude.
class ScanTracker {
  /// Low, eye level, high and steep: KIRI's low, level and overhead orbits,
  /// with a steep one so the top of the subject is seen as well.
  static const bands = <Band>[
    (-45.0, -15.0, 18),
    (-15.0, 20.0, 24),
    (20.0, 50.0, 18),
    (50.0, 90.01, 10),
  ];
  static const low = 0, eyeLevel = 1, high = 2, steep = 3;

  /// Fastest smoothed rotation, in rad/s, that still counts as steady.
  double turnLimit = photoTurnLimit;

  final cells = [for (final b in bands) Float32List(b.$3)];

  /// Orbit time at which each cell was first covered, for the dial's entrance.
  final lit = [for (final b in bands) Float64List(b.$3)];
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
    steadyFor = spin < turnLimit && shake < 1.2 ? steadyFor + dt : 0;
    oriented = true;
  }

  /// Forgets coverage and counts heading from where the phone points now.
  void restart() {
    for (final row in [...cells, ...lit]) {
      row.fillRange(0, row.length, 0);
    }
    if (oriented) _origin = _azimuth;
    heading = 0;
  }

  bool get steady => !oriented || steadyFor >= .25;

  /// The orbit the phone is on now, or null when it looks up more steeply than the low orbit.
  int? get band {
    for (final (i, (low, high, _)) in bands.indexed) {
      if (elevation >= low && elevation < high) return i;
    }
    return null;
  }

  /// Cell of the current heading on orbit [b].
  int cellOf(int b) {
    final n = bands[b].$3;
    return (heading / (2 * math.pi) * n).floor() % n;
  }

  /// Records a usable view from here with [quality] in 0–1; true when it filled a new cell.
  bool mark(double quality, double now) {
    final b = band;
    if (!oriented || b == null) return false;
    final c = cellOf(b);
    final fresh = cells[b][c] == 0;
    if (fresh) lit[b][c] = now;
    cells[b][c] = math.max(cells[b][c], quality);
    return fresh;
  }

  bool get covered => band != null && cells[band!][cellOf(band!)] > 0;

  double coverage(int b) => cells[b].where((q) => q > 0).length / bands[b].$3;

  static double _area(Band b) =>
      math.sin(math.min(b.$2, 90) * math.pi / 180) -
      math.sin(b.$1 * math.pi / 180);

  /// Covered share of the viewing dome the four orbits span, weighted by area.
  double get total {
    final all = bands.map(_area).reduce((a, b) => a + b);
    var sum = 0.0;
    for (final (i, b) in bands.indexed) {
      sum += coverage(i) * _area(b);
    }
    return sum / all;
  }

  /// Longest run of empty cells on an orbit, in cells.
  int gap(int b) {
    final row = cells[b];
    if (row.every((q) => q == 0)) return row.length;
    var longest = 0, run = 0;
    for (var i = 0; i < row.length * 2; i++) {
      run = row[i % row.length] == 0 ? run + 1 : 0;
      longest = math.max(longest, math.min(run, row.length));
    }
    return longest;
  }

  /// Steps to the nearest empty cell on the current orbit: positive means
  /// keep walking to the right around the subject.
  int? nearestGap() {
    final b = band;
    if (b == null) return null;
    final row = cells[b], at = cellOf(b);
    for (var d = 0; d <= row.length ~/ 2; d++) {
      if (row[(at + d) % row.length] == 0) return d;
      if (row[(at - d) % row.length] == 0) return -d;
    }
    return null;
  }
}

/// What still stands between a capture and a dependable reconstruction.
enum Shortfall { views, orbit, gap, high }

/// Minimums for a capture that usually registers: a near-complete eye-level
/// orbit without a wide hole, half an orbit from above, and enough distinct
/// sharp views. The steep and low orbits are advised, not required: tall
/// subjects hide their top and subjects on a table or the floor their underside.
const minViews = 20,
    maxGapSectors = 2,
    eyeLevelCoverage = .8,
    highCoverage = .5,
    advisedCoverage = .5;

/// Steady limits for the smoothed rotation rate, in rad/s. A video keeps every
/// frame, so it asks for about 20°/s instead of 34°/s: slower than feels
/// natural, as KIRI advises, to keep motion blur out of the frames. Neither
/// value has been measured on a phone yet.
const photoTurnLimit = .6, videoTurnLimit = .35;

Shortfall? shortfall(ScanTracker scan, int views) {
  if (views < minViews) return Shortfall.views;
  if (!scan.oriented) return null;
  if (scan.coverage(ScanTracker.eyeLevel) < eyeLevelCoverage) {
    return Shortfall.orbit;
  }
  if (scan.gap(ScanTracker.eyeLevel) > maxGapSectors) return Shortfall.gap;
  if (scan.coverage(ScanTracker.high) < highCoverage) return Shortfall.high;
  return null;
}
