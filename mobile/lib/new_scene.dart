import 'dart:io';

import 'package:image_picker/image_picker.dart';
import 'package:material_ui/material_ui.dart';

import 'capture.dart';
import 'service.dart';
import 'ui.dart';

const methodHints = {
  'diverse': '兼顾清晰度和视角差异，适合大多数环绕拍摄。',
  'sharp': '只看清晰度和曝光，适合手持抖动较多的视频。',
  'novel': '尽量避开相似画面，适合走动速度不均的视频。',
  'uniform': '按时间等间隔取帧，适合做对照实验。',
};

class NewScene extends StatefulWidget {
  const NewScene(this.api, {super.key});
  final StudioApi api;
  @override
  State<NewScene> createState() => _NewSceneState();
}

class _NewSceneState extends State<NewScene> {
  late final name = TextEditingController(text: defaultName());
  List<File> files = [];
  List<int>? sizes;
  String method = 'diverse';
  int budget = 80;
  bool prune = false;
  double? progress;
  String? draft, selectionProblem, uploadProblem;
  Map? limits;

  @override
  void initState() {
    super.initState();
    widget.api.captureLimits().then((v) {
      if (mounted) setState(() => limits = v);
    }, onError: (_) {});
  }

  @override
  void dispose() {
    name.dispose();
    super.dispose();
  }

  static String defaultName() {
    final t = DateTime.now();
    String two(int n) => n.toString().padLeft(2, '0');
    return '${t.month}月${t.day}日 ${two(t.hour)}:${two(t.minute)}';
  }

  bool get locked => progress != null || draft != null;

  Future<void> pick(String source) async {
    List<File> chosen = [];
    try {
      if (source == 'camera') {
        chosen =
            await Navigator.push<List<File>>(
              context,
              MaterialPageRoute(
                builder: (_) => CapturePage(
                  maxBytes:
                      (limits?['max_bytes'] as int?) ?? defaultMaxUploadBytes,
                  maxSeconds:
                      (limits?['max_video_seconds'] as int?) ??
                      defaultMaxVideoSeconds,
                ),
              ),
            ) ??
            [];
      } else if (source == 'video') {
        final v = await ImagePicker().pickVideo(source: ImageSource.gallery);
        if (v != null) chosen = [File(v.path)];
      } else {
        chosen = [
          for (final x in await ImagePicker().pickMultiImage()) File(x.path),
        ];
      }
    } catch (_) {
      if (mounted) {
        setState(() => selectionProblem = '无法读取素材。请在系统设置里允许访问相机和相册。');
      }
      return;
    }
    if (chosen.isEmpty || !mounted) return;
    List<int>? checked;
    try {
      checked = await widget.api.checkedSizes(chosen);
    } on StateError catch (e) {
      if (mounted) setState(() => selectionProblem = e.message);
      return;
    } catch (_) {
      // Limits are unavailable offline; the selection is checked again on upload.
    }
    if (mounted) {
      setState(() {
        files = chosen;
        sizes = checked;
        selectionProblem = null;
      });
    }
  }

  Future<void> send() async {
    final title = name.text.trim();
    setState(() {
      progress = 0;
      uploadProblem = null;
    });
    try {
      final checked = sizes ?? await widget.api.checkedSizes(files);
      draft ??= (await widget.api.json('POST', '', {
        'name': title,
        'method': method,
        'budget': budget,
        'prune': prune,
      }))['id'];
      await widget.api.upload(draft!, files, checked, (v) {
        if (mounted) setState(() => progress = v);
      });
      if (mounted) Navigator.pop(context, title);
    } catch (e) {
      if (mounted) {
        setState(() {
          progress = null;
          uploadProblem = explain(e);
        });
      }
    }
  }

