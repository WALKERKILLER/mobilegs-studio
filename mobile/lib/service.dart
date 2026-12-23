import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

const stageNames = {
  'draft': '上传未完成',
  'queued': '排队中',
  'dispatching': '发送素材',
  'selecting': '挑选关键帧',
  'poses': '计算相机位置',
  'training': '训练 Gaussian',
  'packing': '生成查看器',
  'ready': '已完成',
  'canceled': '已停止',
  'failed': '重建失败',
};

/// Stages a running reconstruction passes through, in order.
const pipeline = [
  'queued',
  'dispatching',
  'selecting',
  'poses',
  'training',
  'packing',
];

/// Stages after which an attempt never changes; retry starts a new attempt.
const finished = {'ready', 'failed', 'canceled'};

const methodNames = {
  'diverse': '清晰且视角分散',
  'sharp': '优先清晰',
  'novel': '优先视角差异',
  'uniform': '均匀取帧',
};

/// How long one media file may take to upload: 15 minutes plus the time it
/// needs at 512 KiB/s, so a slow link can still finish a multi-GiB video.
Duration uploadTimeout(int bytes) =>
    Duration(seconds: 15 * 60 + bytes ~/ (512 * 1024));

/// A sentence the person can act on, for any failure a request can raise.
String explain(Object error) => switch (error) {
  StateError(:final message) => message,
  FormatException(:final message) => message,
  TimeoutException() => '连接超时。请检查网络后重试。',
  SocketException() || http.ClientException() => '无法连接服务器。请检查地址和网络。',
  _ => '操作没有完成。请检查网络后重试。',
};

/// A reconstruction's latest live preview, decoded for drawing.
///
/// Points live in a display space where the subject sits at the origin, +Y is
/// up and 90% of the sparse cloud falls within a unit radius.
class Preview {
  Preview(this.info) {
    final bytes = base64Decode(info['points'] as String? ?? '');
    final data = ByteData.sublistView(bytes);
    // Records are int16 x, y, z (±4 radii), then r, g, b, footprint, opacity bytes.
    const stride = 11;
    final n = bytes.length ~/ stride;
    xyz = Float32List(n * 3);
    sizes = Float32List(n);
    colors = Int32List(n);
    for (var i = 0; i < n; i++) {
      final o = i * stride;
      for (var k = 0; k < 3; k++) {
        xyz[i * 3 + k] = data.getInt16(o + k * 2, Endian.little) / 32767 * 4;
      }
      final footprint = bytes[o + 9] / 400;
      sizes[i] = footprint * footprint;
      colors[i] =
          bytes[o + 10] << 24 |
          bytes[o + 6] << 16 |
          bytes[o + 7] << 8 |
          bytes[o + 8];
    }
    cameras = [
      for (final c in info['cameras'] as List? ?? const [])
        Float32List.fromList([
          for (final v in c as List) (v as num).toDouble(),
        ]),
    ];
  }

  final Map<String, dynamic> info;
  late final Float32List xyz, sizes;
  late final Int32List colors;

  /// Per camera: view index, centre, forward and up, all in display space.
  late final List<Float32List> cameras;

  int get rev => info['rev'] as int;
  int get count => sizes.length;
  bool get splats => info['kind'] == 'splats';
  int get views => info['views'] as int? ?? 0;
}

class StudioApi {
  StudioApi(this.origin, this.key);
  final String origin, key;
  final http.Client client = http.Client();
  Future<dynamic>? _limits;

  /// A credential is entered for each session; without it only offline scenes open.
  bool get connected => key.isNotEmpty;
  String get host => Uri.parse(origin).host;
  Map<String, String> get headers => {'Authorization': 'Bearer $key'};
  Uri uri(String path) => Uri.parse('$origin/v1/scenes$path');

  static String normalize(String value) {
    final u = Uri.tryParse(value.trim());
    if (u == null ||
        u.host.isEmpty ||
        u.userInfo.isNotEmpty ||
        u.hasQuery ||
        u.hasFragment ||
        !['', '/'].contains(u.path) ||
        !(u.scheme == 'https' ||
            (u.scheme == 'http' &&
                ['localhost', '127.0.0.1', '::1'].contains(u.host)))) {
      throw const FormatException(
        '请输入以 https:// 开头的地址。本机调试可用 http://127.0.0.1',
      );
    }
    return u.origin;
  }

  Future<void> check(http.StreamedResponse r) async {
    if (r.statusCode >= 300) {
      final text = await r.stream.bytesToString();
      dynamic detail;
      try {
        detail = jsonDecode(text)['detail'];
      } catch (_) {}
      throw StateError(
        detail is String ? detail : '服务器没有完成请求（${r.statusCode}）。',
      );
    }
  }

  Future<dynamic> json(String verb, String path, [Object? data]) async {
    final req = http.Request(verb, uri(path))..headers.addAll(headers);
    if (data != null) {
      req.headers['Content-Type'] = 'application/json';
      req.body = jsonEncode(data);
    }
    final r = await client.send(req).timeout(const Duration(seconds: 20));
    await check(r);
    return jsonDecode(await r.stream.bytesToString());
  }

  final _previews = <String, Preview>{};
  final _sheets = <String, Future<ui.Image>>{};

  /// The live preview at revision [rev], fetched once per revision.
  Future<Preview> preview(String id, int rev) async {
    final known = _previews[id];
    if (known != null && known.rev >= rev) return known;
    final fresh = Preview(
      Map<String, dynamic>.from(await json('GET', '/$id/preview/preview.json')),
    );
    return _previews[id] = fresh;
  }

