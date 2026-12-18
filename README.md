<a id="readme-top"></a>

<div align="right">
<strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
</div>

<div align="center">

<img src="mobile/branding/mobilegs-icon.svg" alt="" width="88" height="88" />

<h1>MobileGS Studio</h1>

<p><strong>Capture on a phone, reconstruct on your own GPU, explore the scene offline</strong><br />
<sub>Mobile 3D Gaussian Splatting, from a guided orbit to a scene you can measure in your hand</sub></p>

<p>
<a href="https://github.com/WALKERKILLER/mobilegs-studio/stargazers"><img height="22" src="https://m3-markdown-badges.vercel.app/stars/3/3/WALKERKILLER/mobilegs-studio" alt="GitHub stars" /></a>
&nbsp;
<a href="https://flutter.dev"><img height="22" src="https://ziadoua.github.io/m3-Markdown-Badges/badges/Flutter/flutter1.svg" alt="Flutter" /></a>
&nbsp;
<a href="https://www.python.org"><img height="22" src="https://ziadoua.github.io/m3-Markdown-Badges/badges/Python/python1.svg" alt="Python" /></a>
&nbsp;
<a href="https://developer.android.com"><img height="22" src="https://ziadoua.github.io/m3-Markdown-Badges/badges/Android/android1.svg" alt="Android" /></a>
&nbsp;
<a href="LICENSE"><img height="22" src="https://ziadoua.github.io/m3-Markdown-Badges/badges/LicenceMIT/licencemit1.svg" alt="MIT licence" /></a>
&nbsp;
<a href="https://github.com/WALKERKILLER/mobilegs-studio/actions/workflows/ci.yml"><img height="22" src="https://github.com/WALKERKILLER/mobilegs-studio/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
</p>

<p>
<img src="docs/images/capture.webp" alt="Guided capture with a coverage dial, tracked texture and quality readouts" width="31%" />
&nbsp;
<img src="docs/images/live.webp" alt="Live reconstruction with solved cameras around the training Gaussians" width="31%" />
&nbsp;
<img src="docs/images/viewer-tools.webp" alt="Viewer with a measured path, a pinned note and a crop box" width="31%" />
</p>
<p><sub>A dial fills as you circle the subject · Training streams into a live 3D preview · Measure, annotate and crop the finished scene</sub></p>

<br />

</div>

> **Things to note**: Photos alone carry no metric scale, so distances read in scene units until you calibrate one known length. The capture screenshot comes from the Android emulator's synthetic camera and virtual sensors, which is why it warns about lighting.

## What is MobileGS Studio

A phone app, a small control server and any number of GPU workers that turn a walk around an object into a 3D Gaussian Splatting scene. The phone never trains; it captures, follows the job and keeps the result for offline viewing.

- **Guided capture**: the in-app camera records a slow 1080p, 60 fps video by default, reads the phone's attitude and tracks texture between frames. A dial maps viewing directions on four orbits: low, eye level, high and steep. Each tick lights up once that angle has a sharp, steady view. The capture meets the bar at 20 views, 80% of the eye-level orbit with no gap wider than 30°, and half of the high orbit; the app then suggests the steep and low orbits. Photo mode takes new angles by itself, and you can also import a video or photos.
- **Live reconstruction**: while the worker runs COLMAP and Brush, the phone shows the selected frames, the solved cameras settling into place with their own thumbnails, the sparse cloud, and training snapshots as they sharpen.
- **Viewer tools**: scenes open in an offline PlayCanvas viewer that drops to a lighter asset when frames stutter. Tap the surface to measure a path, calibrate it with one known length, pin notes, box a region to export the Gaussians inside or outside it, or share a snapshot with the overlay.
- **Ops console**: onboard direct or remote SSH Linux GPU servers (with one-click environment bootstrap and API-managed loopback tunnels), inspect live GPU utilization, upload captures directly from the browser, watch 3D live previews, and open finished HD/Lite viewers and metrics. Uploads and the queue survive an API restart; a run cut off by a worker restart fails cleanly and can be retried.
- **Research hooks**: frame-selection ablations and an in-viewer render benchmark that exports JSON, described in [research and measurements](docs/research.md).

