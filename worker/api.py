import os
import shutil
import subprocess
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse

from shared.protocol import (
    ARCHIVE_OVERHEAD,
    ASSETS,
    FINISHED,
    MAX_BYTES,
    PROTOCOL,
    database,
    preview_revision,
    receive,
    require,
)
from worker.pipeline import (
    PruningUnavailableError,
    cancel_file,
    pup_tool,
    reconstruct,
    splat_transform,
)

ROOT = Path(os.getenv("MGS_WORK_DIR", ".mobilegs/worker")).resolve()
lock = threading.Lock()
state_lock = threading.Lock()
active_run: str | None = None


def gpu_info():
    """Return primary visible GPU telemetry via nvidia-smi, or None when unavailable."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    cmd = [
        smi,
        "--query-gpu=name,memory.total,memory.used,utilization.gpu",
        "--format=csv,noheader,nounits",
    ]
    visible = (os.getenv("CUDA_VISIBLE_DEVICES") or "").strip()
    if visible and visible.lower() not in ("all", "void", "none"):
        first = visible.split(",", 1)[0].strip()
        if first:
            cmd.extend(["-i", first])
    try:
        out = subprocess.check_output(
            cmd,
            text=True,
            timeout=3,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    line = next((row.strip() for row in out.splitlines() if row.strip()), "")
    if not line:
        return None
    parts = [part.strip() for part in line.split(",")]
    if len(parts) < 4:
        return None
    try:
        return {
            "name": parts[0],
            "memory_total_mb": int(float(parts[1])),
            "memory_used_mb": int(float(parts[2])),
            "utilization": int(float(parts[3])),
        }
    except ValueError:
        return {"name": parts[0]}


def keep_runs_enabled():
    """Preserve finished worker run directories for pose and training inspection."""
    return os.getenv("MGS_KEEP_RUNS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


@asynccontextmanager
async def lifespan(_):
    ROOT.mkdir(parents=True, exist_ok=True)
    with database(ROOT) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, stage TEXT, error TEXT)"
        )
        db.execute(
            "UPDATE runs SET stage='failed',error='节点进程中断，请重试' WHERE stage NOT IN (?,?,?)",
            FINISHED,
        )
    yield


app = FastAPI(
    title="MobileGS Worker",
    lifespan=lifespan,
    dependencies=[Depends(require("WORKER"))],
)


@app.get("/v1/health")
def health():
    trainer = os.getenv("MGS_TRAINER", "brush")
    required = ["colmap", "ffmpeg", "ffprobe"] + (
        {"brush": ["brush_app"], "splatfacto": ["ns-train", "ns-export"]}.get(
            trainer, ["invalid-trainer"]
        )
    )
    missing = [name for name in required if not shutil.which(name)]
    if not splat_transform():
        missing.append("splat-transform")
    with state_lock:
        current_run = active_run
    return dict(
        protocol=PROTOCOL,
        trainer=trainer,
        missing=missing,
        pruning=bool(pup_tool()),
        busy=current_run is not None or lock.locked(),
        active_run=current_run,
        gpu=gpu_info(),
        splat_gpu=os.getenv("MGS_SPLAT_GPU", "cpu"),
        max_bytes=MAX_BYTES,
    )


def train(key, method, budget, prune):
    def update(stage, error=None):
        with database(ROOT) as db:
            db.execute(
                "UPDATE runs SET stage=?,error=? WHERE id=?", (stage, error, key)
            )

    stage = "selecting"

    def progress(value):
        nonlocal stage
        stage = value
        update(stage)

    marker = ROOT / key / "cancel"
    token = cancel_file.set(marker)
    try:
        reconstruct(ROOT / key, progress, method, budget, prune=prune)
        if not all((ROOT / key / name).stat().st_size for name in ASSETS):
            raise ValueError()
        update("canceled" if marker.exists() else "ready")
    except InterruptedError:
        update("canceled")
    except PruningUnavailableError as exc:
        update("failed", str(exc))
    except Exception:
        messages = {
            "selecting": "素材无法解码，或清晰的视角太少",
            "poses": "相机无法配准。重拍时放慢速度，让相邻画面多重叠一些",
            "training": "训练失败。请检查节点显存和训练器",
            "packing": "打包失败。请检查节点上的 splat-transform",
        }
        update("failed", messages.get(stage, "重建失败"))
    finally:
        global active_run
        with state_lock:
            active_run = None
        cancel_file.reset(token)
        lock.release()


@app.get("/v1/runs/{run_id}")
def status(run_id: UUID):
    with database(ROOT) as db:
        row = db.execute(
            "SELECT stage,error FROM runs WHERE id=?", (run_id.hex,)
        ).fetchone()
    if not row:
        raise HTTPException(404)
    return {**row, "preview": preview_revision(ROOT / run_id.hex)}


@app.put("/v1/runs/{run_id}")
async def submit(
    run_id: UUID,
    request: Request,
    method: Literal["uniform", "sharp", "novel", "diverse"] = "diverse",
    budget: int = Query(80, ge=3, le=120),
    prune: bool = False,
):
    key = run_id.hex
    with database(ROOT) as db:
        existing = db.execute("SELECT stage FROM runs WHERE id=?", (key,)).fetchone()
    if existing:
        return dict(existing)
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "节点正在计算")
    global active_run
    with state_lock:
        active_run = key
    try:
        directory = ROOT / key
        directory.mkdir(exist_ok=True)
        path = await receive(request, directory, MAX_BYTES + ARCHIVE_OVERHEAD)
        path.replace(directory / "input.zip")
        with database(ROOT) as db:
            db.execute("INSERT INTO runs VALUES (?,?,NULL)", (key, "selecting"))
        threading.Thread(target=train, args=(key, method, budget, prune), daemon=True).start()
    except BaseException:
        with state_lock:
            active_run = None
        lock.release()
        raise
    return {"stage": "selecting"}


@app.get("/v1/runs/{run_id}/assets/{name}")
def asset(run_id: UUID, name: str):
    if name not in ASSETS or status(run_id)["stage"] != "ready":
        raise HTTPException(404)
    return FileResponse(ROOT / run_id.hex / name)


@app.get("/v1/runs/{run_id}/preview/{name}")
def preview(run_id: UUID, name: Literal["preview.json", "views.jpg"]):
    status(run_id)
    path = ROOT / run_id.hex / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)


@app.post("/v1/runs/{run_id}/cancel")
def cancel(run_id: UUID):
    current = status(run_id)
    if current["stage"] not in FINISHED:
        (ROOT / run_id.hex / "cancel").touch()
    return current


@app.delete("/v1/runs/{run_id}")
def discard(run_id: UUID):
    if status(run_id)["stage"] not in FINISHED:
        raise HTTPException(409)
    with database(ROOT) as db:
        db.execute("DELETE FROM runs WHERE id=?", (run_id.hex,))
    if keep_runs_enabled():
        return {"removed": False, "kept": True}
    shutil.rmtree(ROOT / run_id.hex, ignore_errors=True)
    return {"removed": True}
