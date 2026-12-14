# Retry pose estimation with wide-baseline SIFT

## Status

Accepted

Class: feature

## Context and Problem Statement

Guided capture asks people to add views from above the subject ([0010](0010-dome-coverage-and-fixed-optics.md)). Standard SIFT with exhaustive matching ([0008](0008-pose-and-brush-training-defaults.md)) registers nearly every frame of a single orbit, but views from another height look at the same surfaces under strong perspective change and often stay unregistered, so the extra effort leaves the top of the scene empty and the job reports fewer cameras than were selected.

## Decision Drivers

More of the selected views must reach the sparse model without a new learned-feature runtime on the Worker. Pose accuracy must stay within the sub-pixel to roughly one pixel range the training stage tolerates. A capture that already registers fully should not pay extra pose time.

## Considered Options

- Retry once with COLMAP's wide-baseline SIFT (affine-adapted regions, domain-size pooling, geometry-guided matching) when the largest model holds under 95 % of the selected views, and keep the model that registers more.
- Always extract wide-baseline SIFT.
- Global mapping (GLOMAP in COLMAP 4) instead of incremental mapping.
- Sequential matching with loop pairs instead of exhaustive matching.
- Learned features (ALIKED with LightGlue) through COLMAP's ONNX runtime.

## Decision Outcome

`register_views` in [pipeline.py](../../worker/pipeline.py) solves poses with standard SIFT and, under `MGS_WIDE_SIFT=auto` (default), solves them again in a separate database with wide-baseline SIFT when fewer than 95 % of the selected views register, keeping whichever largest model registers more views. `MGS_WIDE_SIFT=1` always uses wide-baseline SIFT and `0` never does. Held-out views reuse the chosen extractor, and `metrics.json` records `wide_sift`.

## Pros and Cons of the Options

Off-trajectory registration on Nerfbusters captures (method in [Research](../research.md#离轨视角评估)) shows views from a second video at a different height reaching the joint model in 141 of 270 cases with standard SIFT and 228 of 270 with wide-baseline SIFT on nine scenes; training frames stayed fully registered, one of the 228 frames jumped off its neighbours' path, and the mean reprojection error rose from 0.79 px to 1.11 px. Run directly on the 110 joint frames, `register_views` raised art from 88 to 110 (254 s for both passes) and table from 90 to 98 (177 s). Training on half of the off-height frames as well raised PSNR on the other half by 5.6 dB on average over seven scenes ([Research](../research.md#补拍另一高度的视角)), so registering those views is worth the pose time. Wide-baseline extraction runs on the CPU, so pose time ranges from 0.9× to 3.3× the standard run and always paying it would slow every capture that already registers; the retry pays it only when views drop out. Against the frozen training map, sequential matching and global mapping registered no more off-height views than exhaustive incremental mapping except one extra flowers frame for sequential matching, and global mapping kept only 5 of 23 car views, so the matcher or mapper is not the bottleneck. ALIKED with LightGlue aborted in COLMAP 4.2.0's ONNX CUDA provider on this node and its CPU path took more than two minutes for six pairs, so learned features stay out until the runtime is fixed.

## Links

[COLMAP feature extraction options](https://colmap.github.io/cli.html) · [Domain-size pooling, Dong and Soatto, CVPR 2015](https://openaccess.thecvf.com/content_cvpr_2015/html/Dong_Domain-Size_Pooling_in_2015_CVPR_paper.html) · [Nerfbusters, Warburg et al., ICCV 2023](https://ethanweber.me/nerfbusters/) · [Research](../research.md) · [Off-path runner](../../experiments/offpath.py)

## Empirical Evidence

Each capture has a training video and an evaluation video taken along a different path. 80 diverse training frames and 30 evenly spaced evaluation frames are mapped together with exhaustive matching and incremental mapping, as the Worker does; "frozen" registers the evaluation frames to a map of the training frames only. COLMAP 4.2.0 with CUDA on an RTX 4060 Laptop GPU; pose time covers extraction, matching and mapping.

| Scene | Frozen | Joint | Joint, wide-baseline | Reproj px (joint → wide) | Pose s (joint → wide) |
| --- | ---: | ---: | ---: | ---: | ---: |
| aloe | 26/30 | 29/30 | 30/30 | 0.71 → 1.09 | 228 → 752 |
| art | 6/30 | 8/30 | 30/30 | 0.96 → 1.23 | 147 → 197 |
| car | 23/30 | 30/30 | 30/30 | 0.89 → 1.08 | 186 → 375 |
| century | 3/30 | 13/30 | 30/30 | 0.63 → 1.11 | 174 → 150 |
| flowers | 2/30 | 3/30 | 12/30 | 0.77 → 1.09 | 82 → 136 |
| garbage | 10/30 | 25/30 | 30/30 | 0.75 → 1.12 | 204 → 328 |
| picnic | 0/30 | 1/30 | 23/30 | 0.65 → 0.93 | 111 → 146 |
| pipe | 16/30 | 22/30 | 25/30 | 0.80 → 1.13 | 109 → 297 |
| table | 8/30 | 10/30 | 18/30 | 0.97 → 1.19 | 125 → 124 |
| Total | 94/270 | 141/270 | 228/270 | 0.79 → 1.11 | 1,366 → 2,505 |
