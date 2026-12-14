"""Run single-variable COLMAP pose and Brush holdout ablations on one capture."""

import argparse
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

from shared.protocol import IMAGE_TYPES, VIDEO_TYPES
from worker.pipeline import (
    extract_frames,
    match_features,
    ply_vertex_count,
    run,
    save_view,
    scene_geometry,
    select,
    unpack,
)

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
EVAL_RE = re.compile(
    r"Eval iter\s+(\d+):\s*PSNR\s+([0-9.]+),\s*ssim\s+([0-9.]+)",
    re.IGNORECASE,
)
VIEWS_RE = re.compile(
    r"(?:Loaded dataset with\s+\d+\s+training,\s+(\d+)\s+eval views|evaluating\s+(\d+)\s+views)",
    re.IGNORECASE,
)

POSE_TRIALS = {
    "pose_baseline": {"single_camera": False, "matcher": "sequential"},
    "pose_single_cam": {"single_camera": True, "matcher": "sequential"},
    "pose_exhaustive": {"single_camera": True, "matcher": "exhaustive"},
}

TRAIN_TRIALS = {
    "res_1600": {"steps": 5000, "eval_every": 1000, "max_resolution": 1600},
    "refine_frames": {"steps": 5000, "eval_every": 1000, "refine_every": "auto"},
    "opac_1e-7": {"steps": 5000, "eval_every": 1000, "opac_loss_weight": 1e-7},
    "opac_1e-5": {"steps": 5000, "eval_every": 1000, "opac_loss_weight": 1e-5},
    "steps_15000": {"steps": 15000, "eval_every": 3000},
    "steps_30000": {"steps": 30000, "eval_every": 5000},
}

EXTRA_TRIALS = {
    "opac_1e-8": {"steps": 5000, "eval_every": 1000, "opac_loss_weight": 1e-8},
    "opac_1e-3": {"steps": 5000, "eval_every": 1000, "opac_loss_weight": 1e-3},
    "max_splats_1m": {"steps": 30000, "eval_every": 5000, "max_splats": 1000000},
}


def build_input_zip(source: Path, dest: Path):
    """Normalize a capture directory, video, or input.zip into a stored archive."""
    if source.is_file() and source.suffix.lower() == ".zip":
        if dest.resolve() != source.resolve():
            shutil.copyfile(source, dest)
        return
    if source.is_file():
        if source.suffix.lower() not in VIDEO_TYPES:
            raise ValueError(f"Unsupported capture file: {source}")
        files = [source]
    elif source.is_dir():
        files = sorted(
            p
            for p in source.iterdir()
            if p.is_file() and p.suffix.lower() in IMAGE_TYPES | VIDEO_TYPES
        )
        if not files:
            raise ValueError(f"Empty capture directory: {source}")
    else:
        raise FileNotFoundError(source)
    with ZipFile(dest, "w") as archive:
        for index, item in enumerate(files):
            archive.write(item, f"{index:04}{item.suffix.lower()}", compress_type=ZIP_STORED)


def count_model_images(model_bin: Path) -> int:
    with model_bin.open("rb") as f:
        return int.from_bytes(f.read(8), "little")


def prepare_dataset(
    input_zip: Path,
    trial_dir: Path,
    budget: int,
    method: str,
    single_camera: bool,
    matcher: str,
) -> dict:
    """Run Worker frame selection and COLMAP SfM to produce an undistorted dataset."""
    start = time.monotonic()
    raw = trial_dir / "raw"
    images = trial_dir / "images"
    images.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(input_zip, trial_dir / "input.zip")
    video = unpack(trial_dir / "input.zip", raw)
    video_duration = None
    if video:
        clip = next(raw.iterdir())
        raw = trial_dir / "candidates"
        video_duration = extract_frames(clip, raw, budget)
    paths = sorted(raw.iterdir())
    views = select(paths, budget, method)
    for i, path in enumerate(views):
        save_view(path, images / f"{i:04}.jpg")

    db = trial_dir / "cameras.db"
    sparse = trial_dir / "sparse"
    sparse.mkdir()
    match_features(db, images, single_camera=single_camera, matcher=matcher)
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
        raise RuntimeError("COLMAP produced no sparse model")
    model = max(models, key=count_model_images)
    registered = count_model_images(model)
    text = trial_dir / "geometry"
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
    _, sectors, error = scene_geometry(text)
    cameras_count = sum(
        1
        for line in (text / "cameras.txt").read_text().splitlines()
        if line and not line.startswith("#")
    )
    dataset = trial_dir / "dataset"
    dataset.mkdir()
    run(
        "colmap",
        "image_undistorter",
        "--image_path",
        images,
        "--input_path",
        model.parent,
        "--output_path",
        dataset,
        "--output_type",
        "COLMAP",
    )
    return {
        "candidates": len(paths),
        "selected": len(views),
        "video_duration_s": round(video_duration, 2) if video_duration is not None else None,
        "registered": registered,
        "sparse_models": len(models),
        "cameras_count": cameras_count,
        "reprojection_error_px": round(error, 4) if error is not None else None,
        "orbit_sectors": sectors,
        "single_camera": single_camera,
        "matcher": matcher,
        "pose_s": round(time.monotonic() - start, 2),
    }


