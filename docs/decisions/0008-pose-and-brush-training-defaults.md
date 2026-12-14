# Pose estimation and Brush training defaults

## Status

Accepted

Class: architecture

## Context and Problem Statement

Single-camera phone video orbits suffered from fragmented COLMAP sparse models and missing loop closure under sequential matching without shared intrinsics, while 5,000 Brush training steps stopped well short of Brush's 15,000-iteration densification horizon. Using Brush's built-in holdout evaluation (`--eval-split-every 8`), the worker defaults must balance 360-degree completeness, reconstruction quality, splat payload size, and turnaround time on an 8 GiB laptop GPU.

## Decision Drivers

Complete 360-degree camera registration must succeed reliably without requiring external COLMAP vocabulary trees. Default training settings must deliver strong holdout PSNR and SSIM within an interactive budget while keeping exported PLY and SOG sizes practical for mobile viewers and leaving all parameters overridable via environment variables for experiments.

## Considered Options

- Keep per-image camera intrinsics, sequential matching, and 5,000 training steps.
- Share single-camera intrinsics, use exhaustive matching, keep 5,000 training steps, and keep Brush's 1,200 px resolution cap, 500,000 max splats, `1e-9` opacity loss weight, and 200-step refinement interval.
- The same pose changes with 15,000 default training steps.
- Raise training steps to 30,000 and/or resolution to 1,600 px and increase opacity regularization or per-frame refinement frequency by default.
- Cap the video view budget at two views per second of footage to avoid redundant frames from short clips.

## Decision Outcome

Share `SIMPLE_RADIAL` intrinsics (`--ImageReader.single_camera 1`) whenever saved views have identical dimensions, use COLMAP `exhaustive_matcher` by default (`MGS_MATCHER` override), keep the requested video view budget (frames are decoded without upscaling low-resolution clips), and keep `MGS_STEPS` at `5000` (scenes that ask for pruning train longer, see [0009](0009-optional-pup-pruning.md)) while retaining `MGS_MAX_RESOLUTION=1200`, `MGS_MAX_SPLATS=500000`, and Brush's default `opac_loss_weight` (`1e-9`) and `refine_every` (`200`), all configurable via environment variables.

## Pros and Cons of the Options

Sharing intrinsics and running exhaustive matching eliminates model fragmentation and closes the orbit loop (42/80 registered in 2 models -> 80/80 in 1 unified model) at an acceptable CPU matching cost (468.6 s vs 105.3 s on 80 frames). Raising steps from 5,000 to 15,000 adds +1.41 dB PSNR and +0.0282 SSIM in 375.5 s while staying below the 500,000 splat cap (374,043 splats), but holdout views lie on the capture path: on the water-dispenser orbit the 15,000-step model grew from 46,062 to 153,198 splats and, rendered from aligned viewpoints off the capture path, showed visibly more floaters and smears than the 5,000-step model, so the higher holdout PSNR did not translate into a better scene on the phone. Training for 30,000 steps adds +0.48 dB PSNR at 2.16x the runtime (811.5 s), raising `--max-resolution` to 1,600 at 15,000 steps slightly lowers PSNR (24.57 vs 24.77) at 1.51x runtime (567.5 s), and stronger opacity weights (`1e-8` to `1e-5`) monotonically reduce holdout PSNR and collapse splats at `1e-5`. The two-views-per-second cap never bound on the chair clip (89 > 80) and, on a 26.6 s water-dispenser orbit, cut 117 views to 52 and lost 2.3 dB against the previous pipeline, so it was rejected; `select` already skips near-duplicate frames. Exhaustive matching costs more CPU time as views grow (678 s vs 125 s sequential on 117 views); a CUDA COLMAP 4.2.1 build on the RTX 5060 runs the same exhaustive pose stage in 111 s with all 117 views registered in one model (0.908 px reprojection error), so GPU nodes keep exhaustive matching without the time penalty; `MGS_MATCHER=sequential` remains available when the orbit is short and registers fully. More splats also raise packaging cost: CPU SOG encoding with splat-transform 3.13.1 is superlinear in splat count (46,062 splats: 148 s SOG + 56 s viewer; 153,198 splats: 2,257 s + 454 s), while the same 153,198-splat packaging on the RTX 5060 WebGPU adapter takes about 10 s in total at 43-48 dB render PSNR against the source PLY (CPU: 46-50 dB). Nodes that train more steps, such as pruned scenes, should therefore set `MGS_SPLAT_GPU`.

