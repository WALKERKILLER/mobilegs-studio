# 从本地启动到第一次重建

## 准备依赖

使用 Python 3.12、Node 24 或更高版本、OpenSSH 8.4+（若使用 SSH 算力节点托管与隧道）、Flutter 3.50.1 与 Android SDK。以下命令从仓库根目录执行。手机和 API 可以在没有训练器的机器上开发。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt pytest
npm ci --prefix admin
(cd mobile && flutter pub get --enforce-lockfile)
```

在 **Linux GPU 节点** 准备 FFmpeg、ffprobe、COLMAP、Brush `brush_app` v0.3.0，确保它们在 Worker 的 `PATH` 中。COLMAP 优先用带 CUDA 的构建：默认的穷举匹配在 CPU 上随视角数平方增长，117 个视角的定位在 CPU 版 3.12.6 上约 678 秒，在 RTX 5060 上的 CUDA 版 4.2.1 约 111 秒。然后运行 `npm ci --prefix worker` 安装锁定的 PlayCanvas 转换器。Brush 使用可用的图形计算设备。Splatfacto 节点需另外配置与 CUDA 驱动兼容的 Nerfstudio、PyTorch 和 gsplat 环境，保证 `ns-train`、`ns-export` 可执行；运行留出实验还需要 `ns-eval`。可查阅 [Brush 发布](https://github.com/ArthurBrussee/brush/releases/tag/v0.3.0) 和 [Nerfstudio 安装](https://docs.nerf.studio/quickstart/installation.html)。

## 运行四个入口

1. 在 Worker 的终端通过运行环境注入 `MGS_WORKER_KEY`。`make worker` 默认在回环端口 9000 监听。`MGS_WORK_DIR` 指向该节点独占的数据目录，`MGS_STEPS` 控制训练步数，默认 5000。步数更高时拍摄轨迹上的视角更清晰，但离开轨迹时漂浮物更多，见 [决策 0008](decisions/0008-pose-and-brush-training-defaults.md)。`MGS_TRAINER=brush` 为默认，`MGS_TRAINER=splatfacto` 选择 CUDA 基线。可选调优环境变量包括 `MGS_MATCHER`（默认 `exhaustive`，可设为 `sequential`）、`MGS_MAPPER`（默认 `incremental`，COLMAP 4.2+ 可设为 `global` 使用 `global_mapper`）、`MGS_BA_GPU`（默认 `auto`：检测到 CUDA GPU 且 COLMAP 支持时开启 GPU 光束平差；`1` 强制开启并在不支持时报错，`0` 关闭）、`MGS_THREADS`（默认按容器 cgroup 配额或可用核数限制 COLMAP 特征提取、匹配、建图与 OpenMP 线程数；见 [决策 0016](decisions/0016-colmap-cgroup-threads-and-gpu-ba.md)）、`MGS_WIDE_SIFT`（默认 `auto`：配准视角不足入选的 95% 时改用宽基线 SIFT 重解一次；`1` 始终使用，`0` 关闭，见 [决策 0011](decisions/0011-wide-baseline-sift-retry.md)）、`MGS_MAX_RESOLUTION`（默认 1200）、`MGS_MAX_SPLATS`（默认 500000）、`MGS_OPAC_LOSS_WEIGHT`、`MGS_REFINE_EVERY`（支持整数或 `auto`）、`MGS_SPLAT_GPU`（打包时 splat-transform 使用的设备，默认 `cpu`；有 WebGPU 的节点填 `splat-transform --list-gpus` 列出的序号。CPU 编码 SOG 的耗时随 Gaussian 数量超线性增长，15 万个约 45 分钟，GPU 约 10 秒）、`MGS_PUP_DIR` 与 `MGS_PUP_PYTHON`（PUP-3DGS 仓库和其 CUDA 环境的 Python。配好后 `/v1/health` 报告 `pruning: true`，手机端在「重建设置」里勾选「剪枝精简」的场景改用 `MGS_PRUNE_STEPS`（默认 15000）步训练，再剪枝并微调 1000 步；`MGS_PUP_PERCENT` 为剪枝比例，默认 0.8，见 [决策 0009](decisions/0009-optional-pup-pruning.md)），`MGS_MAX_UPLOAD_BYTES`（单个场景可接收的素材字节数，默认 4 GiB，须与 API 一致；后台一键部署会自动传入 API 的值，见[决策 0015](decisions/0015-configurable-upload-limit.md)），以及调试开关 `MGS_KEEP_RUNS=1`（保留已完成任务的运行目录供排查）。
2. 在 API 终端独立注入 `MGS_ADMIN_KEY` 和 `MGS_CLIENT_KEY`，运行 `make api`（回环端口 8000）。`MGS_API_DIR` 决定数据库、素材和资产位置。`MGS_MAX_UPLOAD_BYTES` 设定每个场景的素材总量上限，默认 4 GiB，只接受正整数字节数；它限制磁盘占用和压缩包解包大小，不能取消。调高后，手动启动的 Worker 也要设成不小于该值，否则场景会在派发前失败并提示该变量。每个数据目录运行一个 Uvicorn 进程。可以从凭据管理器提供 `MGS_NODE_KEYS`，值为以完整节点源地址作键的 JSON 对象。凭据不写入仓库。
3. 在另一终端运行 `make admin`，打开 Vite 输出的本地地址。输入管理员凭据进入运维中台：可在「算力集群」选择「SSH 算力服务器」填写租用 GPU 机的 SSH 连接信息（支持直接粘贴云平台 `ssh -p ... user@host` 命令解析及多卡 `gpu_index` 拆分），一键自动推送运行包、执行 [scripts/bootstrap-worker.sh](../scripts/bootstrap-worker.sh) 准备 Brush v0.3.0 / COLMAP / FFmpeg / `splat-transform` 环境并建立本地 `ssh -N -L` 加密隧道；也可在「接入向导」复制独立命令手动执行，或在「直连 Worker」登记 `http://127.0.0.1:9000` / HTTPS 地址。中台同时支持直接在 Web 上传素材发起重建、实时查看训练点云/相机快照与选帧拼版、内嵌预览和下载高清/流畅 3D 查看器及重建指标。
4. 通过 USB 在 Android 调试设备执行 `adb reverse tcp:8000 tcp:8000`，再运行 `(cd mobile && flutter run)`。在手机连接设置填 `http://127.0.0.1:8000` 和客户端凭据。实机通过网络访问时使用自己的 HTTPS API 地址。后台构建产物位于 `admin/dist`，部署时由同源反代把 `/v1` 转到 API。

