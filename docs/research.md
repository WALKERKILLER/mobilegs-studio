# 开发路线与研究验收

## 课程目标和交付顺序

验收以同一部手机完成「采集 → 提交 → 查看」为主线。训练耗时、独立视角画质、模型大小和手机交互性能分别报告。2026 年 11 月 23 日的课程蓝图给出了四周安排，本仓库按可独立合并的交付物组织开发。

| 阶段 | 可并行的工作 | 晋级证据 |
| --- | --- | --- |
| A · 打通公共样例 | 手机拍摄和连接 UI；后端协议；Worker 环境；查看器 | API 派发真实图片，COLMAP 配准，训练得到 PLY，手机可读取 SOG 查看器 |
| B · 自采闭环 | 客户端权限与恢复；节点断线和任务重试；离线查看 | 一件自采物体和一个室内或建筑场景。保存素材授权、失败样例、阶段时间和离线录屏 |
| C · 做一项可复现实验 | 选帧消融；留出视角配准；同场景压缩与端侧画质测量 | 至少三处自采场景，每处固定训练/测试序列，40/80/120 帧，保留失败行 |
| D · 课程演示 | 两种设备配置测评；报告图表；演示包回归 | 冷/热启动、首个可交互画面、FPS/p95 帧时、峰值内存；分享实验参数、截图与视频 |

移动端使用 Flutter，训练 Worker 可切换 Brush 和蓝图的 Splatfacto 基线。同一节点先用一种训练器完成全部消融。SQLite 队列可以在单控制面下并行使用多个 Worker；多 API 副本的租约调度、Streamed SOG 空间分块及 VGGT 初始化属于独立研究路线。WebXR 依赖浏览器和硬件能力，手机端几何选区按空间盒分离主体，语义分割需要单独实验。

## 选帧消融

均匀基线按时间段取中点。清晰度策略用缩放灰度图的 Laplacian 方差并扣除过曝、欠曝像素占比。新颖度策略比较与上一入选视角的灰度差。联合策略在时间分层内按质量与差异排序，并排除近重复。差异可能来自光照变化，不能单凭该分数认定获得新视角。重建结束后，注册相机中心在最佳拟合平面上的八扇区直方图和稀疏点平均重投影误差用于诊断。单面建筑和平移走廊不适合套用绕物环拍的覆盖解释。

```sh
# 普通训练节点的配准、耗时、体积对照
MGS_STEPS=5000 .venv/bin/python -m experiments.compare captures/object trials/object --budgets 40 80 120

# 已准备 Nerfstudio / gsplat 的 CUDA 节点，固定未参与选帧和建图的测试照片
MGS_TRAINER=splatfacto MGS_STEPS=5000 .venv/bin/python -m experiments.compare captures/train trials/heldout --holdout captures/test --budgets 40 80 120
```

每次运行使用新的输出目录。在留出模式下先用训练图像建图，再把测试图像定位到固定模型；固定测试集未完全配准的组记录失败。按独立文件清单向 Nerfstudio 提供训练和评估图像，使用 `ns-eval` 导出 PSNR、SSIM 和 LPIPS。Splatfacto 实验环境需要预先准备 LPIPS 使用的模型权重。所有策略保存同一预算、训练器、步数和种子。`results.jsonl` 保留每一次尝试，`metrics.json` 记录实际入选索引与张数。去重后张数低于预算时，报告实际张数；等张数对照需重新取共同可达预算。

## 公共数据试跑