def parse_brush_log(text: str) -> tuple[int | None, list[dict]]:
    """Extract eval view count and (iter, psnr, ssim) metrics from Brush CLI output."""
    clean = ANSI_RE.sub("", text)
    views_match = VIEWS_RE.search(clean)
    eval_views = (
        int(views_match.group(1) or views_match.group(2)) if views_match else None
    )
    history = [
        {
            "iter": int(m.group(1)),
            "psnr": float(m.group(2)),
            "ssim": float(m.group(3)),
        }
        for m in EVAL_RE.finditer(clean)
    ]
    return eval_views, history


def run_brush_eval(
    dataset_dir: Path,
    trial_dir: Path,
    *,
    steps: int,
    eval_split_every: int,
    eval_every: int,
    max_resolution: int,
    max_splats: int,
    opac_loss_weight: float | None,
    refine_every: int | None,
    save_eval: bool = False,
    growth_stop_iter: int | None = None,
) -> dict:
    """Train Brush with holdout evaluation and parse PSNR/SSIM and splat counts."""
    start = time.monotonic()
    resolved_dataset = str(dataset_dir.resolve())
    resolved_export = str(trial_dir.resolve())
    cmd = [
        "brush_app",
        resolved_dataset,
        "--total-steps",
        str(steps),
        "--seed",
        "42",
        "--max-splats",
        str(max_splats),
        "--max-resolution",
        str(max_resolution),
        "--eval-split-every",
        str(eval_split_every),
        "--eval-every",
        str(eval_every),
        "--export-every",
        str(steps),
        "--export-path",
        resolved_export,
        "--export-name",
        "scene_{iter}.ply",
    ]
    if opac_loss_weight is not None:
        cmd.extend(["--opac-loss-weight", str(opac_loss_weight)])
    if refine_every is not None:
        cmd.extend(["--refine-every", str(refine_every)])
    if growth_stop_iter is not None:
        cmd.extend(["--growth-stop-iter", str(growth_stop_iter)])
    if save_eval:
        cmd.append("--eval-save-to-disk")

    env = os.environ.copy()
    env.setdefault("RUST_LOG", "brush_cli=info")
    wslenv = [part for part in env.get("WSLENV", "").split(":") if part]
    if "RUST_LOG" not in wslenv:
        wslenv.append("RUST_LOG")
    env["WSLENV"] = ":".join(wslenv)

    proc = subprocess.run(
        cmd,
        cwd=trial_dir,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=7200,
    )
    (trial_dir / "brush.log").write_text(proc.stdout, encoding="utf-8")
    if proc.returncode != 0:
        raise subprocess.CalledProcessError(proc.returncode, cmd)

    eval_views, history = parse_brush_log(proc.stdout)
    ply_path = trial_dir / f"scene_{steps}.ply"
    splats = ply_vertex_count(ply_path) if ply_path.is_file() else 0
    ply_bytes = ply_path.stat().st_size if ply_path.is_file() else 0
    final_eval = history[-1] if history else {}
    return {
        "steps": steps,
        "eval_split_every": eval_split_every,
        "eval_every": eval_every,
        "max_resolution": max_resolution,
        "max_splats": max_splats,
        "opac_loss_weight": opac_loss_weight,
        "refine_every": refine_every,
        "growth_stop_iter": growth_stop_iter,
        "eval_views": eval_views,
        "eval_history": history,
        "psnr": final_eval.get("psnr"),
        "ssim": final_eval.get("ssim"),
        "splats": splats,
        "ply_bytes": ply_bytes,
        "train_s": round(time.monotonic() - start, 2),
    }


