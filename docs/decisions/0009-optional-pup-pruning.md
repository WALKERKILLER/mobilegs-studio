# Optional PUP-3DGS post-training pruning

## Status

Accepted

Class: architecture

## Context and Problem Statement

Brush at 15,000 steps produces 150k–370k splats per phone orbit ([0008](0008-pose-and-brush-training-defaults.md)). Every splat costs phone bandwidth, SOG encoding time and rendering time, and low-sensitivity splats are a suspected source of floaters. PUP-3DGS prunes a trained model by per-Gaussian Fisher sensitivity and fine-tunes the survivors; its paper reports keeping 10–20 % of splats with comparable image quality. Its code is Inria non-commercial software that targets CUDA 11.8 and PyTorch 2.4, which do not support the worker's Blackwell (sm_120) GPU.

## Decision Drivers

The worker must keep running on nodes without a CUDA PyTorch stack, must not ship non-commercial source inside this repository, and must not add a stage that the API, console and app would need to learn about.

## Considered Options

- Do not prune; rely on Brush's own densification limits and splat-transform's adaptive decimation for the mobile tier.
- Call an external PUP-3DGS checkout after Brush when the scene asks for it, with the paper's one-round setting (80 % Fisher pruning, 5,000 fine-tuning steps).
- Enable the same external call for every scene on a node through a worker environment switch.
- Vendor or port PUP's Fisher computation into the worker.
- Use Speedy-Splat instead, which prunes during training and therefore replaces Brush rather than following it.

## Decision Outcome

Pruning is a per-scene choice: the app's reconstruction settings send `prune`, the API stores it with the scene and passes it to the worker as a run parameter. When it is set, after Brush exports `scene.ply` the worker runs `prune_finetune.py` from the checkout in `MGS_PUP_DIR` with the interpreter in `MGS_PUP_PYTHON`. The worker presents the Brush PLY as PUP's `iteration_30000` start point and the undistorted COLMAP dataset as `sparse/0`, prunes `MGS_PUP_PERCENT` (default `0.8`) at step 30,001, fine-tunes to 35,000, and replaces `scene.ply` before packaging. Pruning runs inside the existing `training` stage and is recorded under `pruning` in `metrics.json`. Scenes default to no pruning; `/v1/health` reports `pruning` so an administrator can see which nodes can honour it, and a pruning run on a node without a runnable checkout fails in the training stage. The node's PUP environment is built separately (CUDA 12.8 compiler, PyTorch 2.7.1 cu128, PUP submodules compiled for sm_120).

## Pros and Cons of the Options

Not pruning keeps the worker simple but leaves every low-value splat in the payload. A node-wide switch would charge every scene the extra fine-tuning time (576 s for 153,198 → 30,640 splats on the water-dispenser orbit, roughly doubling a 15,000-step Brush run on the laptop GPU), while the per-scene choice lets the person capturing trade turnaround for a lighter phone model. The external call keeps the licence boundary at a process boundary, keeps the default worker free of CUDA dependencies, and reuses PUP's own tested code path; it costs a separate environment and a fixed fine-tuning time, and PUP's training renderer is the Inria rasterizer rather than Brush's, so the fine-tuned colours come from a different renderer. Vendoring would put non-commercial code inside the repository and would need porting to sm_120 kernels we would then own. Speedy-Splat would require replacing the Brush trainer and its live snapshot previews. Quality and floater effects on phone captures are not yet measured here; the first comparison should use the water-dispenser orbit and the holdout protocol in [0008](0008-pose-and-brush-training-defaults.md).

## Links

[PUP 3D-GS repository](https://github.com/j-alex-hanson/gaussian-splatting-pup/tree/e971ea4802908c69eab7e8601bb1eddd2e443754) · [PUP 3D-GS paper (CVPR 2025)](https://arxiv.org/abs/2406.10219) · [Gaussian-Splatting licence](https://github.com/j-alex-hanson/gaussian-splatting-pup/blob/e971ea4802908c69eab7e8601bb1eddd2e443754/LICENSE.md) · [Speedy-Splat](https://github.com/j-alex-hanson/speedy-splat) · [Worker pipeline](../../worker/pipeline.py) · [Development](../development.md)
