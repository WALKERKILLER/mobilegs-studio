# Cap COLMAP threads to cgroup quota and enable GPU bundle adjustment

## Status

Accepted

Class: architecture

## Context and Problem Statement

Cloud GPU workers commonly run inside containers whose cgroup CPU quota (for example 14 vCPUs) is far smaller than the host core count (128 cores). COLMAP's default `--Mapper.num_threads -1` (and matching/extraction thread pools) queries host concurrency, spawning hundreds of threads under a 14-vCPU quota and causing heavy context-switch and lock contention, while COLMAP's default `--Mapper.ba_use_gpu 0` leaves a 24 GiB GPU idle during incremental bundle adjustment. On a 120-view phone capture on an RTX 4090 container, unoptimized `colmap mapper` took 673.1 s while Brush training took 45.9 s and SOG packaging took 12.8 s, making SfM 92 % of total reconstruction time.

## Decision Drivers

Pose estimation on containerized GPU workers must stay bounded to the container's usable CPU quota and utilize GPU bundle adjustment when COLMAP and CUDA support it, without degrading 360-degree view registration or reprojection accuracy and without breaking CPU-only or older COLMAP installations.

## Considered Options

- Keep COLMAP defaults (`num_threads=-1`, `ba_use_gpu=0`) and let operators tune flags manually.
- Cap COLMAP and OpenMP/BLAS threads to the container cgroup quota (`effective_cpus()` with `MGS_THREADS` override), keep `incremental` (`colmap mapper`) as the default, auto-enable `--Mapper.ba_use_gpu 1` when CUDA GPU and flag support are present (`MGS_BA_GPU=auto|1|0`) plus `--Mapper.ba_global_ignore_redundant_points3D 1`, and expose COLMAP 4.2+ `global_mapper` as opt-in via `MGS_MAPPER=global`.
- Switch the default mapper from `colmap mapper` (incremental) to `colmap global_mapper` (built-in GLOMAP).

## Decision Outcome

`worker/pipeline.py` detects effective CPU concurrency from `MGS_THREADS`, `os.sched_getaffinity`, cgroup v2 hierarchy (`/proc/self/cgroup` walking to `/sys/fs/cgroup`), and cgroup v1 quota/period, then passes the resulting thread count to `feature_extractor`, `*_matcher`, `mapper` / `global_mapper`, and OpenMP/BLAS environment variables (`OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS`). Incremental `colmap mapper` remains the default, with `--Mapper.ba_use_gpu 1` auto-enabled under `MGS_BA_GPU=auto` when `nvidia-smi` reports a CUDA GPU and `colmap mapper --help` advertises the option, and `--Mapper.ba_global_ignore_redundant_points3D 1` enabled whenever supported. Explicit `MGS_BA_GPU=1` raises `ValueError` when the installed COLMAP build lacks the GPU BA flag, `MGS_BA_GPU=0` explicitly passes `0`, and `MGS_MAPPER=global` opts into COLMAP 4.2+ `global_mapper`.

## Pros and Cons of the Options

Capping threads to the cgroup quota and enabling GPU BA plus redundant 3D point pruning cuts 120-view `colmap mapper` wall time from 673.1 s to 154.0 s (4.37× speedup) on the same 230 MB `cameras.db` while keeping all 120/120 views registered, 61,776 vs 61,812 points, 9.65 vs 9.64 mean track length, and 0.726 px vs 0.713 px mean reprojection error. Switching the default to `colmap global_mapper` is slightly faster (141.8 s, 4.75× speedup, 0.710 px), but requires COLMAP 4.2+, warns when fewer than 50 % of cameras carry focal-length priors (common for extracted video frames), and registered fewer off-height views on the `car` capture in [0011](0011-wide-baseline-sift-retry.md); keeping `incremental` as default and offering `MGS_MAPPER=global` as opt-in captures nearly all of the speedup with lower registration risk. Leaving COLMAP defaults untouched wastes over eight minutes per 120-view scene on multi-tenant GPU containers.

## Links

[Pose and Brush training defaults](0008-pose-and-brush-training-defaults.md) · [Wide-baseline SIFT retry](0011-wide-baseline-sift-retry.md) · [Worker pipeline](../../worker/pipeline.py) · [Development guide](../development.md) · [COLMAP CLI](https://colmap.github.io/cli.html)

## Empirical Evidence

All trials share the identical 230 MB `cameras.db` from a 120-view phone capture (1.09 M keypoints, 7,000 matched pairs, 3.22 M matches) on a containerized NVIDIA GeForce RTX 4090 (24 GiB VRAM, 14-vCPU cgroup v2 quota on a 128-core host) with COLMAP 4.2.1 CUDA.

| Configuration | Mapper Time (s) | Speedup | Registered | 3D Points | Track Len | Reproj (px) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline (`num_threads=-1`, `ba_use_gpu=0`) | 673.1 | 1.00× | 120/120 | 61,812 | 9.64 | 0.713 |
| Default (`threads=14`, `ba_use_gpu=1`, `ba_global_ignore_redundant_points3D=1`) | 154.0 | 4.37× | 120/120 | 61,776 | 9.65 | 0.726 |
| Opt-in `MGS_MAPPER=global` (`global_mapper`, `threads=14`, GPU positioning + GPU BA) | 141.8 | 4.75× | 120/120 | 60,004 | 9.73 | 0.710 |
