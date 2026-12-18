<a id="readme-top"></a>

<div align="right">
<a href="README.md">English</a> | <strong>简体中文</strong>
</div>

<div align="center">

<img src="mobile/branding/mobilegs-icon.svg" alt="" width="88" height="88" />

<h1>MobileGS Studio</h1>

<p><strong>用手机拍一圈，在自己的 GPU 上重建，把三维场景带回手机离线查看</strong><br />
<sub>移动端 3D Gaussian Splatting：从引导环拍到可以在掌心测量的场景</sub></p>

<p>
<a href="https://github.com/WALKERKILLER/mobilegs-studio/stargazers"><img height="22" src="https://m3-markdown-badges.vercel.app/stars/3/3/WALKERKILLER/mobilegs-studio" alt="GitHub stars" /></a>
&nbsp;
<a href="https://flutter.dev"><img height="22" src="https://ziadoua.github.io/m3-Markdown-Badges/badges/Flutter/flutter1.svg" alt="Flutter" /></a>
&nbsp;
<a href="https://www.python.org"><img height="22" src="https://ziadoua.github.io/m3-Markdown-Badges/badges/Python/python1.svg" alt="Python" /></a>
&nbsp;
<a href="https://developer.android.com"><img height="22" src="https://ziadoua.github.io/m3-Markdown-Badges/badges/Android/android1.svg" alt="Android" /></a>
&nbsp;
<a href="LICENSE"><img height="22" src="https://ziadoua.github.io/m3-Markdown-Badges/badges/LicenceMIT/licencemit1.svg" alt="MIT 许可证" /></a>
&nbsp;
<a href="https://github.com/WALKERKILLER/mobilegs-studio/actions/workflows/ci.yml"><img height="22" src="https://github.com/WALKERKILLER/mobilegs-studio/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
</p>

<p>
<img src="docs/images/capture.webp" alt="引导拍摄：覆盖表盘、跟踪纹理和质量读数" width="31%" />
&nbsp;
<img src="docs/images/live.webp" alt="实时重建：已定位的相机环绕正在训练的 Gaussian" width="31%" />
&nbsp;
<img src="docs/images/viewer-tools.webp" alt="查看器：测量路径、标注和选区盒" width="31%" />
</p>
<p><sub>绕着物体走，表盘逐格点亮 · 训练过程实时流入三维预览 · 在成品场景里测量、标注和框选</sub></p>

<br />

</div>

> **注意**：仅凭照片无法得到真实尺度，校准一段已知长度之前，距离以场景单位显示。拍摄截图来自 Android 模拟器的合成相机和虚拟传感器，所以画面上提示光线不均。

## MobileGS Studio 是什么

由手机应用、轻量控制服务和任意数量的 GPU Worker 组成，把绕物体走一圈变成 3D Gaussian Splatting 场景。手机不参与训练，只负责拍摄、跟踪任务，并把结果留在本地离线查看。

- **引导拍摄**：应用内相机默认以 1080p、60 fps 慢速录像，读取手机姿态，并在帧间跟踪纹理。表盘分低位、平视、高位、陡俯四圈，某个角度拍到清晰、稳定的画面后对应刻度点亮。达到 20 个视角、平视一圈覆盖 80% 且没有超过 30° 的空缺、高位覆盖一半，即满足重建标准，之后提示补陡俯和低位。照片模式下走到新角度会自动拍摄，也可以从相册导入视频或照片。
- **实时重建**：Worker 运行 COLMAP 和 Brush 时，手机依次展示入选帧、带缩略图归位的相机、稀疏点云，以及逐步清晰的训练快照。
- **查看与测量**：场景在离线 PlayCanvas 查看器中打开，持续卡顿时自动换用减量模型。轻点模型表面即可测量折线长度，用一段已知长度校准尺寸，放置标注，框出空间盒导出盒内或盒外的 Gaussian，或分享带标注的截图。
- **运维中台**：支持直连 Worker 或通过 SSH 一键部署并托管远端 Linux GPU 节点（自动准备运行环境并建立本地加密回环隧道）、实时监控显存与负载、直接在 Web 上传素材发起重建，并在线查看 3D 实时预览、成品查看器与指标。素材和队列在 API 重启后保留；Worker 重启打断的任务会明确失败，可以重试。
- **研究入口**：选帧消融实验和可导出 JSON 的查看器渲染测评，见[研究路线与实测](docs/research.md)。