  /// Contact sheet of the selected views; tile N belongs to camera N.
  Future<ui.Image> viewSheet(String id) => _sheets[id] ??= () async {
    try {
      final r = await client
          .get(uri('/$id/preview/views.jpg'), headers: headers)
          .timeout(const Duration(seconds: 20));
      if (r.statusCode != 200) throw StateError('预览图还没有准备好。');
      final codec = await ui.instantiateImageCodec(r.bodyBytes);
      return (await codec.getNextFrame()).image;
    } catch (_) {
      _sheets.remove(id);
      rethrow;
    }
  }();

  Future<dynamic> captureLimits() =>
      _limits ??= json('GET', '/capture-limits')
        ..catchError((_) => _limits = null);

  /// Validates a selection against the server's limits and returns each file's size.
  Future<List<int>> checkedSizes(List<File> files) async {
    final limits = await captureLimits();
    final types = files.map((f) => '.${f.path.split('.').last.toLowerCase()}');
    final video = files.length == 1 && limits['videos'].contains(types.first);
    final photos =
        files.length >= limits['min_images'] &&
        types.every((ext) => limits['images'].contains(ext));
    if ((!video && !photos) || files.length > limits['max_files']) {
      throw StateError(
        '请选择一段视频，或 ${limits['min_images']}–${limits['max_files']} 张照片'
        '（${limits['images'].join('、')}）。',
      );
    }
    final sizes = await Future.wait(files.map((f) => f.length()));
    if (sizes.contains(0)) throw StateError('有文件是空的，请重新选择。');
    if (sizes.fold(0, (a, b) => a + b) > limits['max_bytes']) {
      throw StateError('素材总计不能超过 ${limits['max_bytes'] ~/ (1024 * 1024)} MiB。');
    }
    return sizes;
  }

  Future<void> upload(
    String id,
    List<File> files,
    List<int> sizes,
    void Function(double) progress,
  ) async {
    final total = sizes.fold(0, (a, b) => a + b);
    int sent = 0;
    for (var i = 0; i < files.length; i++) {
      final ext = files[i].path.split('.').last.toLowerCase();
      final req = http.StreamedRequest('PUT', uri('/$id/media/$i?ext=.$ext'))
        ..headers.addAll(headers)
        ..contentLength = sizes[i];
      final response = client.send(req);
      final pump = req.sink
          .addStream(
            files[i].openRead().map((bytes) {
              sent += bytes.length;
              progress(sent / total);
              return bytes;
            }),
          )
          .whenComplete(() => req.sink.close());
      await Future.wait([
        pump,
        response.then((r) async {
          await check(r);
          await r.stream.drain<void>();
        }),
      ], eagerError: true).timeout(uploadTimeout(sizes[i]));
    }
    await json('POST', '/$id/submit');
  }

  Future<Directory> cacheRoot() async => Directory(
    '${(await getApplicationSupportDirectory()).path}/scenes/${base64Url.encode(utf8.encode(origin))}',
  );

  /// Scenes with at least one downloaded viewer, with their on-device size in `bytes`.
  Future<List<Map<String, dynamic>>> offline() async {
    final root = await cacheRoot();
    if (!await root.exists()) return [];
    final items = <Map<String, dynamic>>[];
    await for (final dir in root.list()) {
      final meta = File('${dir.path}/scene.json');
      if (!await meta.exists()) continue;
      var bytes = 0;
      await for (final f in (dir as Directory).list()) {
        if (f is File) bytes += await f.length();
      }
      items.add({...jsonDecode(await meta.readAsString()), 'bytes': bytes});
    }
    items.sort((a, b) => '${b['created']}'.compareTo('${a['created']}'));
    return items;
  }

  Future<File?> cachedCover(String id) async {
    final f = File('${(await cacheRoot()).path}/$id/cover.jpg');
    return await f.exists() ? f : null;
  }

  Future<File> asset(Map scene, String name) async {
    final id = scene['id'] as String;
    if (!RegExp(r'^[0-9a-f]{32}$').hasMatch(id)) {
      throw const FormatException('场景编号无效。');
    }
    final dir = Directory('${(await cacheRoot()).path}/$id');
    await dir.create(recursive: true);
    final f = File('${dir.path}/$name');
    if (await f.exists()) return f;
    if (!connected) throw StateError('这个画质还没有下载。连接服务后再打开。');
    final req = http.Request('GET', uri('/$id/assets/$name'))
      ..headers.addAll(headers);
    final r = await client.send(req).timeout(const Duration(seconds: 25));
    await check(r);
    final part = File(
      '${f.path}.${DateTime.now().microsecondsSinceEpoch}.part',
    );
    try {
      await r.stream
          .timeout(const Duration(seconds: 40))
          .pipe(part.openWrite());
      if (r.contentLength != null && await part.length() != r.contentLength) {
        throw StateError('下载中断，请重试。');
      }
      await part.rename(f.path);
      if (name.endsWith('.html')) await saveName(scene);
      return f;
    } finally {
      if (await part.exists()) await part.delete();
    }
  }

  /// Keeps the offline copy's metadata in step with the library.
  Future<void> saveName(Map scene) async {
    final dir = Directory('${(await cacheRoot()).path}/${scene['id']}');
    if (!await dir.exists()) return;
    final meta = File('${dir.path}/scene.json');
    if (!await meta.exists() &&
        !await File('${dir.path}/viewer.html').exists() &&
        !await File('${dir.path}/lite.html').exists()) {
      return;
    }
    final tmp = File('${meta.path}.part');
    await tmp.writeAsString(
      jsonEncode({
        for (final k in ['id', 'name', 'method', 'budget', 'created'])
          k: scene[k],
      }),
    );
    await tmp.rename(meta.path);
  }

  Future<void> forget(String id) async {
    final dir = Directory('${(await cacheRoot()).path}/$id');
    if (await dir.exists()) await dir.delete(recursive: true);
  }
}