## Links

[Architecture](../architecture.md) · [Research](../research.md) · [Worker pipeline](../../worker/pipeline.py) · [Brush ablation runner](../../experiments/brush_ablation.py) · [Brush v0.3.0](https://github.com/ArthurBrussee/brush/releases/tag/v0.3.0) · [COLMAP CLI](https://colmap.github.io/cli.html)

## Empirical Evidence

All measurements use the 44.78 s 4K 60 fps chair orbit capture (`budget=80`, `method=diverse`, `--eval-split-every 8`) on an NVIDIA GeForce RTX 5060 Laptop GPU (8 GiB VRAM) with Brush v0.3.0 and COLMAP 3.12.6.

| Trial | single_camera | matcher | Registered | Sparse Models | Cameras | Reproj (px) | Pose (s) | Train (s) | Splats | PSNR | SSIM |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| pose_baseline | False | sequential | 42/80 | 2 | 42 | 1.0042 | 105.34 | 111.36 | 24781 | 24.89 | 0.8459 |
| pose_single_cam | True | sequential | 42/80 | 2 | 1 | 1.0245 | 103.46 | 85.58 | 24792 | 25.13 | 0.8474 |
| pose_exhaustive | True | exhaustive | 80/80 | 1 | 1 | 1.0141 | 468.56 | 90.02 | 44622 | 23.36 | 0.8484 |

All training parameter runs share the identical 80/80 `pose_exhaustive` dataset (70 training views, 10 held-out eval views):

| Trial | Steps | Max Res | Max Splats | Opac Weight | Refine Every | Train (s) | Splats | PLY (MiB) | PSNR | SSIM |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| pose_exhaustive | 5000 | 1200 | 500000 | default (1e-9) | default (200) | 90.02 | 44622 | 10.04 | 23.36 | 0.8484 |
| res_1600 | 5000 | 1600 | 500000 | default (1e-9) | default (200) | 143.89 | 43324 | 9.75 | 23.45 | 0.8589 |
| refine_frames | 5000 | 1200 | 500000 | default (1e-9) | 80 | 150.98 | 388909 | 87.53 | 23.61 | 0.8643 |
| opac_1e-8 | 5000 | 1200 | 500000 | 1e-08 | default (200) | 89.32 | 44200 | 9.95 | 23.28 | 0.8469 |
| opac_1e-7 | 5000 | 1200 | 500000 | 1e-07 | default (200) | 91.63 | 40564 | 9.13 | 23.14 | 0.8442 |
| opac_1e-5 | 5000 | 1200 | 500000 | 1e-05 | default (200) | 79.93 | 8937 | 2.01 | 20.73 | 0.7874 |
| steps_15000 | 15000 | 1200 | 500000 | default (1e-9) | default (200) | 375.48 | 374043 | 84.19 | 24.77 | 0.8765 |
| combined_15k | 15000 | 1600 | 500000 | default (1e-9) | default (200) | 567.47 | 378065 | 85.09 | 24.57 | 0.8767 |
| steps_30000 | 30000 | 1200 | 500000 | default (1e-9) | default (200) | 811.54 | 362279 | 81.54 | 25.25 | 0.8787 |

A second capture, a 26.59 s phone orbit of a water dispenser (`budget=120`, `method=diverse`, same GPU and holdout protocol), checks the video budget. `before` and both `fixed` rows train on the identical 117 selected views and 15 held-out views; `after` has 52 views and 7 held-out views, so its holdout views are also farther from the nearest training view, which is the effect being measured.

| Arm | Views | single_camera | matcher | Pose (s) | Steps | Train (s) | Splats | PSNR | SSIM |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| before | 117 | False | sequential | 124.69 | 5000 | 106.17 | 35958 | 29.90 | 0.9416 |
| after (2 views/s cap) | 52 | True | exhaustive | 172.62 | 15000 | 388.83 | 103119 | 27.60 | 0.9088 |
| fixed | 117 | True | exhaustive | 678.02 | 5000 | 131.82 | 46062 | 30.44 | 0.9455 |
| fixed | 117 | True | exhaustive | 678.02 | 15000 | 485.84 | 153198 | 32.57 | 0.9562 |
