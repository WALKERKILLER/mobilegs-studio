"""Score registration and Brush training on views away from the capture path.

Follows the Nerfbusters protocol: one video trains, a second video of the same scene from
other heights and angles is only evaluated. Poses come from the training video alone and
the evaluation frames are registered against that frozen map, as the Worker does for
holdouts; `--joint` maps both videos together, as the Worker maps one upload, and
`--coverage` measures what training on part of the evaluation path adds. Brush picks every N-th image by name for evaluation, so files are renamed to put exactly
the evaluation frames on those slots.
"""

import argparse
import json
import math
import shutil
import time
from pathlib import Path

import numpy as np
from PIL import Image

from experiments.brush_ablation import count_model_images, run_brush_eval
from worker.pipeline import extract_frames, run, save_view, scene_geometry, select

FEATURES = {
    "sift": ("SIFT", "SIFT_BRUTEFORCE"),
    "sift-lightglue": ("SIFT", "SIFT_LIGHTGLUE"),
    "aliked": ("ALIKED_N16ROT", "ALIKED_LIGHTGLUE"),
}
# COLMAP's wide-baseline SIFT settings (CPU only): affine-adapted regions, domain-size
# pooling and matching guided by the verified two-view geometry.
WIDE = ["--SiftExtraction.estimate_affine_shape", "1",
        "--SiftExtraction.domain_size_pooling", "1"]

# Brush keeps growing splats until --growth-stop-iter (default 15000), so a run shorter
# than that ends while new splats are still unoptimized.
TRIALS = {
    "s5k": {"steps": 5000},
    "s5k_stop50": {"steps": 5000, "growth_stop_iter": 2500},
    "s15k": {"steps": 15000},
    "s15k_stop50": {"steps": 15000, "growth_stop_iter": 7500},
    "s15k_stop70": {"steps": 15000, "growth_stop_iter": 10500},
    "s30k_stop50": {"steps": 30000, "growth_stop_iter": 15000},
}


def frames(video, target, budget, method):
    candidates = target.parent / f"{target.name}-candidates"
    shutil.rmtree(candidates, ignore_errors=True)
    extract_frames(video, candidates, budget)
    return select(sorted(candidates.iterdir()), budget, method)


def images_in(model):
    names = []
    lines = (model / "images.txt").read_text().splitlines()
    rows = [line for line in lines if line and not line.startswith("#")]
    for row in rows[::2]:
        names.append(row.split()[-1])
    return names


def to_text(model, target):
    target.mkdir(parents=True, exist_ok=True)
    run("colmap", "model_converter", "--input_path", model, "--output_path", target,
        "--output_type", "TXT")
    return target