<p align="center">
<img src="docs/images/library.webp" alt="Scene library with a job in training" width="31%" />
&nbsp;
<img src="docs/images/new-scene.webp" alt="New scene: capture, photos or video" width="31%" />
</p>
<p align="center"><img src="docs/images/admin.webp" alt="Operations console overview showing GPU cluster telemetry, live reconstruction queue and recent 3D scenes" width="94%" /></p>

## How it works

```mermaid
flowchart LR
  Phone[Flutter app] -->|media, scenes, live preview| API[FastAPI control plane]
  Console[Compute console] -->|nodes and jobs| API
  API -->|authenticated runs| Worker[GPU worker]
  Worker --> SfM[COLMAP poses]
  SfM --> Train[Brush or Splatfacto]
  Train --> Assets[PLY, SOG, offline viewers]
  Assets --> API
```

Module boundaries, scheduling, recovery and the live preview protocol are in the [architecture](docs/architecture.md).

## Getting started

| Part | Needs |
| --- | --- |
| API, console, phone | Python 3.12, Node 24 or later, Flutter 3.50.1 with the Android SDK |
| GPU worker | FFmpeg, COLMAP and Brush 0.3.0 on `PATH`; Nerfstudio for the Splatfacto baseline |

Install the locked dependencies from the repository root:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt pytest
npm ci --prefix admin && npm ci --prefix worker
(cd mobile && flutter pub get --enforce-lockfile)
```

Then start each part in its own terminal, with credentials injected from your secret manager:

1. `make worker` serves the GPU worker on port 9000 and reads `MGS_WORKER_KEY`.
2. `make api` serves the control plane on port 8000 and reads `MGS_ADMIN_KEY` and `MGS_CLIENT_KEY`.
3. `make admin` opens the console. Add the worker's origin and key, then test the connection.
4. `adb reverse tcp:8000 tcp:8000`, then `(cd mobile && flutter run)`. Connect the app to `http://127.0.0.1:8000` with the client key.

The [development guide](docs/development.md) covers remote workers, data directories, training steps and capture advice.

## Directory structure

```text
mobile/        Flutter client: guided capture, live preview, library, viewer chrome
admin/         React and shadcn/ui compute console
server/        FastAPI control plane: scenes, durable queue, assets, sharing, crop export
worker/        GPU worker: frame selection, COLMAP, training, viewer export, scene tools
shared/        Protocol constants and storage helpers shared by API and worker
experiments/   Frame-selection ablations on fixed captures
tests/         API and worker lifecycle tests
docs/          Architecture, development, research, specs and decisions
```

## Development

`make check` runs the repository gates, the Python tests, the console build and the Flutter analysis and tests. Feature branches merge into `dev`; a promotion PR moves `dev` to `main` and builds the Android package. Read the [branch policy](docs/branches.md), the [testing policy](docs/testing.md) and [contributing](CONTRIBUTING.md) before opening a PR.

## Acknowledgements

* [COLMAP](https://colmap.github.io/) for camera poses, [Brush](https://github.com/ArthurBrussee/brush) and [Nerfstudio Splatfacto](https://docs.nerf.studio/nerfology/methods/splat.html) for training
* [PlayCanvas SuperSplat viewer and SplatTransform](https://github.com/playcanvas/splat-transform) for the offline viewer and asset conversion
* [Apple Object Capture](https://developer.apple.com/documentation/realitykit/realitykit-object-capture/), [RealityScan](https://www.realityscan.com/) and Zhang et al., [An Object-Centered Data Acquisition Method for 3D Gaussian Splatting using Mobile Phones](https://arxiv.org/abs/2604.19216), which shaped the guided capture, and [KIRI Engine's capture guide](https://www.kiriengine.app/blog/how-to-capture-3d-gaussian-splats-kiri-engine), which shaped its slow video over low, level and overhead orbits
* [Sceaux Castle](https://github.com/openMVG/ImageDataset_SceauxCastle) by Pierre Moulon, the public capture in the screenshots
* [shadcn/ui](https://ui.shadcn.com/), [m3-Markdown-Badges](https://github.com/ziadOUA/m3-Markdown-Badges) and [RepoSeed](https://github.com/EricSanchezok/repo-seed)

Released under the [MIT licence](LICENSE).

<p align="right">(<a href="#readme-top">back to top</a>)</p>