  Future<void> editSettings() async {
    await showGlassSheet<void>(
      context,
      (ctx) => StatefulBuilder(
        builder: (ctx, update) {
          final t = Theme.of(ctx);
          void set(VoidCallback change) {
            update(change);
            setState(() {});
          }

          return SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(0, 0, 0, 24),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(24, 0, 24, 8),
                  child: Text('挑选关键帧的方式', style: t.textTheme.titleMedium),
                ),
                RadioGroup<String>(
                  groupValue: method,
                  onChanged: (v) => set(() => method = v!),
                  child: Column(
                    children: [
                      for (final entry in methodNames.entries)
                        RadioListTile<String>(
                          value: entry.key,
                          contentPadding: const EdgeInsets.symmetric(
                            horizontal: 16,
                          ),
                          title: Text(
                            entry.key == 'diverse'
                                ? '${entry.value}（推荐）'
                                : entry.value,
                          ),
                          subtitle: Text(methodHints[entry.key]!),
                        ),
                    ],
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(24, 24, 24, 0),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Text('最多使用的帧数', style: t.textTheme.titleMedium),
                      const SizedBox(height: 4),
                      Text(
                        '帧数越多，细节越完整，重建也越久。',
                        style: t.textTheme.bodyMedium?.copyWith(
                          color: t.colorScheme.onSurfaceVariant,
                        ),
                      ),
                      const SizedBox(height: 16),
                      LayoutBuilder(
                        builder: (_, box) => PillSelector<int>(
                          values: const [40, 80, 120],
                          selected: budget,
                          itemWidth: (box.maxWidth - 10) / 3,
                          label: (n) => '$n 帧',
                          onChanged: (n) => set(() => budget = n),
                        ),
                      ),
                      const SizedBox(height: 16),
                      SwitchListTile(
                        value: prune,
                        onChanged: (v) => set(() => prune = v),
                        contentPadding: EdgeInsets.zero,
                        title: const Text('剪枝精简'),
                        subtitle: const Text(
                          '训练得更久，再去掉约八成贡献最小的高斯点：漂浮物更少、'
                          '模型更小。重建多花约 4 分钟。',
                        ),
                      ),
                      const SizedBox(height: 24),
                      FilledButton(
                        style: FilledButton.styleFrom(
                          minimumSize: const Size.fromHeight(48),
                        ),
                        onPressed: () => Navigator.pop(ctx),
                        child: const Text('完成'),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  Widget sources() {
    final l = limits;
    final hint = l == null
        ? '一段视频，或至少三张照片。'
        : '一段视频，或 ${l['min_images']}–${l['max_files']} 张照片。'
              '总计不超过 ${l['max_bytes'] ~/ (1024 * 1024)} MiB。';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            for (final (i, (id, label, icon, shape)) in [
              (
                'camera',
                '拍摄',
                Icons.photo_camera_outlined,
                MaterialShapes.cookie9Sided,
              ),
              (
                'photos',
                '选择照片',
                Icons.photo_library_outlined,
                MaterialShapes.clover4Leaf,
              ),
              (
                'video',
                '选择视频',
                Icons.videocam_outlined,
                MaterialShapes.softBurst,
              ),
            ].indexed) ...[
              if (i > 0) const SizedBox(width: 12),
              Expanded(
                child: SourceTile(
                  label: label,
                  icon: icon,
                  shape: shape,
                  onTap: () => pick(id),
                ),
              ),
            ],
          ],
        ),
        const SizedBox(height: 12),
        Text(
          hint,
          style: TextStyle(
            color: Theme.of(context).colorScheme.onSurfaceVariant,
          ),
        ),
      ],
    );
  }

  Widget selection() {
    final t = Theme.of(context);
    final video =
        files.length == 1 &&
        ![
          'jpg',
          'jpeg',
          'png',
          'webp',
        ].contains(files.first.path.split('.').last.toLowerCase());
    final total = sizes?.fold<int>(0, (a, b) => a + b);
    final summary = [
      video ? '1 段视频' : '${files.length} 张照片',
      if (total != null) formatBytes(total),
    ].join(' · ');
    return Glass(
      shared: true,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 16, 8, 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            SizedBox(
              height: 72,
              child: video
                  ? Align(
                      alignment: AlignmentDirectional.centerStart,
                      child: ShapeBadge(
                        icon: Icons.movie_outlined,
                        shape: MaterialShapes.softBurst,
                        size: 72,
                      ),
                    )
                  : ListView.separated(
                      scrollDirection: Axis.horizontal,
                      itemCount: files.length,
                      separatorBuilder: (_, _) => const SizedBox(width: 8),
                      itemBuilder: (_, i) => ClipRSuperellipse(
                        borderRadius: BorderRadius.circular(16),
                        child: Image.file(
                          files[i],
                          width: 72,
                          height: 72,
                          fit: BoxFit.cover,
                          cacheWidth: 216,
                          errorBuilder: (_, _, _) =>
                              const SizedBox.square(dimension: 72),
                        ),
                      ),
                    ),
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(child: Text(summary, style: t.textTheme.titleSmall)),
                TextButton(
                  onPressed: locked
                      ? null
                      : () => setState(() {
                          files = [];
                          sizes = null;
                        }),
                  child: const Text('重新选择'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final ready = files.isNotEmpty && name.text.trim().isNotEmpty;
    return PopScope(
      canPop: progress == null,
      child: Scaffold(
        extendBody: true,
        extendBodyBehindAppBar: true,
        appBar: AppBar(
          title: const Text('新建场景'),
          backgroundColor: Colors.transparent,
          surfaceTintColor: Colors.transparent,
          scrolledUnderElevation: 0,
          flexibleSpace: const FrostedBar(),
        ),
        body: Ambient(
          child: Align(
            alignment: Alignment.topCenter,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 640),
              child: ListView(
                padding: EdgeInsets.fromLTRB(
                  16,
                  MediaQuery.paddingOf(context).top + kToolbarHeight + 8,
                  16,
                  160,
                ),
                children: [
                  Text('素材', style: t.textTheme.titleSmall),
                  const SizedBox(height: 12),
                  if (files.isEmpty) sources() else selection(),
                  if (selectionProblem != null) ...[
                    const SizedBox(height: 8),
                    Semantics(
                      liveRegion: true,
                      child: Text(
                        selectionProblem!,
                        style: TextStyle(color: t.colorScheme.error),
                      ),
                    ),
                  ],
                  const SizedBox(height: 32),
                  TextField(
                    controller: name,
                    enabled: !locked,
                    maxLength: 80,
                    onChanged: (_) => setState(() {}),
                    decoration: const InputDecoration(labelText: '场景名称'),
                  ),
                  const SizedBox(height: 16),
                  Glass(
                    shared: true,
                    child: ListTile(
                      enabled: !locked,
                      contentPadding: const EdgeInsetsDirectional.fromSTEB(
                        16,
                        4,
                        12,
                        4,
                      ),
                      title: const Text('重建设置'),
                      subtitle: Text(
                        '${methodNames[method]} · 最多 $budget 帧'
                        '${prune ? ' · 剪枝精简' : ''}',
                      ),
                      trailing: const Icon(Icons.chevron_right_rounded),
                      onTap: editSettings,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
        bottomNavigationBar: SafeArea(
          minimum: const EdgeInsets.fromLTRB(16, 0, 16, 16),
          child: Glass(
            radius: 36,
            opaque: true,
            padding: const EdgeInsets.all(8),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (uploadProblem != null)
                  Padding(
                    padding: const EdgeInsets.fromLTRB(12, 8, 12, 12),
                    child: Semantics(
                      liveRegion: true,
                      child: Text(
                        uploadProblem!,
                        style: TextStyle(color: t.colorScheme.error),
                      ),
                    ),
                  ),
                if (progress != null)
                  Padding(
                    padding: const EdgeInsets.fromLTRB(20, 8, 20, 12),
                    child: LinearProgressIndicator(
                      value: progress,
                      minHeight: 6,
                      borderRadius: BorderRadius.circular(3),
                      semanticsLabel: '上传进度',
                    ),
                  ),
                FilledButton(
                  style: FilledButton.styleFrom(
                    minimumSize: const Size.fromHeight(56),
                  ),
                  onPressed: progress != null || !ready ? null : send,
                  child: Text(
                    progress != null
                        ? '正在上传 ${(progress! * 100).round()}%'
                        : draft == null
                        ? '开始重建'
                        : '重新上传',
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

class SourceTile extends StatelessWidget {
  const SourceTile({
    super.key,
    required this.label,
    required this.icon,
    required this.shape,
    required this.onTap,
  });
  final String label;
  final IconData icon;
  final RoundedPolygon shape;
  final VoidCallback onTap;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Pressable(
      onTap: onTap,
      child: Glass(
        shared: true,
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 20, horizontal: 8),
          child: Column(
            children: [
              ShapeBadge(icon: icon, shape: shape, size: 56),
              const SizedBox(height: 12),
              Text(
                label,
                style: t.textTheme.labelLarge,
                textAlign: TextAlign.center,
              ),
            ],
          ),
        ),
      ),
    );
  }
}
