"""Select views, solve camera poses, optimize Gaussians and publish viewer assets."""

import functools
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

from shared.protocol import (
    IMAGE_TYPES,
    MAX_BYTES,
    MAX_FILES,
    MAX_VIDEO_SECONDS,
    MIN_IMAGES,
    VIDEO_TYPES,
)
from worker import preview

cancel_file = ContextVar("cancel_file", default=None)
LONG_EDGE = 1600
SHARPNESS_EDGE = 480
CANDIDATES_PER_VIEW = 5
MAX_CANDIDATE_FPS = 24
DEFAULT_STEPS = 5000


def same_dimensions(images):
    """Return True when saved views exist and share identical pixel dimensions."""
    sizes = set()
    for path in sorted(Path(images).glob("*.jpg")):
        with Image.open(path) as im:
            sizes.add(im.size)
            if len(sizes) > 1:
                return False
    return len(sizes) == 1


def ply_vertex_count(path):
    """Read the PLY vertex count from its header without loading splat payloads."""
    with Path(path).open("rb") as f:
        header = b""
        while not header.endswith(b"end_header\n"):
            line = f.readline()
            if not line:
                break
            header += line
    match = re.search(rb"element vertex (\d+)", header)
    return int(match.group(1)) if match else 0


def brush_options(steps, registered, export_every, snapshots):
    """Build Brush CLI arguments and record effective training overrides."""
    max_resolution = int(os.getenv("MGS_MAX_RESOLUTION", "1200"))
    max_splats = int(os.getenv("MGS_MAX_SPLATS", "500000"))
    opac_raw = (os.getenv("MGS_OPAC_LOSS_WEIGHT") or "").strip()
    opac_loss_weight = float(opac_raw) if opac_raw else None
    refine_raw = (os.getenv("MGS_REFINE_EVERY") or "").strip()
    if refine_raw.lower() == "auto":
        refine_every = max(50, registered)
    elif refine_raw:
        refine_every = int(refine_raw)
    else:
        refine_every = None
    args = [
        "--total-steps",
        steps,
        "--seed",
        42,
        "--max-splats",
        max_splats,
        "--max-resolution",
        max_resolution,
    ]
    if opac_loss_weight is not None:
        args.extend(["--opac-loss-weight", opac_loss_weight])
    if refine_every is not None:
        args.extend(["--refine-every", refine_every])
    args.extend(
        [
            "--export-every",
            export_every,
            "--export-path",
            snapshots,
            "--export-name",
            "snapshot_{iter}.ply",
        ]
    )
    config = {
        "steps": steps,
        "max_resolution": max_resolution,
        "max_splats": max_splats,
        "opac_loss_weight": opac_loss_weight,
        "refine_every": refine_every,
    }
    return args, config


def splat_transform():
    """The PlayCanvas converter on PATH, else the copy locked in worker/package.json."""
    local = Path(__file__).parent / "node_modules/.bin/splat-transform"
    return shutil.which("splat-transform") or (str(local) if local.is_file() else None)


def check_cancel():
    marker = cancel_file.get()
    if marker and marker.exists():
        raise InterruptedError("任务已取消")


def _cgroup_v2_candidates(
    cgroup_v2: Path | None,
    proc_cgroup: Path,
    cgroup_root: Path,
) -> list[Path]:
    if cgroup_v2 is not None:
        return [cgroup_v2]
    candidates: list[Path] = []
    try:
        for line in proc_cgroup.read_text(encoding="utf-8").splitlines():
            parts = line.split(":", 2)
            if len(parts) == 3 and parts[0] == "0" and parts[1] == "":
                rel = parts[2].strip().lstrip("/")
                cur = cgroup_root / rel if rel else cgroup_root
                while True:
                    candidates.append(cur / "cpu.max")
                    if cur == cgroup_root or cur.parent == cur:
                        break
                    cur = cur.parent
                break
    except OSError:
        pass
    root_max = cgroup_root / "cpu.max"
    if root_max not in candidates:
        candidates.append(root_max)
    return candidates