def poses(train_video, eval_video, root, *, budget, eval_budget, features, matcher, mapper,
          wide=False, joint=False):
    """Map the training frames, then register the evaluation frames against that map.

    With [joint] both videos are mapped together, as one capture with a second pass at
    another height would be.
    """
    started = time.monotonic()
    images = root / "images"
    images.mkdir(parents=True)
    for i, path in enumerate(frames(train_video, root / "train", budget, "diverse")):
        save_view(path, images / f"t{i:04}.jpg")
    for i, path in enumerate(frames(eval_video, root / "eval", eval_budget, "uniform")):
        save_view(path, images / f"e{i:04}.jpg")
    train = sorted(p.name for p in images.glob("t*.jpg"))
    held = sorted(p.name for p in images.glob("e*.jpg"))
    (root / "train.txt").write_text("\n".join(train) + "\n")

    extract, match = FEATURES[features]
    db = root / "cameras.db"
    run("colmap", "feature_extractor", "--database_path", db, "--image_path", images,
        "--ImageReader.camera_model", "SIMPLE_RADIAL", "--ImageReader.single_camera", "1",
        "--FeatureExtraction.type", extract, *(WIDE + ["--FeatureExtraction.use_gpu", "0"]
                                                 if wide else []))
    guided = ["--FeatureMatching.guided_matching", "1"] if wide else []
    if matcher == "exhaustive":
        run("colmap", "exhaustive_matcher", "--database_path", db,
            "--FeatureMatching.type", match, *guided)
    else:
        # The Worker's sequential pairs within the training video; every evaluation frame
        # is still matched to every training frame so only the map itself differs.
        pairs = set()
        for i in range(len(train)):
            for step in [*range(1, 11), *(2**k for k in range(4, 12))]:
                if i + step < len(train):
                    pairs.add((train[i], train[i + step]))
        pairs |= {(e, t) for e in held for t in train}
        (root / "pairs.txt").write_text("".join(f"{a} {b}\n" for a, b in sorted(pairs)))
        run("colmap", "matches_importer", "--database_path", db, "--match_list_path",
            root / "pairs.txt", "--match_type", "pairs", "--FeatureMatching.type", match, *guided)
    matched = time.monotonic()

    sparse = root / "sparse"
    sparse.mkdir()
    scope = [] if joint else ["--Mapper.image_list_path", root / "train.txt"]
    if mapper == "global":
        run("colmap", "global_mapper", "--database_path", db, "--image_path", images,
            "--output_path", sparse,
            *([] if joint else ["--GlobalMapper.image_list_path", root / "train.txt"]))
    else:
        run("colmap", "mapper", "--database_path", db, "--image_path", images,
            "--output_path", sparse, *scope)
    models = list(sparse.glob("*/images.bin"))
    if not models:
        raise RuntimeError("COLMAP produced no sparse model")
    model = max(models, key=count_model_images).parent
    registered = count_model_images(model / "images.bin")
    mapped = time.monotonic()

    combined = root / "joint"
    if joint:
        shutil.copytree(model, combined)
    else:
        combined.mkdir()
        run("colmap", "image_registrator", "--database_path", db, "--input_path", model,
            "--output_path", combined)
    names = images_in(to_text(combined, root / "joint-text"))
    _, sectors, error = scene_geometry(to_text(model, root / "train-text"))
    return model, combined, {
        "features": features,
        "wide": wide,
        "joint": joint,
        "matcher": matcher,
        "mapper": mapper,
        "train_frames": len(train),
        "train_registered": sum(n.startswith("t") for n in names) if joint else registered,
        "sparse_models": len(models),
        "eval_frames": len(held),
        "eval_registered": sum(n.startswith("e") for n in names),
        "reprojection_error_px": round(error, 4) if error is not None else None,
        "orbit_sectors": sectors,
        "match_s": round(matched - started, 1),
        "map_s": round(mapped - matched, 1),
    }


def interleave(dataset, add=None):
    """Rename an undistorted dataset so Brush's every-N-th split is exactly the eval frames.

    With [add] set, only every other evaluation frame is scored; the rest are dropped
    (False) or trained on as views from the evaluation path (True).
    """
    text = to_text(dataset / "sparse", dataset / "sparse-text")
    for item in (dataset / "sparse").iterdir():
        item.unlink()
    lines = (text / "images.txt").read_text().splitlines()
    rows = [line for line in lines if line and not line.startswith("#")]
    pairs = list(zip(rows[::2], rows[1::2]))
    train = sorted((p for p in pairs if p[0].split()[-1].startswith("t")), key=lambda p: p[0].split()[-1])
    held = sorted((p for p in pairs if p[0].split()[-1].startswith("e")), key=lambda p: p[0].split()[-1])
    if add is not None:
        extra = []
        for header, points in held[0::2]:
            fields = header.split()
            source = dataset / "images" / fields[-1]
            if add:
                fields[-1] = "a" + fields[-1][1:]
                source.rename(dataset / "images" / fields[-1])
                extra.append((" ".join(fields), points))
            else:
                source.unlink()
        train, held = sorted(train + extra, key=lambda p: p[0].split()[-1]), held[1::2]
    if not train or not held:
        raise RuntimeError("Need registered training and evaluation frames")
    every = math.ceil(len(train) / len(held)) + 1
    full, rest = divmod(len(train), every - 1)
    count = full + (rest > 0)
    picked = [held[round(i * (len(held) - 1) / max(count - 1, 1))] for i in range(count)]
    order = []
    for j, view in enumerate(picked):
        order.append(view)
        order.extend(train[j * (every - 1):(j + 1) * (every - 1)])
    out = []
    for position, (header, points) in enumerate(order):
        fields = header.split()
        name = f"{position:05}_{fields[-1]}"
        (dataset / "images" / fields[-1]).rename(dataset / "images" / name)
        out += [" ".join(fields[:-1] + [name]), points]
    for view in held:
        if view not in picked:
            (dataset / "images" / view[0].split()[-1]).unlink()
    (text / "images.txt").write_text("\n".join(out) + "\n")
    for item in text.iterdir():
        shutil.move(item, dataset / "sparse" / item.name)
    text.rmdir()
    return every, count