<p align="center">
<img src="docs/images/library.webp" alt="场景库，一个场景正在训练" width="31%" />
&nbsp;
<img src="docs/images/new-scene.webp" alt="新建场景：拍摄、选择照片或视频" width="31%" />
</p>
<p align="center"><img src="docs/images/admin.webp" alt="运维中台总览：算力集群显存与负载、实时重建队列与近期场景产物" width="94%" /></p>

## 工作方式

```mermaid
flowchart LR
  Phone[Flutter 手机端] -->|素材、场景、实时预览| API[FastAPI 控制面]
  Console[算力控制台] -->|节点与任务| API
  API -->|带凭据的重建| Worker[GPU Worker]
  Worker --> SfM[COLMAP 位姿]
  SfM --> Train[Brush 或 Splatfacto]
  Train --> Assets[PLY、SOG、离线查看器]
  Assets --> API
```

模块边界、调度与恢复、实时预览协议见[系统架构](docs/architecture.md)。

## 快速开始

| 部分 | 依赖 |
| --- | --- |
| API、控制台、手机端 | Python 3.12、Node 24 或更高版本、Flutter 3.50.1 与 Android SDK |
| GPU Worker | `PATH` 中的 FFmpeg、COLMAP、Brush 0.3.0；Splatfacto 基线另需 Nerfstudio |

在仓库根目录安装锁定的依赖：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt pytest
npm ci --prefix admin && npm ci --prefix worker
(cd mobile && flutter pub get --enforce-lockfile)
```

然后在各自的终端启动，凭据从密钥管理器注入：

1. `make worker` 在 9000 端口提供 GPU Worker，读取 `MGS_WORKER_KEY`。
2. `make api` 在 8000 端口提供控制面，读取 `MGS_ADMIN_KEY` 和 `MGS_CLIENT_KEY`。
3. `make admin` 打开控制台。添加 Worker 地址和凭据，然后测试连接。
4. 执行 `adb reverse tcp:8000 tcp:8000`，再运行 `(cd mobile && flutter run)`。在应用里用客户端凭据连接 `http://127.0.0.1:8000`。

远程 Worker、数据目录、训练步数和拍摄建议见[开发指南](docs/development.md)。

## 目录结构

```text
mobile/        Flutter 客户端：引导拍摄、实时预览、场景库、查看器界面
admin/         React 与 shadcn/ui 算力控制台
server/        FastAPI 控制面：场景、持久队列、资产、公开分享、选区导出
worker/        GPU Worker：选帧、COLMAP、训练、查看器导出、空间工具
shared/        API 与 Worker 共用的协议常量和存储工具
experiments/   固定素材上的选帧消融
tests/         API 与 Worker 生命周期测试
docs/          架构、开发、研究、规格与决策
```

## 开发

`make check` 依次运行仓库门控、Python 测试、控制台构建和 Flutter 分析与测试。功能分支合入 `dev`，再由晋级 PR 把 `dev` 推进到 `main` 并构建 Android 安装包。提交 PR 前请阅读[分支策略](docs/branches.md)、[测试政策](docs/testing.md)和[贡献指南](CONTRIBUTING.md)。

## 致谢

* [COLMAP](https://colmap.github.io/) 求解相机位姿，[Brush](https://github.com/ArthurBrussee/brush) 与 [Nerfstudio Splatfacto](https://docs.nerf.studio/nerfology/methods/splat.html) 负责训练
* [PlayCanvas SuperSplat 查看器与 SplatTransform](https://github.com/playcanvas/splat-transform) 提供离线查看器和资产转换
* [Apple Object Capture](https://developer.apple.com/documentation/realitykit/realitykit-object-capture/)、[RealityScan](https://www.realityscan.com/) 以及 Zhang 等人的 [An Object-Centered Data Acquisition Method for 3D Gaussian Splatting using Mobile Phones](https://arxiv.org/abs/2604.19216)，为引导拍摄提供了参照；[KIRI Engine 拍摄指南](https://www.kiriengine.app/blog/how-to-capture-3d-gaussian-splats-kiri-engine)为低位、平视、俯视三个高度的慢速录像提供了参照
* Pierre Moulon 拍摄的 [Sceaux Castle](https://github.com/openMVG/ImageDataset_SceauxCastle)，即截图中的公开素材
* [shadcn/ui](https://ui.shadcn.com/)、[m3-Markdown-Badges](https://github.com/ziadOUA/m3-Markdown-Badges) 与 [RepoSeed](https://github.com/EricSanchezok/repo-seed)

以 [MIT 许可证](LICENSE)发布。

<p align="right">(<a href="#readme-top">回到顶部</a>)</p>