## 采集与查看

选择有纹理的静止主体，慢速环绕 30–90 秒，维持相邻视角重叠。从「新建场景」点「拍摄」进入引导相机：默认使用 1080p（右上角可在 1080p、4K、720p 间切换），先对准物体拍第一张或在视频模式下开始录制，之后会自动锁定曝光和对焦（顶部锁图标可手动切换），沿表盘提示绕行，新角度会自动拍摄，右上角可暂停自动拍摄；视频模式在录制时同样点亮表盘。表盘刻度、底部的视角、环绕、精度和配准读数，以及顶部的一句提示，会指出光线、速度、模糊、高度和下一个空缺方向。也可从相册导入 JPEG、PNG、WebP、MP4、MOV。一次提交一段视频或至少三张照片，总计默认最多 4 GiB（由服务端设定）、240 个文件，视频最长十分钟；拍摄页录像到其中先到的上限时自动结束。照片和视频分别提交。跨设备使用同一个客户端凭据即可看到同一课程工作空间。

提交后点开进行中的场景，可实时查看选帧、相机定位、稀疏点云和训练快照，单指拖动旋转，双指缩放，双击复位。完成后点「打开场景」。查看器底部的工具切换查看、测量、标注和选区：测量模式依次轻点表面量出折线，用尺子图标把最后一段校准为实际长度；标注模式轻点后命名；选区模式轻点两个对角后导出盒内或盒外的 PLY（需在线）。右上角调整画质：高清使用完整模型；均衡使用完整模型和性能优先的渲染分辨率；流畅使用减量模型；自动模式在持续低帧率时改用流畅档；取不到当前档位的查看器文件时，改用已下载的另一份并降低渲染分辨率。同一菜单的「显示实时帧率」在左上角显示按实际绘制帧统计的帧率和当前实际画质，模型停止重绘时显示「静止」；这项设置保存在手机上。分享菜单可公开或关闭展示链接、导出 PLY、SOG、离线 HTML 和重建指标，分享带标注的截图，或运行渲染测评。离线 HTML 在浏览器中自带同样的工具栏。已下载画质可在离线页打开，删除离线副本可以回收手机空间。

Android 模拟器应启用宿主机 GPU，API 31 自带的 SwiftShader 配置在本次测试中显示黑屏。模拟器的合成相机可以验证拍摄流程；用 `adb emu sensor set gyroscope 0:0.5:0` 短暂旋转、再置零，可驱动表盘方位。

## Source attribution

仓库治理层来自 [RepoSeed](https://github.com/EricSanchezok/repo-seed)，版本记在 [manifest](../.repo-seed/manifest.json)。后台 UI 基础组件（`badge`、`button`、`card`、`dialog`、`input`、`switch`、`table`、`tabs`）改编自 [shadcn/ui New York v4 官方注册表](https://ui.shadcn.com/r/styles/new-york-v4/button.json)，许可证随 [组件源码](../admin/src/components/ui/LICENSE.md) 保留；`primitives.tsx`（`Label`、`Separator`、`Progress`）为本仓库自写组件。Worker 的独立 HTML 由锁定版本的 [PlayCanvas SplatTransform](https://github.com/playcanvas/splat-transform) 导出，场景工具在其公开的 Viewer handle 上工作。可选剪枝调用外部检出的 [PUP 3D-GS](https://github.com/j-alex-hanson/gaussian-splatting-pup)，它采用 Inria 非商用许可，代码不进入本仓库。有关贡献和分支晋级，见[开发流程](branches.md)。