def _blur(x, sigma=1.5):
    radius = int(3 * sigma)
    k = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2)
    k /= k.sum()
    x = np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 0, x)
    return np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 1, x)


def covisible(dataset, radius=0.06):
    """Masks of each evaluation frame's region the training video observed.

    Evaluation frames are registered against points triangulated from training frames
    only, so every keypoint with a 3D point lies on surface the training video saw. A
    disc around each keypoint approximates Nerfbusters' visibility masks.
    """
    sizes = {}
    for row in (Path(dataset) / "sparse" / "cameras.txt").read_text().splitlines():
        if row and not row.startswith("#"):
            fields = row.split()
            sizes[fields[0]] = (int(fields[2]), int(fields[3]))
    rows = [r for r in (Path(dataset) / "sparse" / "images.txt").read_text().splitlines()
            if r and not r.startswith("#")]
    masks = {}
    for header, points in zip(rows[::2], rows[1::2]):
        fields = header.split()
        name = fields[-1].rsplit(".", 1)[0]
        if "_e" not in name:
            continue
        width, height = sizes[fields[-2]]
        values = points.split()
        seen = [(float(values[i]), float(values[i + 1]))
                for i in range(0, len(values), 3) if values[i + 2] != "-1"]
        mask = np.zeros((height, width), bool)
        r = int(radius * width)
        yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
        disc = xx * xx + yy * yy <= r * r
        for x, y in seen:
            x0, y0 = int(x) - r, int(y) - r
            xs, ys = slice(max(x0, 0), min(x0 + 2 * r + 1, width)), slice(max(y0, 0), min(y0 + 2 * r + 1, height))
            mask[ys, xs] |= disc[ys.start - y0:ys.stop - y0, xs.start - x0:xs.stop - x0]
        masks[name.split("_", 1)[1]] = mask
    return masks