Sceaux Castle 的 11 张照片由 Pierre Moulon 拍摄。一次经真实 HTTP 控制面派发的 Brush 短训练使用全部 11 张，配准 11 张，180 步。从 Worker 选帧开始至资产打包完成为 20.20 秒，PLY 1,627,353 字节，SOG 267,833 字节。另一次固定 8 帧预算的试跑中，均匀、清晰度、新颖度和联合策略各配准了 8 张，耗时依次为 13.73、14.39、13.40、13.43 秒。此组没有独立测试视角，无法判断哪种策略的重建画质更好。可用上面的第一条命令替换数据目录、步数和预算复现；测量只对应本次环境。[公开输入](https://github.com/openMVG/ImageDataset_SceauxCastle)

用这组公开照片编码的测试 MP4 另走了一次手机上传流程。Android 系统文件选择器选中视频后，客户端上传、服务派发、Worker 从 44 个候选帧中选取 11 帧并配准 11 帧，180 步训练和打包共 15.64 秒，随后在原客户端打开结果。这个视频用于复核解码、去重和手机交互；实拍物体与室内场景的质量验收需要独立采集。

## Brush 留出消融

使用 `experiments/brush_ablation.py` 可在不安装 Nerfstudio 的情况下，直接调用 Brush v0.3.0 的 `--eval-split-every 8` 与 `--eval-every` 对同一份素材做单变量消融（位姿配准与训练超参数）。下面记录 44.78 秒 4K 60 fps 椅子环绕视频（`budget=80`、`method=diverse`、RTX 5060 Laptop GPU）的实测对照，默认参数的取舍见[决策 0008](decisions/0008-pose-and-brush-training-defaults.md)。

```sh
.venv/bin/python -m experiments.brush_ablation captures/chair.zip trials/chair-ablation --suite all
```

| 阶段 / 实验组 | 关键变量 | 配准 / 留出图 | 训练耗时 s | Splat 数 | PSNR | SSIM |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `pose_baseline` | `single_camera=False`, `sequential` | 42/80（2 个模型，6 留出） | 111.36 | 24,781 | 24.89 | 0.8459 |
| `pose_single_cam` | `single_camera=True`, `sequential` | 42/80（2 个模型，6 留出） | 85.58 | 24,792 | 25.13 | 0.8474 |
| `pose_exhaustive` | `single_camera=True`, `exhaustive` | 80/80（1 个模型，10 留出） | 90.02 | 44,622 | 23.36 | 0.8484 |
| `res_1600` | `--max-resolution 1600`（5000 步） | 80/80（10 留出） | 143.89 | 43,324 | 23.45 | 0.8589 |
| `refine_frames` | `--refine-every 80`（5000 步） | 80/80（10 留出） | 150.98 | 388,909 | 23.61 | 0.8643 |
| `opac_1e-8` | `--opac-loss-weight 1e-8`（5000 步） | 80/80（10 留出） | 89.32 | 44,200 | 23.28 | 0.8469 |
| `opac_1e-7` | `--opac-loss-weight 1e-7`（5000 步） | 80/80（10 留出） | 91.63 | 40,564 | 23.14 | 0.8442 |
| `opac_1e-5` | `--opac-loss-weight 1e-5`（5000 步） | 80/80（10 留出） | 79.93 | 8,937 | 20.73 | 0.7874 |
| `steps_15000` | `--total-steps 15000`（1200 px） | 80/80（10 留出） | 375.48 | 374,043 | 24.77 | 0.8765 |
| `combined_15k` | `--total-steps 15000 --max-resolution 1600` | 80/80（10 留出） | 567.47 | 378,065 | 24.57 | 0.8767 |
| `steps_30000` | `--total-steps 30000`（1200 px） | 80/80（10 留出） | 811.54 | 362,279 | 25.25 | 0.8787 |

另一段 26.59 秒的手机饮水机环绕视频（`budget=120`、`method=diverse`）检验了视频选帧预算。曾经试过按每秒 2 个视角封顶，这段视频因此只剩 52 个视角，留出 PSNR 比原流程低 2.3 dB，该上限已撤销。`before` 与两组 `fixed` 使用相同的 117 个入选视角和 15 张留出图；`after` 只有 52 个视角、7 张留出图。

| 实验组 | 视角 | 内参 / 匹配 | 位姿 s | 步数 | 训练 s | Splat 数 | PSNR | SSIM |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `before` | 117 | 逐图 / 顺序 | 124.69 | 5000 | 106.17 | 35,958 | 29.90 | 0.9416 |
| `after`（每秒 2 视角上限） | 52 | 共用 / 穷举 | 172.62 | 15000 | 388.83 | 103,119 | 27.60 | 0.9088 |
| `fixed` | 117 | 共用 / 穷举 | 678.02 | 5000 | 131.82 | 46,062 | 30.44 | 0.9455 |
| `fixed` | 117 | 共用 / 穷举 | 678.02 | 15000 | 485.84 | 153,198 | 32.57 | 0.9562 |

## 手机渲染测量

在应用查看器的分享菜单选「测评渲染性能」，或在离线 HTML 的「查看」工具栏点「测评 120 帧」。查看器按同一动画轨迹采样，报告平均 FPS、p95 帧间隔、实际画布尺寸和渲染质量，并导出 JSON 记录。`first_viewer_frame_ms` 从本地 HTML 导航计到首个模型画面，排除了手机从 API 下载资产的时间。对每种机型和画质分别重复，并注明冷启动、已缓存资产或首次下载。Android 可在测试期间定期读取 `adb shell dumpsys meminfo dev.mobilegs.mobilegs` 的 TOTAL PSS，单独记录应用进程采样峰值和采样间隔；该值不包含独立的 WebView 渲染进程。

另一次同场景训练使用 1,600 步，11/11 张配准，Worker 端耗时 58.92 秒，PLY 2,221,365 字节、SOG 467,966 字节。浏览器验证了初始相机对准建筑；Android API 31 模拟器使用宿主机 GPU 的配置在移除 API 转发、结束进程并冷启动后，从本地缓存显示了建筑。软件 SwiftShader 配置在同一场景上出现黑屏。这两次使用相同的虚拟设备规格，实体手机的性能和功耗仍待采样。

同一 API 31 模拟器使用宿主机 GPU，切换两种显示分辨率，在最终 1,600 步演示资产上每档测一次。该次训练用时 62.38 秒，PLY 2,220,421 字节，SOG 466,784 字节。PSS 在测量按钮执行期间按约半秒采样。下表是复现和检查渲染档位的记录，实体机续航和持续热负载需要单独测试。

| 模拟器显示 | 手动画质 | 实际画布 | 首帧 ms | 平均 FPS | p95 ms | 应用 PSS 采样峰值 MiB |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 1080×2280 | 高清 | 1081×1713 | 536 | 58.5 | 20.3 | 404.1 |
| 1080×2280 | 均衡 | 541×857 | 519 | 60.0 | 18.5 | 389.8 |
| 1080×2280 | 流畅 | 541×857 | 505 | 60.0 | 18.1 | 378.9 |
| 720×1520 | 高清 | 721×933 | 505 | 60.0 | 18.1 | 369.2 |
| 720×1520 | 均衡 | 361×467 | 516 | 60.0 | 18.8 | 371.0 |
| 720×1520 | 流畅 | 361×467 | 492 | 60.0 | 18.6 | 372.1 |

表中流畅档所测的是均匀保留 35%、仍带三阶球谐的减量资产，与当前打包的一阶球谐、自适应减量版本不同；流畅档需在同一设置下重测。

## 参考依据

- Kerbl 等的 3DGS 从标定产生的稀疏点初始化，优化各向异性 Gaussian 并进行可见性排序渲染。课程评估应直接比较同一留出视角的渲染和原图。[SIGGRAPH 2023 原论文与代码](https://repo-sam.inria.fr/fungraph/3d-gaussian-splatting/)
- COLMAP 的命令行可分别运行特征提取、匹配、稀疏建图和去畸变。分开记录阶段可区别位姿失败和训练失败。同尺寸画面通过 `--ImageReader.single_camera 1` 共用内参，Worker 默认使用穷举匹配以在无词袋文件时完成闭环配准，可通过环境变量切回顺序匹配；取舍见[决策 0008](decisions/0008-pose-and-brush-training-defaults.md)。[COLMAP CLI](https://colmap.github.io/cli.html) · [匹配方式](https://colmap.github.io/tutorial.html)
- Splatfacto 的 CUDA 路线提供 Nerfstudio 评估和 Gaussian 导出。Brush 提供另一条可复现的 GPU 训练路径。[Splatfacto](https://docs.nerf.studio/nerfology/methods/splat.html) · [ns-eval](https://docs.nerf.studio/reference/cli/ns_eval.html) · [Brush](https://github.com/ArthurBrussee/brush)
- 单文件 SOG、独立查看器和 Streamed SOG 的交付形态不同。当前两档完整资产可以离线打开；大场景的分块、网络耗时和手机内存应另做对照。[SplatTransform](https://github.com/playcanvas/splat-transform) · [SuperSplat Viewer](https://github.com/playcanvas/supersplat-viewer)
- Mobile-GS 把三阶球谐蒸馏为一阶，结合无排序渲染和量化，在 Snapdragon 8 Gen 3 上报告 116 FPS。流畅档据此只保留一阶球谐，但没有做蒸馏，画质损失需用留出视角测量。[arXiv 2603.11531](https://arxiv.org/abs/2603.11531)
- Speedy-Splat 通过稀疏像素和稀疏基元研究速度与画质的折衷。固定手机、相机路径、像素分辨率和球谐设置后，才能把帧时变化归因到预算策略。[CVPR 2025 论文](https://openaccess.thecvf.com/content/CVPR2025/papers/Hanson_Speedy-Splat_Fast_3D_Gaussian_Splatting_with_Sparse_Pixels_and_Sparse_CVPR_2025_paper.pdf)

## 引导拍摄的依据

商业方案中，Apple Object Capture 依赖 ARKit 位姿与 LiDAR 显示拍摄表盘，RealityScan 用实时点云着色和自动拍照提示覆盖。Zhang 等人的手机物体采集方法用旋转矢量相对起拍姿态的视线方向划分经纬网格，按面积加权统计覆盖，并以加速度和角速度的平滑阈值门控拍摄，报告了用更少图片得到更高 PSNR 的结果。本仓库在 Android 上采用同类的姿态覆盖与稳定门控，再用帧间纹理跟踪代替 AR 位姿估计相邻视角重叠，未引入 ARCore。阈值来自上述文献和常见环拍间隔（每 10°–15° 一张），尚未用实体手机和留出视角验证；比较引导拍摄与自由拍摄需在同一主体上固定训练器、步数和测试视角。[Object Capture](https://developer.apple.com/documentation/realitykit/realitykit-object-capture/) · [RealityScan](https://www.realityscan.com/) · [arXiv:2604.19216](https://arxiv.org/abs/2604.19216)
