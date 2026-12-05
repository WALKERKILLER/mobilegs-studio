"""Select views, solve camera poses, optimize Gaussians and publish viewer assets."""

import json
import os
import re
import shutil
import signal
import subprocess
import time
from contextvars import ContextVar
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import numpy as np
from PIL import Image, ImageOps

from shared.protocol import IMAGE_TYPES, MAX_BYTES, MAX_FILES, MIN_IMAGES, VIDEO_TYPES
from worker import preview

cancel_file = ContextVar("cancel_file", default=None)
LONG_EDGE = 1600


def splat_transform():
    """The PlayCanvas converter on PATH, else the copy locked in worker/package.json."""
    local = Path(__file__).parent / "node_modules/.bin/splat-transform"
    return shutil.which("splat-transform") or (str(local) if local.is_file() else None)


def check_cancel():
    marker = cancel_file.get()
    if marker and marker.exists():
        raise InterruptedError("任务已取消")


def run(*args, timeout=7200, cwd=None, watch=None):
    """Run a tool to completion; `watch` is polled about twice a second while it runs."""
    check_cancel()
    deadline = time.monotonic() + timeout
    with subprocess.Popen(
        list(map(str, args)),
        cwd=cwd,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            while process.poll() is None:
                check_cancel()
                if time.monotonic() >= deadline:
                    raise TimeoutError("重建步骤超时")
                if watch:
                    watch()
                try:
                    process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, args)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def unpack(source, target):
    with ZipFile(source) as archive:
        files = archive.infolist()
        if (
            not 1 <= len(files) <= MAX_FILES
            or sum(f.file_size for f in files) > MAX_BYTES
        ):
            raise ValueError("素材数量或大小超过限制")
        kinds = [Path(f.filename).suffix.lower() for f in files]
        if not (
            len(files) == 1
            and kinds[0] in VIDEO_TYPES
            or len(files) >= MIN_IMAGES
            and all(k in IMAGE_TYPES for k in kinds)
        ):
            raise ValueError("需要至少三张图片或一段视频")
        target.mkdir()
        for index, (item, kind) in enumerate(zip(files, kinds)):
            if item.compress_type != ZIP_STORED or item.is_dir():
                raise ValueError("无效素材包")
            with (
                archive.open(item) as src,
                (target / f"{index:04}{kind}").open("wb") as dst,
            ):
                shutil.copyfileobj(src, dst)
    return kinds[0] in VIDEO_TYPES


def check_resolution(frame):
    if frame.width * frame.height > 55_000_000:
        raise ValueError("图片分辨率过高")


def save_view(source, target):
    """Store an upright RGB JPEG whose long edge fits the training resolution."""
    with Image.open(source) as frame:
        check_resolution(frame)
        image = ImageOps.exif_transpose(frame).convert("RGB")
    image.thumbnail((LONG_EDGE, LONG_EDGE))
    image.save(target, quality=94)
    return image


def describe(path):
    with Image.open(path) as frame:
        check_resolution(frame)
        gray = np.array(ImageOps.grayscale(frame).resize((96, 72)), dtype=np.float32)
    center = gray[1:-1, 1:-1]
    lap = (
        gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:] - 4 * center
    )
    sharp = min(1.0, np.log1p(lap.var()) / 8)
    clipped = np.mean((gray < 10) | (gray > 245))
    return float(sharp - clipped), gray / 255