def _model(dataset):
    cams = {}
    for row in (Path(dataset) / "sparse" / "cameras.txt").read_text().splitlines():
        if row and not row.startswith("#"):
            f = row.split()
            cams[f[0]] = (int(f[2]), int(f[3]), *map(float, f[4:8]))  # PINHOLE w h fx fy cx cy
    rows = [r for r in (Path(dataset) / "sparse" / "images.txt").read_text().splitlines()
            if r and not r.startswith("#")]
    views = {}
    for header, points in zip(rows[::2], rows[1::2]):
        f = header.split()
        qw, qx, qy, qz, tx, ty, tz = map(float, f[1:8])
        rot = np.array([
            [1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
            [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
            [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)],
        ])
        v = points.split()
        uv = np.array([[float(v[i]), float(v[i + 1])] for i in range(0, len(v), 3)
                       if v[i + 2] != "-1"]).reshape(-1, 2)
        ids = [int(v[i + 2]) for i in range(0, len(v), 3) if v[i + 2] != "-1"]
        views[f[-1].rsplit(".", 1)[0]] = (rot, np.array([tx, ty, tz]), cams[f[-2]], uv, ids)
    xyz = {}
    for row in (Path(dataset) / "sparse" / "points3D.txt").read_text().splitlines():
        if row and not row.startswith("#"):
            f = row.split()
            xyz[int(f[0])] = np.array(list(map(float, f[1:4])))
    return views, xyz


def frustum(dataset, grid=24):
    """Masks of each evaluation frame's pixels inside at least one training camera's view.

    Depth comes from the frame's registered keypoints, interpolated to every pixel by the
    nearest keypoint; each pixel is back-projected and tested against all training
    frusta, approximating Nerfbusters' visibility masks without a reference model.
    """
    views, xyz = _model(dataset)
    train = [v for n, v in views.items() if "_e" not in n]
    masks = {}
    for name, (rot, tvec, cam, uv, ids) in views.items():
        if "_e" not in name or len(ids) < 8:
            continue
        w, h, fx, fy, cx, cy = cam
        world = np.stack([xyz[i] for i in ids])
        depth = (world @ rot.T + tvec)[:, 2]
        gx, gy = np.meshgrid(np.linspace(0, w - 1, w // grid), np.linspace(0, h - 1, h // grid))
        pix = np.stack([gx.ravel(), gy.ravel()], 1)
        nearest = np.argmin(((pix[:, None] - uv[None]) ** 2).sum(-1), 1)
        z = depth[nearest]
        cam_pts = np.stack([(pix[:, 0] - cx) / fx * z, (pix[:, 1] - cy) / fy * z, z], 1)
        pts = (cam_pts - tvec) @ rot
        seen = np.zeros(len(pts), bool)
        for r2, t2, c2, _, _ in train:
            w2, h2, fx2, fy2, cx2, cy2 = c2
            q = pts @ r2.T + t2
            u = fx2 * q[:, 0] / q[:, 2] + cx2
            v = fy2 * q[:, 1] / q[:, 2] + cy2
            seen |= (q[:, 2] > 0) & (u >= 0) & (u < w2) & (v >= 0) & (v < h2)
        small = Image.fromarray(seen.reshape(gx.shape).astype(np.uint8) * 255)
        masks[name.split("_", 1)[1]] = np.asarray(small.resize((int(w), int(h)), Image.NEAREST)) > 127
    return masks


def score(renders, truth, masks=None, only=None):
    """Mean PSNR and SSIM of Brush's saved eval renders, optionally inside visibility masks.

    [masks] maps an evaluation frame name to a boolean array from `covisible`; [only]
    restricts scoring to those evaluation frame names.
    """
    rows = []
    for render in sorted(Path(renders).glob("*.png")):
        name = render.stem.split("_", 1)[1]
        if only is not None and name not in only:
            continue
        a = np.asarray(Image.open(render).convert("RGB"), dtype=np.float64) / 255
        b = Image.open(Path(truth) / f"{render.stem}.jpg").convert("RGB")
        b = np.asarray(b.resize((a.shape[1], a.shape[0]), Image.BICUBIC), dtype=np.float64) / 255
        keep = np.ones(a.shape[:2], bool)
        if masks is not None:
            mask = Image.fromarray(masks[name]).resize((a.shape[1], a.shape[0]), Image.NEAREST)
            keep = np.asarray(mask)
            if keep.mean() < 0.05:
                continue
        mse = ((a - b) ** 2)[keep].mean()
        ga, gb = a.mean(axis=2), b.mean(axis=2)
        ma, mb = _blur(ga), _blur(gb)
        va, vb = _blur(ga * ga) - ma * ma, _blur(gb * gb) - mb * mb
        cov = _blur(ga * gb) - ma * mb
        c1, c2 = 0.01**2, 0.03**2
        ssim = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))
        rows.append((10 * np.log10(1 / max(mse, 1e-10)), ssim[keep].mean(), keep.mean()))
    if not rows:
        return None
    psnr, ssim, cover = (float(np.mean(c)) for c in zip(*rows))
    return {"psnr": round(psnr, 3), "ssim": round(ssim, 4), "visible": round(cover, 3), "views": len(rows)}


def coverage(root, trial="s5k", max_resolution=1200):
    """Score the same evaluation-path frames with and without training on the frames between them.

    Both arms share one joint model, its poses and the scored frames; the added arm trains
    on every other evaluation frame as well, standing in for views from a second height.
    Masks come from each arm's training cameras, and each arm is also scored inside the
    other arm's mask.
    """
    arms = {}
    for name, add in (("cov-base", False), ("cov-add", True)):
        dataset = root / f"{name}-dataset"
        if not (dataset / "split.json").is_file():
            shutil.rmtree(dataset, ignore_errors=True)
            run("colmap", "image_undistorter", "--image_path", root / "images", "--input_path",
                root / "joint", "--output_path", dataset, "--output_type", "COLMAP")
            every, scored = interleave(dataset, add=add)
            (dataset / "split.json").write_text(json.dumps({"every": every, "scored": scored}))
        every = json.loads((dataset / "split.json").read_text())["every"]
        out = root / name
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        result = run_brush_eval(
            dataset, out, eval_split_every=every, max_resolution=max_resolution,
            max_splats=500000, opac_loss_weight=None, refine_every=None, save_eval=True,
            eval_every=TRIALS[trial]["steps"], **TRIALS[trial])
        renders = out / f"eval_{TRIALS[trial]['steps']}"
        arms[name] = (dataset, renders, result, frustum(dataset))
    common = set.intersection(*(
        {p.stem.split("_", 1)[1] for p in renders.glob("*.png")} for _, renders, _, _ in arms.values()))
    report = {"trial": trial, "scored": len(common),
              "added": sum(1 for p in (root / "cov-add-dataset" / "images").glob("*_a*"))}
    for name, (dataset, renders, result, _) in arms.items():
        report[name] = {
            "train_views": len(list((dataset / "images").glob("*.jpg"))) - result["eval_views"],
            "splats": result["splats"], "train_s": result["train_s"],
            "full": score(renders, dataset / "images", only=common),
            "base_mask": score(renders, dataset / "images", arms["cov-base"][3], only=common),
            "add_mask": score(renders, dataset / "images", arms["cov-add"][3], only=common),
        }
    (root / "coverage.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("train_video", type=Path)
    parser.add_argument("eval_video", type=Path)
    parser.add_argument("workdir", type=Path)
    parser.add_argument("--budget", type=int, default=80)
    parser.add_argument("--eval-budget", type=int, default=30)
    parser.add_argument("--features", choices=FEATURES, default="sift")
    parser.add_argument("--matcher", choices=("exhaustive", "sequential"), default="exhaustive")
    parser.add_argument("--mapper", choices=("incremental", "global"), default="incremental")
    parser.add_argument("--wide", action="store_true", help="wide-baseline SIFT settings")
    parser.add_argument("--joint", action="store_true", help="map both videos together")
    parser.add_argument("--trials", default="", help="comma-separated TRIALS keys; empty = poses only")
    parser.add_argument("--max-resolution", type=int, default=1200)
    parser.add_argument("--coverage", action="store_true",
                        help="compare training with and without half of the evaluation path")
    args = parser.parse_args()

    root = args.workdir.resolve()
    trials = [t for t in args.trials.split(",") if t]
    # Re-running on an existing workdir reuses its poses and dataset and adds trials.
    if not (root / "poses.json").is_file():
        root.mkdir(parents=True)
        _, _, report = poses(
            args.train_video.resolve(), args.eval_video.resolve(), root, budget=args.budget,
            eval_budget=args.eval_budget, features=args.features, matcher=args.matcher,
            mapper=args.mapper, wide=args.wide, joint=args.joint)
        (root / "poses.json").write_text(json.dumps(report, indent=2))
        print(json.dumps(report))
    if args.coverage:
        coverage(root, max_resolution=args.max_resolution)
    if not trials:
        return
    dataset = root / "dataset"
    if not (dataset / "split.json").is_file():
        shutil.rmtree(dataset, ignore_errors=True)
        run("colmap", "image_undistorter", "--image_path", root / "images", "--input_path",
            root / "joint", "--output_path", dataset, "--output_type", "COLMAP")
        every, scored = interleave(dataset)
        (dataset / "split.json").write_text(json.dumps({"every": every, "scored": scored}))
    split = json.loads((dataset / "split.json").read_text())
    every, scored = split["every"], split["scored"]
    results_path = root / "trials.json"
    results = json.loads(results_path.read_text()) if results_path.is_file() else {}
    for name in trials:
        trial = root / name
        if name in results:
            continue
        shutil.rmtree(trial, ignore_errors=True)
        trial.mkdir()
        results[name] = run_brush_eval(
            dataset, trial, eval_split_every=every, max_resolution=args.max_resolution,
            max_splats=500000, opac_loss_weight=None, refine_every=None, save_eval=True,
            eval_every=TRIALS[name]["steps"], **TRIALS[name])
        results[name]["offpath_views"] = scored
        renders = trial / f"eval_{TRIALS[name]['steps']}"
        results[name]["full"] = score(renders, dataset / "images")
        results[name]["covisible"] = score(renders, dataset / "images", covisible(dataset))
        results[name]["frustum"] = score(renders, dataset / "images", frustum(dataset))
        print(name, json.dumps({k: results[name][k] for k in ("psnr", "ssim", "splats", "train_s")}))
        results_path.write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