def effective_cpus(
    cgroup_v2: Path | None = None,
    cgroup_v1_quota: Path = Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us"),
    cgroup_v1_period: Path = Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us"),
    proc_cgroup: Path = Path("/proc/self/cgroup"),
    cgroup_root: Path = Path("/sys/fs/cgroup"),
) -> int:
    """Return usable CPU core count, respecting container cgroup quotas and MGS_THREADS."""
    raw = (os.getenv("MGS_THREADS") or "").strip()
    if raw:
        try:
            count = int(raw)
        except ValueError as exc:
            raise ValueError("无效的 MGS_THREADS 设置，必须为正整数") from exc
        if count <= 0:
            raise ValueError("无效的 MGS_THREADS 设置，必须为正整数")
        return count
    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 1
    v2_bounded = False
    for path in _cgroup_v2_candidates(cgroup_v2, proc_cgroup, cgroup_root):
        try:
            parts = path.read_text(encoding="utf-8").split()
            if len(parts) >= 2 and parts[0] != "max":
                quota, period = int(parts[0]), int(parts[1])
                if quota > 0 and period > 0:
                    cpus = min(cpus, max(1, quota // period))
                    v2_bounded = True
        except (OSError, ValueError):
            continue
    if v2_bounded:
        return max(1, cpus)
    try:
        quota = int(cgroup_v1_quota.read_text(encoding="utf-8").strip())
        period = int(cgroup_v1_period.read_text(encoding="utf-8").strip())
        if quota > 0 and period > 0:
            cpus = min(cpus, max(1, quota // period))
    except (OSError, ValueError):
        pass
    return max(1, cpus)


def thread_env(threads: int) -> dict[str, str]:
    """Build subprocess environment capping OpenMP/BLAS thread pools to container quota."""
    env = os.environ.copy()
    val = str(max(1, threads))
    env["OMP_NUM_THREADS"] = val
    env["OPENBLAS_NUM_THREADS"] = val
    env["MKL_NUM_THREADS"] = val
    return env


@functools.lru_cache(maxsize=16)
def colmap_command_flags(subcommand: str) -> frozenset[str]:
    """Return the set of --Section.option flags supported by `colmap <subcommand>`."""
    if not shutil.which("colmap"):
        return frozenset()
    try:
        proc = subprocess.run(
            ["colmap", subcommand, "--help"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    if proc.returncode != 0:
        return frozenset()
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return frozenset(re.findall(r"--[A-Za-z0-9_]+\.[A-Za-z0-9_]+", text))


@functools.lru_cache(maxsize=1)
def has_cuda_gpu() -> bool:
    """Return True when nvidia-smi reports at least one CUDA GPU."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return False
    try:
        proc = subprocess.run(
            [smi, "-L"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and "GPU " in (proc.stdout or "")


def mapper_options(threads: int) -> tuple[str, list[str]]:
    """Choose COLMAP mapper subcommand and hardware-tuned flags for SfM."""
    mapper = (os.getenv("MGS_MAPPER") or "incremental").strip().lower()
    if mapper not in ("incremental", "global"):
        raise ValueError("无效的 MGS_MAPPER 设置，请使用 incremental 或 global")
    ba_gpu = (os.getenv("MGS_BA_GPU") or "auto").strip().lower()
    if ba_gpu not in ("auto", "0", "1"):
        raise ValueError("无效的 MGS_BA_GPU 设置，请使用 auto、1 或 0")
    use_gpu = ba_gpu == "1" or (ba_gpu == "auto" and has_cuda_gpu())

    if mapper == "global":
        flags = colmap_command_flags("global_mapper")
        if not flags:
            raise ValueError("当前 COLMAP 版本不支持 global_mapper")
        if (
            ba_gpu == "1"
            and "--GlobalMapper.ba_ceres_use_gpu" not in flags
            and "--GlobalMapper.gp_use_gpu" not in flags
        ):
            raise ValueError("当前 COLMAP 的 global_mapper 不支持 GPU 光束平差")
        opts: list[str] = []
        if "--GlobalMapper.num_threads" in flags:
            opts.extend(["--GlobalMapper.num_threads", str(threads)])
        if "--GlobalMapper.gp_use_gpu" in flags:
            opts.extend(["--GlobalMapper.gp_use_gpu", "1" if use_gpu else "0"])
        if "--GlobalMapper.ba_ceres_use_gpu" in flags:
            opts.extend(["--GlobalMapper.ba_ceres_use_gpu", "1" if use_gpu else "0"])
        return "global_mapper", opts

    flags = colmap_command_flags("mapper")
    if ba_gpu == "1" and "--Mapper.ba_use_gpu" not in flags:
        raise ValueError("当前 COLMAP 版本不支持 --Mapper.ba_use_gpu")
    opts = ["--Mapper.num_threads", str(threads)]
    if "--Mapper.ba_use_gpu" in flags:
        opts.extend(["--Mapper.ba_use_gpu", "1" if use_gpu else "0"])
    if "--Mapper.ba_global_ignore_redundant_points3D" in flags:
        opts.extend(["--Mapper.ba_global_ignore_redundant_points3D", "1"])
    return "mapper", opts


def run(*args, timeout=7200, cwd=None, watch=None, env=None):
    """Run a tool to completion; `watch` is polled about twice a second while it runs."""
    check_cancel()
    deadline = time.monotonic() + timeout
    with subprocess.Popen(
        list(map(str, args)),
        cwd=cwd,
        env=env,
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
        image = ImageOps.grayscale(frame)

    # Keep exposure and inter-view differences on the same grid across aspect ratios.
    descriptor = np.asarray(image.resize((96, 72)), dtype=np.float32)
    clipped = np.mean((descriptor < 10) | (descriptor > 245))

    image.thumbnail((SHARPNESS_EDGE, SHARPNESS_EDGE))
    gray = np.asarray(image, dtype=np.float32)
    center = gray[1:-1, 1:-1]
    lap = (
        gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:] - 4 * center
    )
    sharp = min(1.0, np.log1p(lap.var()) / 8) if lap.size else 0.0
    return float(sharp - clipped), descriptor / 255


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
    """Sample candidates over the whole clip and return its duration in seconds.

    Keeps the full view budget regardless of clip length (decisions 0008, 0012).
    """
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                "mov",
                "-v",
                "error",
                "-select_streams",
                "V:0",
                "-show_entries",
                "stream=avg_frame_rate:format=duration",
                "-of",
                "json",
                str(clip),
            ],
            timeout=30,
        )
    )
    streams = probe.get("streams") or []
    if not streams:
        raise ValueError("素材中没有视频画面")
    duration = float(probe.get("format", {}).get("duration", 0))
    if not 0 < duration <= MAX_VIDEO_SECONDS:
        raise ValueError("请上传十分钟以内的视频")
    candidate_limit = CANDIDATES_PER_VIEW * budget
    fps = min(MAX_CANDIDATE_FPS, candidate_limit / duration)
    # Avoid repeating low-rate input frames; unknown rates ("0/0", "N/A", missing) stay uncapped.
    rate = streams[0].get("avg_frame_rate") or ""
    if "/" in rate:
        try:
            numerator, denominator = map(int, rate.split("/", 1))
        except ValueError:
            numerator = denominator = 0
        if numerator > 0 and denominator > 0:
            fps = min(fps, numerator / denominator)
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
        "-map",
        "0:V:0",
        "-an",
        "-vf",
        (
            f"fps={fps:.5f},"
            f"scale=min({LONG_EDGE}\\,iw):min({LONG_EDGE}\\,ih):force_original_aspect_ratio=decrease"
        ),
        "-q:v",
        2,
        "-frames:v",
        candidate_limit,
        target / "%04d.jpg",
        timeout=300,
    )
    return duration


# COLMAP's wide-baseline SIFT: affine-adapted regions and domain-size pooling (CPU only), then
# matching guided by the verified two-view geometry. Views from above or below an orbit
# register far more often, at up to 3.3x the pose time, so it runs only as a retry (decision 0011).
WIDE_SIFT = [
    "--SiftExtraction.estimate_affine_shape",
    "1",
    "--SiftExtraction.domain_size_pooling",
    "1",
    "--FeatureExtraction.use_gpu",
    "0",
]
# Retry with wide-baseline SIFT when the largest model holds fewer of the selected views.
WIDE_RETRY = 0.95


def match_features(
    db, images, *, single_camera=True, matcher="exhaustive", wide=False, threads=None
):
    if matcher not in ("exhaustive", "sequential"):
        raise ValueError("无效的匹配器")
    threads = effective_cpus() if threads is None else max(1, int(threads))
    # Sharing intrinsics across same-sized frames and matching all pairs avoids
    # loop-closure drift without requiring an external vocabulary tree.
    args = [
        "colmap",
        "feature_extractor",
        "--database_path",
        db,
        "--image_path",
        images,
        "--ImageReader.camera_model",
        "SIMPLE_RADIAL",
    ]
    if "--FeatureExtraction.num_threads" in colmap_command_flags("feature_extractor"):
        args.extend(["--FeatureExtraction.num_threads", str(threads)])
    if single_camera:
        args.extend(["--ImageReader.single_camera", "1"])
    if wide:
        args.extend(WIDE_SIFT)
    env = thread_env(threads)
    run(*args, env=env)
    matcher_cmd = f"{matcher}_matcher"
    matcher_args = ["colmap", matcher_cmd, "--database_path", db]
    if "--FeatureMatching.num_threads" in colmap_command_flags(matcher_cmd):
        matcher_args.extend(["--FeatureMatching.num_threads", str(threads)])
    if wide:
        matcher_args.extend(["--FeatureMatching.guided_matching", "1"])
    run(*matcher_args, env=env)


def model_size(model):
    """Registered image count from the header of a binary COLMAP images.bin."""
    with model.open("rb") as f:
        return int.from_bytes(f.read(8), "little")


def solve_poses(root, images, *, single_camera, matcher, wide):
    """Match and map the views into their own database; return it with every sparse model."""
    suffix = "-wide" if wide else ""
    db = root / f"cameras{suffix}.db"
    sparse = root / f"sparse{suffix}"
    sparse.mkdir()
    threads = effective_cpus()
    match_features(
        db, images, single_camera=single_camera, matcher=matcher, wide=wide, threads=threads
    )
    subcommand, opts = mapper_options(threads)
    run(
        "colmap",
        subcommand,
        "--database_path",
        db,
        "--image_path",
        images,
        *opts,
        "--output_path",
        sparse,
        env=thread_env(threads),
    )
    return db, list(sparse.glob("*/images.bin"))


def register_views(root, images, selected, *, single_camera, matcher):
    """Solve poses, retrying with wide-baseline SIFT under MGS_WIDE_SIFT=auto when views drop out."""
    mode = os.getenv("MGS_WIDE_SIFT", "auto")
    if mode not in ("auto", "0", "1"):
        raise ValueError("无效的宽基线 SIFT 设置")
    wide = mode == "1"
    db, models = solve_poses(root, images, single_camera=single_camera, matcher=matcher, wide=wide)
    registered = max(map(model_size, models), default=0)
    if mode == "auto" and registered < WIDE_RETRY * selected:
        retry = solve_poses(root, images, single_camera=single_camera, matcher=matcher, wide=True)
        if max(map(model_size, retry[1]), default=0) > registered:
            return *retry, True
    return db, models, wide


class PruningUnavailableError(ValueError):
    """Raised when a pruned run targets a worker without PUP-3DGS configured."""


def pup_tool():
    """Return the PUP-3DGS checkout and its CUDA Python when this node can prune."""
    repo = Path(os.getenv("MGS_PUP_DIR", ""))
    python = shutil.which(os.getenv("MGS_PUP_PYTHON", "python"))
    if os.getenv("MGS_PUP_DIR") and (repo / "prune_finetune.py").is_file() and python:
        return repo, python
    return None


# PUP's learning-rate schedule assumes it resumes a 30k-step Inria model. The paper fine-tunes
# 5k steps; on the water-dispenser orbit 1k steps looked the same and cut the stage from 576 s
# to 112 s.
PUP_START = 30000
PUP_FINETUNE = 1000
# Pruning needs a dense model to choose from: 80 % of a 5k-step model (46k splats) left dark
# shards, while 80 % of a 15k-step model (153k splats) removed the floaters.
PRUNED_SCENE_STEPS = 15000


def training_steps(prune):
    """Brush steps for a scene: short by default, longer when the scene will be pruned afterwards."""
    if prune:
        return int(os.getenv("MGS_PRUNE_STEPS", str(PRUNED_SCENE_STEPS)))
    return int(os.getenv("MGS_STEPS", str(DEFAULT_STEPS)))


def prune_with_pup(root, dataset):
    """Prune scene.ply by PUP-3DGS Fisher sensitivity, then fine-tune the survivors on the training views.

    PUP-3DGS (Hanson et al., CVPR 2025) is Inria non-commercial software, so the worker only calls
    its CLI from an external checkout and never vendors its code.
    """
    tool = pup_tool()
    if not tool:
        raise PruningUnavailableError("这个节点没有配置剪枝：需要 MGS_PUP_DIR 和 MGS_PUP_PYTHON")
    repo, python = tool
    percent = float(os.getenv("MGS_PUP_PERCENT", "0.8"))
    work = root / "pruning"
    # PUP reads the COLMAP model from sparse/0; the undistorted dataset keeps it in sparse/.
    scene = work / "scene"
    (scene / "sparse").mkdir(parents=True)
    (scene / "images").symlink_to(dataset / "images")
    shutil.copytree(dataset / "sparse", scene / "sparse" / "0")
    # PUP parses its starting iteration from the iteration_N folder name.
    start = work / "start" / "point_cloud" / f"iteration_{PUP_START}" / "point_cloud.ply"
    start.parent.mkdir(parents=True)
    shutil.copy(root / "scene.ply", start)
    end = PUP_START + PUP_FINETUNE
    model = work / "model"
    run(
        python,
        repo / "prune_finetune.py",
        "-s",
        scene,
        "-m",
        model,
        "--start_pointcloud",
        start,
        "--data_device",
        "cpu",
        "--prune_type",
        "fisher",
        "--prune_percent",
        percent,
        "--prune_iterations",
        PUP_START + 1,
        "--fisher_resolution",
        4,
        "--iterations",
        end,
        "--position_lr_max_steps",
        end,
        "--save_iterations",
        end,
        "--checkpoint_iterations",
        0,
        "--test_iterations",
        0,
        "--quiet",
        cwd=repo,
    )
    before = ply_vertex_count(root / "scene.ply")
    (model / "point_cloud" / f"iteration_{end}" / "point_cloud.ply").replace(root / "scene.ply")
    shutil.rmtree(work)
    return dict(method="pup", percent=percent, finetune_steps=PUP_FINETUNE, splats_before=before)


def package(root, camera, trainer):
    """Write the SOG, a full and a mobile viewer, and pin the scene tools into both viewers."""
    tool = splat_transform()
    # SOG encoding is superlinear in splat count on the CPU (153k splats: ~45 min vs ~10 s on a
    # GPU adapter), so nodes with WebGPU should set MGS_SPLAT_GPU to an index from --list-gpus.
    device = os.getenv("MGS_SPLAT_GPU", "cpu")
    ply = root / "scene.ply"
    run(tool, "-g", device, ply, root / "scene.sog")
    run(tool, "-g", device, root / "scene.sog", root / "viewer.html")
    # Phones are bandwidth-bound: first-order SH and error-weighted merging keep the silhouette
    # and base colour while cutting the per-splat payload.
    run(tool, ply, "-N", "-H", "1", "--decimate-adaptive", "35%", root / "lite.ply")
    run(tool, "-g", device, root / "lite.ply", root / "lite.html")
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


def reconstruct(root, stage, method="diverse", budget=80, holdouts=(), prune=False):
    if prune and not pup_tool():
        raise PruningUnavailableError(
            "当前节点未配置剪枝（PUP-3DGS），请关闭「剪枝精简」或在节点上配置 MGS_PUP_DIR 与 MGS_PUP_PYTHON"
        )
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
    video_duration = None
    if video:
        clip = next(raw.iterdir())
        raw = root / "candidates"
        video_duration = extract_frames(clip, raw, budget)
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
    single_camera = same_dimensions(images)
    matcher = os.getenv("MGS_MATCHER", "exhaustive")
    db, models, wide = register_views(
        root, images, len(views), single_camera=single_camera, matcher=matcher
    )
    if not models:
        raise ValueError("无法配准相机，请提高相邻视角的重叠度")
    model = max(models, key=model_size)
    registered = model_size(model)
    if registered < 3:
        raise ValueError("配准相机不足三台")
    # Register held-out cameras against the frozen training map after bundle adjustment.
    input_model = model.parent
    if holdouts:
        if os.getenv("MGS_TRAINER") != "splatfacto":
            raise ValueError("留出视角评估需要 Splatfacto")
        for i, source in enumerate(holdouts):
            save_view(source, images / f"eval_{i:04}.jpg")
        match_features(
            db, images, single_camera=same_dimensions(images), matcher="exhaustive", wide=wide
        )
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
    steps = training_steps(prune)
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

        brush_args, train_config = brush_options(steps, registered, every, snapshots)
        run(
            "brush_app",
            dataset,
            *brush_args,
            cwd=root,
            watch=show,
        )
        show()
        (snapshots / f"snapshot_{steps}.ply").replace(root / "scene.ply")
        shutil.rmtree(snapshots)
    else:
        raise ValueError("无效的训练器")
    # The client chooses pruning per scene: smaller phone payloads for about ten more minutes.
    pruning = prune_with_pup(root, dataset) if prune else None
    progress("packing")
    if trainer != "brush" or pruning:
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
                video_duration_s=round(video_duration, 2)
                if video_duration is not None
                else None,
                single_camera=single_camera,
                matcher=matcher,
                wide_sift=wide,
                sparse_models=len(models),
                steps=steps,
                trainer=trainer,
                training=train_config if trainer == "brush" else None,
                pruning=pruning,
                selected_indices=[paths.index(v) for v in views],
                reprojection_error_px=error,
                orbit_sectors=sectors,
                held_out_views=len(holdouts),
                quality=quality,
                seed=42,
                elapsed=times,
                splats=ply_vertex_count(root / "scene.ply"),
                ply_bytes=(root / "scene.ply").stat().st_size,
                sog_bytes=(root / "scene.sog").stat().st_size,
            )
        )
    )