def format_report(rows: list[dict]) -> str:
    """Format pose and training ablation rows into Markdown comparison tables."""
    lines = ["# Brush Holdout Ablation Report", ""]
    pose_rows = [r for r in rows if r.get("group") == "pose"]
    train_rows = [r for r in rows if r.get("group") == "train"]
    baseline = next((r for r in rows if r.get("trial") == "pose_exhaustive"), None)

    if pose_rows:
        lines.extend(
            [
                "## Step 1: Pose Ablation",
                "",
                "| Trial | single_camera | matcher | Registered | Sparse Models | Cameras | Reproj (px) | Pose (s) | Train (s) | Splats | PSNR | SSIM |",
                "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for r in pose_rows:
            lines.append(
                f"| {r['trial']} | {r.get('single_camera')} | {r.get('matcher')} | "
                f"{r.get('registered')}/{r.get('selected')} | {r.get('sparse_models')} | "
                f"{r.get('cameras_count')} | {r.get('reprojection_error_px')} | "
                f"{r.get('pose_s')} | {r.get('train_s')} | {r.get('splats')} | "
                f"{r.get('psnr')} | {r.get('ssim')} |"
            )
        lines.append("")

    if train_rows or baseline:
        lines.extend(
            [
                "## Step 2: Training Parameter Ablation",
                "",
                "| Trial | Steps | Max Res | Max Splats | Opac Weight | Refine Every | Train (s) | Splats | PLY (MiB) | PSNR | SSIM |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        combined = ([baseline] if baseline else []) + train_rows
        for r in combined:
            opac = r.get("opac_loss_weight")
            refine = r.get("refine_every")
            ply_mib = round(r.get("ply_bytes", 0) / (1024 * 1024), 2)
            lines.append(
                f"| {r['trial']} | {r.get('steps')} | {r.get('max_resolution')} | "
                f"{r.get('max_splats')} | {opac if opac is not None else 'default (1e-9)'} | "
                f"{refine if refine is not None else 'default (200)'} | "
                f"{r.get('train_s')} | {r.get('splats')} | {ply_mib} | "
                f"{r.get('psnr')} | {r.get('ssim')} |"
            )
        lines.append("")
    return "\n".join(lines)


def write_summary(workdir: Path, report_dir: Path | None):
    rows = []
    for path in sorted(workdir.glob("*/result.json")):
        rows.append(json.loads(path.read_text(encoding="utf-8")))
    rows.sort(key=lambda r: (0 if r.get("group") == "pose" else 1, r.get("order", 999), r["trial"]))
    jsonl = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else "")
    md = format_report(rows)
    (workdir / "results.jsonl").write_text(jsonl, encoding="utf-8")
    (workdir / "report.md").write_text(md, encoding="utf-8")
    if report_dir:
        report_dir.mkdir(parents=True, exist_ok=True)
        (report_dir / "results.jsonl").write_text(jsonl, encoding="utf-8")
        (report_dir / "report.md").write_text(md, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="input.zip, video file, or photo directory")
    parser.add_argument("workdir", type=Path, help="directory for trial intermediates")
    parser.add_argument("--report-dir", type=Path, help="optional directory for results copy")
    parser.add_argument("--suite", choices=["pose", "train", "all"], default="all")
    parser.add_argument("--trials", nargs="+", help="specific trial names to run")
    parser.add_argument("--dataset", type=Path, help="pre-built COLMAP dataset/ for train trials")
    parser.add_argument("--budget", type=int, default=80)
    parser.add_argument("--method", default="diverse")
    parser.add_argument("--eval-split-every", type=int, default=8)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--eval-every", type=int)
    parser.add_argument("--max-resolution", type=int)
    parser.add_argument("--max-splats", type=int)
    parser.add_argument("--opac-loss-weight", type=float)
    parser.add_argument("--refine-every", help="integer or 'auto'")
    parser.add_argument("--eval-save-to-disk", action="store_true")
    parser.add_argument("--force", action="store_true")
    opts = parser.parse_args()

    workdir = opts.workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    input_zip = workdir / "input.zip"
    build_input_zip(opts.input.resolve(), input_zip)

    if opts.trials:
        selected_trials = opts.trials
    elif opts.suite == "pose":
        selected_trials = list(POSE_TRIALS)
    elif opts.suite == "train":
        selected_trials = list(TRAIN_TRIALS)
    else:
        selected_trials = list(POSE_TRIALS) + list(TRAIN_TRIALS)

    order_map = {
        name: idx
        for idx, name in enumerate(
            [*POSE_TRIALS.keys(), *TRAIN_TRIALS.keys(), *EXTRA_TRIALS.keys()]
        )
    }

    for trial_name in selected_trials:
        trial_dir = workdir / trial_name
        result_path = trial_dir / "result.json"
        if result_path.is_file() and not opts.force:
            print(f"[skip] {trial_name} (already completed)", flush=True)
            continue
        if trial_dir.exists() and opts.force:
            shutil.rmtree(trial_dir)
        trial_dir.mkdir(parents=True, exist_ok=True)

        if trial_name in POSE_TRIALS:
            cfg = POSE_TRIALS[trial_name]
            print(f"[run] {trial_name}: {cfg}", flush=True)
            pose_info = prepare_dataset(
                input_zip,
                trial_dir,
                opts.budget,
                opts.method,
                cfg["single_camera"],
                cfg["matcher"],
            )
            dataset_dir = trial_dir / "dataset"
            train_info = run_brush_eval(
                dataset_dir,
                trial_dir,
                steps=opts.steps or 5000,
                eval_split_every=opts.eval_split_every,
                eval_every=opts.eval_every or 1000,
                max_resolution=opts.max_resolution or 1200,
                max_splats=opts.max_splats or 500000,
                opac_loss_weight=opts.opac_loss_weight,
                refine_every=None,
                save_eval=opts.eval_save_to_disk,
            )
            row = {
                "trial": trial_name,
                "group": "pose",
                "order": order_map.get(trial_name, 999),
                **pose_info,
                **train_info,
            }
        else:
            preset = TRAIN_TRIALS.get(trial_name) or EXTRA_TRIALS.get(trial_name) or {}
            dataset_dir = (opts.dataset or (workdir / "pose_exhaustive" / "dataset")).resolve()
            if not (dataset_dir / "images").is_dir():
                raise FileNotFoundError(
                    f"Missing dataset for train trial {trial_name}: {dataset_dir}"
                )
            steps = opts.steps if opts.steps is not None else preset.get("steps", 5000)
            eval_every = (
                opts.eval_every
                if opts.eval_every is not None
                else preset.get("eval_every", 1000)
            )
            max_resolution = (
                opts.max_resolution
                if opts.max_resolution is not None
                else preset.get("max_resolution", 1200)
            )
            max_splats = (
                opts.max_splats
                if opts.max_splats is not None
                else preset.get("max_splats", 500000)
            )
            opac_loss_weight = (
                opts.opac_loss_weight
                if opts.opac_loss_weight is not None
                else preset.get("opac_loss_weight")
            )
            refine_spec = (
                opts.refine_every
                if opts.refine_every is not None
                else preset.get("refine_every")
            )
            if refine_spec == "auto":
                refine_every = max(50, len(list((dataset_dir / "images").glob("*.jpg"))))
            elif refine_spec is not None:
                refine_every = int(refine_spec)
            else:
                refine_every = None

            print(
                f"[run] {trial_name}: steps={steps}, res={max_resolution}, "
                f"splats={max_splats}, opac={opac_loss_weight}, refine={refine_every}",
                flush=True,
            )
            train_info = run_brush_eval(
                dataset_dir,
                trial_dir,
                steps=steps,
                eval_split_every=opts.eval_split_every,
                eval_every=eval_every,
                max_resolution=max_resolution,
                max_splats=max_splats,
                opac_loss_weight=opac_loss_weight,
                refine_every=refine_every,
                save_eval=opts.eval_save_to_disk,
            )
            row = {
                "trial": trial_name,
                "group": "train",
                "order": order_map.get(trial_name, 999),
                "dataset": str(dataset_dir),
                **train_info,
            }

        result_path.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
        write_summary(workdir, opts.report_dir)
        print(
            f"[done] {trial_name}: PSNR={row.get('psnr')} SSIM={row.get('ssim')} "
            f"splats={row.get('splats')} train_s={row.get('train_s')}",
            flush=True,
        )

    write_summary(workdir, opts.report_dir)


if __name__ == "__main__":
    raise SystemExit(main())