def select(paths, budget, method):
    # Temporal strata preserve the capture trajectory and bound comparisons to O(n).
    groups = np.array_split(np.arange(len(paths)), min(len(paths), budget))
    selected, previous = [], None
    for group in groups:
        if method == "uniform":
            selected.append(paths[int(group[len(group) // 2])])
            continue
        scored = []
        for i in group:
            quality, descriptor = describe(paths[i])
            difference = (
                float(np.mean(abs(descriptor - previous)))
                if previous is not None
                else 1.0
            )
            if (
                method in ("novel", "diverse")
                and difference < 0.012
                and previous is not None
            ):
                continue
            score = quality + (
                0.6 * min(difference * 4, 1.0) if method == "diverse" else 0.0
            )
            if method == "novel":
                score = difference
            scored.append((score, paths[i], descriptor))
        if scored:
            _, best, previous = max(scored, key=lambda entry: entry[0])
            selected.append(best)
    if len(selected) < 3:
        raise ValueError("有效视角不足，请环绕主体重新拍摄")
    return selected


def scene_geometry(text):
    points = [
        line.split(maxsplit=8)
        for line in (text / "points3D.txt").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    # Camera centers projected onto their best-fit orbital plane; sector zero is arbitrary.
    lines = [
        line
        for line in (text / "images.txt").read_text().splitlines()
        if not line.startswith("#")
    ]
    cameras = {}
    for line in (text / "cameras.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            key, _, _, height, focal, *_ = line.split()
            cameras[key] = np.degrees(2 * np.arctan(float(height) / (2 * float(focal))))
    poses = []
    for line in lines[::2]:
        if not line.strip():
            continue
        q = line.split()
        t = np.array(q[5:8], dtype=float)
        R = preview.rotation(*map(float, q[1:5]))
        poses.append((q[9], -R.T @ t, R[2], cameras[q[8]]))
    centers = [pose[1] for pose in poses]
    center = np.array(centers) - np.mean(centers, axis=0)
    _, _, axes = np.linalg.svd(center, full_matrices=False)
    plane = center @ axes[:2].T
    sectors = np.histogram(
        np.arctan2(plane[:, 1], plane[:, 0]), bins=8, range=(-np.pi, np.pi)
    )[0].tolist()
    _, eye, forward, fov = sorted(poses, key=lambda pose: pose[0])[len(poses) // 2]
    xyz = np.array([p[1:4] for p in points], dtype=float)
    depths = (xyz - eye) @ forward if len(points) else np.array([])
    visible = depths[depths > 0]
    distance = float(np.median(visible)) if len(visible) else 1.0
    # SuperSplat rotates the PLY entity by 180 degrees around Z on import.
    flip = np.array([-1, -1, 1])
    camera = {
        "position": (eye * flip).tolist(),
        "target": ((eye + forward * distance) * flip).tolist(),
        "fov": float(fov),
    }
    error = float(np.mean([float(p[7]) for p in points])) if points else None
    return camera, sectors, error


def extract_frames(clip, target, budget):
    """Decode about three candidates per budgeted view, evenly spaced over the clip."""
    duration = float(
        subprocess.check_output(
            [
                "ffprobe",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                "mov",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(clip),
            ],
            timeout=30,
        )
    )
    if not 0 < duration <= 600:
        raise ValueError("请上传十分钟以内的视频")
    target.mkdir()
    run(
        "ffmpeg",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-f",
        "mov",
        "-i",
        clip,
        "-an",
        "-vf",
        f"fps={min(12, 3 * budget / duration):.5f},scale={LONG_EDGE}:{LONG_EDGE}:force_original_aspect_ratio=decrease",
        "-frames:v",
        budget * 3,
        target / "%04d.jpg",
        timeout=300,
    )


def match_features(db, images, ordered):
    # Video frames keep capture order, so near and power-of-two neighbours cover an orbit with a
    # fraction of the exhaustive pairs. Photo order from a picker is arbitrary.
    run(
        "colmap",
        "feature_extractor",
        "--database_path",
        db,
        "--image_path",
        images,
        "--ImageReader.camera_model",
        "SIMPLE_RADIAL",
    )
    matcher = "sequential_matcher" if ordered else "exhaustive_matcher"
    run("colmap", matcher, "--database_path", db)


def package(root, camera, trainer):
    """Write the SOG, a full and a mobile viewer, and pin the scene tools into both viewers."""
    tool = splat_transform()
    ply = root / "scene.ply"
    run(tool, "-g", "cpu", ply, root / "scene.sog")
    run(tool, "-g", "cpu", root / "scene.sog", root / "viewer.html")
    # Phones are bandwidth-bound: first-order SH and error-weighted merging keep the silhouette
    # and base colour while cutting the per-splat payload.
    run(tool, ply, "-N", "-H", "1", "--decimate-adaptive", "35%", root / "lite.ply")
    run(tool, "-g", "cpu", root / "lite.ply", root / "lite.html")
    # Pin the standalone entry point so a converter upgrade cannot silently remove scene tools.
    entry = "createViewer({ container: document.body, settings, ...options });"
    tools = Path(__file__).with_name("viewer-tools.js").read_text()
    cameras = json.dumps([{"initial": camera}] if trainer == "brush" else [])
    for viewer in [root / "viewer.html", root / "lite.html"]:
        html = viewer.read_text()
        if html.count(entry) != 1:
            raise ValueError("不兼容的 SuperSplat 独立查看器")
        start = (
            "startSceneViewer(createViewer, await settings, options, "
            f"{cameras}, {json.dumps(root.name)}, {json.dumps(viewer.name)});"
        )
        viewer.write_text(html.replace(entry, tools + "\n" + start))


def reconstruct(root, stage, method="diverse", budget=80, holdouts=()):
    times = {}
    start = time.monotonic()

    def progress(name):
        times[name] = round(time.monotonic() - start, 2)
        stage(name)

    progress("selecting")
    raw = root / "raw"
    images = root / "images"
    images.mkdir()
    video = unpack(root / "input.zip", raw)
    if video:
        clip = next(raw.iterdir())
        raw = root / "candidates"
        extract_frames(clip, raw, budget)
    paths = sorted(raw.iterdir())
    views = select(paths, budget, method)
    saved = []
    for i, path in enumerate(views):
        image = save_view(path, images / f"{i:04}.jpg")
        saved.append(image)
        if i == len(views) // 2:
            cover = image.copy()
            cover.thumbnail((640, 480))
            cover.save(root / "cover.jpg")
    sheet = preview.contact_sheet(saved, root / "views.jpg")
    del saved
    preview.publish(root, candidates=len(paths), **sheet)
    progress("poses")
    db = root / "cameras.db"
    sparse = root / "sparse"
    sparse.mkdir()
    match_features(db, images, ordered=video)
    run(
        "colmap",
        "mapper",
        "--database_path",
        db,
        "--image_path",
        images,
        "--output_path",
        sparse,
    )
    models = list(sparse.glob("*/images.bin"))
    if not models:
        raise ValueError("无法配准相机，请提高相邻视角的重叠度")

    def count(model):
        with model.open("rb") as f:
            return int.from_bytes(f.read(8), "little")

    model = max(models, key=count)
    registered = count(model)
    if registered < 3:
        raise ValueError("配准相机不足三台")
    # Register held-out cameras against the frozen training map after bundle adjustment.
    input_model = model.parent
    if holdouts:
        if os.getenv("MGS_TRAINER") != "splatfacto":
            raise ValueError("留出视角评估需要 Splatfacto")
        for i, source in enumerate(holdouts):
            save_view(source, images / f"eval_{i:04}.jpg")
        match_features(db, images, ordered=False)
        fixed = root / "evaluation-map"
        fixed.mkdir()
        run(
            "colmap",
            "image_registrator",
            "--database_path",
            db,
            "--input_path",
            input_model,
            "--output_path",
            fixed,
        )
        input_model = fixed
    text = root / "geometry"
    text.mkdir()
    run(
        "colmap",
        "model_converter",
        "--input_path",
        model.parent,
        "--output_path",
        text,
        "--output_type",
        "TXT",
    )
    camera, sectors, error = scene_geometry(text)
    space, placed, xyz, rgb = preview.frame(text)
    preview.publish(
        root,
        registered=registered,
        cameras=placed,
        kind="sparse",
        **preview.sparse_cloud(space, xyz, rgb),
    )
    dataset = root / "dataset"
    dataset.mkdir()
    run(
        "colmap",
        "image_undistorter",
        "--image_path",
        images,
        "--input_path",
        input_model,
        "--output_path",
        dataset,
        "--output_type",
        "COLMAP",
    )
    progress("training")
    steps = int(os.getenv("MGS_STEPS", "5000"))
    trainer = os.getenv("MGS_TRAINER", "brush")
    quality = None
    if trainer == "splatfacto":
        if holdouts:
            exported_names = sorted(p.name for p in (dataset / "images").glob("*.jpg"))
            train_names = [n for n in exported_names if not n.startswith("eval_")]
            test_names = [n for n in exported_names if n.startswith("eval_")]
            if len(test_names) != len(holdouts):
                raise ValueError("固定留出视角未全部配准")
            for split, names in [
                ("train", train_names),
                ("test", test_names),
                ("val", test_names),
                ("validation", test_names),
            ]:
                (dataset / f"{split}_list.txt").write_text("\n".join(names) + "\n")
        run(
            "ns-train",
            "splatfacto",
            "--vis",
            "tensorboard",
            "--machine.seed",
            42,
            "--max-num-iterations",
            steps,
            "--output-dir",
            root / "training",
            "colmap",
            "--data",
            dataset,
            "--colmap-path",
            "sparse",
            "--downscale-factor",
            "1",
            cwd=root,
        )
        (config,) = (root / "training").rglob("config.yml")
        run(
            "ns-export",
            "gaussian-splat",
            "--load-config",
            config,
            "--output-dir",
            root / "export",
            cwd=root,
        )
        if holdouts:
            output = root / "evaluation.json"
            run("ns-eval", "--load-config", config, "--output-path", output, cwd=root)
            results = json.loads(output.read_text())["results"]
            quality = {name: float(results[name]) for name in ["psnr", "ssim", "lpips"]}
        (exported,) = (root / "export").glob("*.ply")
        exported.replace(root / "scene.ply")
    elif trainer == "brush":
        snapshots = root / "snapshots"
        snapshots.mkdir()
        # Eight evenly spaced snapshots that always include the final step.
        every = steps // next(d for d in range(8, 0, -1) if steps % d == 0)
        shown = 0

        def show():
            nonlocal shown
            found = sorted(
                (int(re.search(r"(\d+)", p.stem).group(1)), p)
                for p in snapshots.glob("snapshot_*.ply")
            )
            for step, path in found[:-1]:
                path.unlink()
            if not found or found[-1][0] <= shown:
                return
            step, path = found[-1]
            cloud = preview.splat_cloud(space, path)
            if cloud:
                shown = step
                preview.publish(root, kind="splats", step=step, steps=steps, **cloud)

        run(
            "brush_app",
            dataset,
            "--total-steps",
            steps,
            "--seed",
            42,
            "--max-splats",
            500000,
            "--max-resolution",
            1200,
            "--export-every",
            every,
            "--export-path",
            snapshots,
            "--export-name",
            "snapshot_{iter}.ply",
            cwd=root,
            watch=show,
        )
        show()
        (snapshots / f"snapshot_{steps}.ply").replace(root / "scene.ply")
        shutil.rmtree(snapshots)
    else:
        raise ValueError("无效的训练器")
    progress("packing")
    if trainer != "brush":
        cloud = preview.splat_cloud(space, root / "scene.ply")
        preview.publish(root, kind="splats", step=steps, steps=steps, **cloud)
    package(root, camera, trainer)
    times["complete"] = round(time.monotonic() - start, 2)
    (root / "metrics.json").write_text(
        json.dumps(
            dict(
                candidates=len(paths),
                selected=len(views),
                registered=registered,
                method=method,
                budget=budget,
                steps=steps,
                trainer=trainer,
                selected_indices=[paths.index(v) for v in views],
                reprojection_error_px=error,
                orbit_sectors=sectors,
                held_out_views=len(holdouts),
                quality=quality,
                seed=42,
                elapsed=times,
                ply_bytes=(root / "scene.ply").stat().st_size,
                sog_bytes=(root / "scene.sog").stat().st_size,
            )
        )
    )
