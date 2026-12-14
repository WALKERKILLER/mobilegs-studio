import ipaddress
import json
import os
import shutil
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from zipfile import ZipFile

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, FiniteFloat, SecretStr, field_validator
from starlette.background import BackgroundTask

from server.crop import subset
from shared.protocol import (
    ASSETS,
    FINISHED,
    IMAGE_TYPES,
    MAX_BYTES,
    MAX_FILES,
    MIN_IMAGES,
    PROTOCOL,
    VIDEO_TYPES,
    database,
    preview_revision,
    receive,
    require,
)

ROOT = Path(os.getenv("MGS_API_DIR", ".mobilegs/api")).resolve()
session_keys: dict[str, str] = {}
PUBLIC_FIELDS = "id,name,stage,error,method,budget,prune,created"


class Name(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def strip_name(cls, name):
        if not name.strip():
            raise ValueError("请填写名称")
        return name.strip()


class Scene(Name):
    method: Literal["uniform", "sharp", "novel", "diverse"] = "diverse"
    budget: int = Field(default=80, ge=3, le=120)
    # Post-training pruning: a smaller model for phones at the cost of extra node time.
    prune: bool = False


class Node(Name):
    origin: str = Field(max_length=512)
    enabled: bool = True
    credential: SecretStr | None = Field(default=None, max_length=256)

    @field_validator("origin")
    @classmethod
    def validate_origin(cls, text):
        u = urlsplit(text.strip())
        port = u.port
        if (
            not u.hostname
            or u.username is not None
            or u.password is not None
            or u.path not in ("", "/")
            or u.query
            or u.fragment
            or port == 0
        ):
            raise ValueError("请填写 Worker 的源地址，例如 https://gpu.example.org")
        try:
            local = ipaddress.ip_address(u.hostname).is_loopback
        except ValueError:
            local = u.hostname == "localhost"
        if u.scheme != "https" and not (local and u.scheme == "http"):
            raise ValueError("远程节点请使用 HTTPS；HTTP 只用于本机回环地址")
        return f"{u.scheme}://{u.netloc.lower()}"


def initialize():
    ROOT.mkdir(parents=True, exist_ok=True)
    with database(ROOT) as db:
        db.executescript("""PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS nodes(id TEXT PRIMARY KEY,name TEXT,origin TEXT UNIQUE,enabled INTEGER);
            CREATE TABLE IF NOT EXISTS scenes(id TEXT PRIMARY KEY,name TEXT,stage TEXT,error TEXT,method TEXT,budget INTEGER,
            prune INTEGER NOT NULL DEFAULT 0,created TEXT DEFAULT CURRENT_TIMESTAMP,run TEXT,node TEXT REFERENCES nodes(id));
            CREATE TABLE IF NOT EXISTS history(id TEXT,run TEXT,stage TEXT,at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TRIGGER IF NOT EXISTS stages AFTER UPDATE OF stage ON scenes WHEN OLD.stage != NEW.stage BEGIN
                INSERT INTO history(id,run,stage) VALUES (NEW.id,NEW.run,NEW.stage); END;
            CREATE TABLE IF NOT EXISTS published(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS cleanup(origin TEXT,run TEXT PRIMARY KEY);
        """)
        # Databases created before the pruning option keep working without it.
        columns = {c["name"] for c in db.execute("PRAGMA table_info(scenes)")}
        if "prune" not in columns:
            db.execute("ALTER TABLE scenes ADD COLUMN prune INTEGER NOT NULL DEFAULT 0")


def scene(db, key):
    row = db.execute("SELECT * FROM scenes WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "找不到这个场景，它可能已被删除")
    return row


def worker_client(origin):
    # Bind each credential to a pre-provisioned origin. Editing a node cannot redirect its bearer.
    secret = session_keys.get(origin) or json.loads(
        os.environ.get("MGS_NODE_KEYS", "{}")
    ).get(origin)
    if not isinstance(secret, str) or not secret:
        raise RuntimeError("还没有这个地址的节点凭据。请在后台编辑节点并填写凭据")
    return httpx.Client(
        base_url=origin,
        headers={"Authorization": f"Bearer {secret}"},
        timeout=httpx.Timeout(120.0, connect=5.0),
        trust_env=False,
    )


def check_worker(client):
    """Return the Worker's health report, or raise a reason an operator can act on."""
    reply = client.get("/v1/health", timeout=6)
    if reply.status_code == 401:
        raise RuntimeError("节点拒绝了凭据，请重新填写节点凭据")
    reply.raise_for_status()
    info = reply.json()
    if info.get("protocol") != PROTOCOL:
        raise RuntimeError("节点版本与 API 不一致，请更新 Worker")
    if info.get("missing"):
        raise RuntimeError("节点缺少工具：" + "、".join(map(str, info["missing"])))
    return info


def relay_preview(client, url, output, rev):
    """Mirror the Worker's latest live preview so phones never talk to a GPU node."""
    if rev <= preview_revision(output):
        return
    output.mkdir(parents=True, exist_ok=True)
    reply = client.get(url + "/preview/preview.json")
    reply.raise_for_status()
    state = reply.json()
    if state.get("views") and not (output / "views.jpg").exists():
        sheet = client.get(url + "/preview/views.jpg")
        sheet.raise_for_status()
        (output / "views.part").write_bytes(sheet.content)
        (output / "views.part").replace(output / "views.jpg")
    (output / "preview.part").write_bytes(reply.content)
    (output / "preview.part").replace(output / "preview.json")


def tick():
    with database(ROOT) as db:
        nodes = db.execute("SELECT * FROM nodes ORDER BY id").fetchall()
    for node in nodes:
        with database(ROOT) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM scenes WHERE node=? AND stage NOT IN (?,?,?) LIMIT 1",
                (node["id"], *FINISHED),
            ).fetchone()
            if not row and node["enabled"]:
                row = db.execute(
                    "SELECT * FROM scenes WHERE stage='queued' AND node IS NULL ORDER BY created,rowid LIMIT 1"
                ).fetchone()
                if row:
                    db.execute(
                        "UPDATE scenes SET node=? WHERE id=?", (node["id"], row["id"])
                    )
        if not row:
            continue
        key = row["id"]
        run = row["run"]
        url = "/v1/runs/" + run
        root = ROOT / key
        output = root / run
        try:
            with worker_client(node["origin"]) as client:
                result = client.get(url)
                if result.status_code == 404:
                    if row["stage"] not in ("queued", "dispatching"):
                        raise RuntimeError("节点丢失了这次重建，请重试")
                    check_worker(client)
                    with database(ROOT) as db:
                        claimed = db.execute(
                            "UPDATE scenes SET stage='dispatching' WHERE id=? AND run=? AND stage IN ('queued','dispatching')",
                            (key, run),
                        )
                    if not claimed.rowcount:
                        continue
                    # A transport retry cannot bring back local media, and the
                    # scene would hold this node forever.
                    if not (root / "input.zip").is_file():
                        raise RuntimeError("找不到上传的素材，请重新创建场景")
                    with (root / "input.zip").open("rb") as media:
                        result = client.put(
                            url,
                            params={
                                "budget": row["budget"],
                                "method": row["method"],
                                "prune": bool(row["prune"]),
                            },
                            content=media,
                        )
                    if result.status_code == 409:
                        with database(ROOT) as db:
                            db.execute(
                                "UPDATE scenes SET stage='queued',node=NULL WHERE id=? AND run=? AND stage!='canceled'",
                                (key, run),
                            )
                        continue
                result.raise_for_status()
                status = result.json()
                stage = status["stage"]
                if stage not in (
                    "canceled",
                    "selecting",
                    "poses",
                    "training",
                    "packing",
                    "ready",
                    "failed",
                ):
                    raise RuntimeError("节点返回了无法识别的阶段，请更新 Worker")
                if stage not in FINISHED:
                    try:
                        relay_preview(
                            client, url, output, int(status.get("preview", 0))
                        )
                    except (httpx.HTTPError, OSError, ValueError):
                        pass  # A missed preview is retried on the next tick.
                if stage == "ready":
                    output.mkdir(exist_ok=True)
                    for name in ASSETS:
                        if (output / name).exists():
                            continue
                        with client.stream("GET", url + "/assets/" + name) as response:
                            response.raise_for_status()
                            partial = output / (name + ".part")
                            with partial.open("wb") as out:
                                for chunk in response.iter_bytes(262144):
                                    out.write(chunk)
                            if not partial.stat().st_size:
                                raise RuntimeError("节点返回了空文件，请重试")
                            partial.replace(output / name)
                message = (
                    str(status.get("error") or "节点重建失败")[:120]
                    if stage == "failed"
                    else None
                )
                with database(ROOT) as db:
                    db.execute(
                        "UPDATE scenes SET stage=?,error=? WHERE id=? AND run=? AND stage!='canceled'",
                        (stage, message, key, run),
                    )
                    if stage in FINISHED:
                        db.execute(
                            "INSERT OR IGNORE INTO cleanup VALUES (?,?)",
                            (node["origin"], run),
                        )
        except (ValueError, RuntimeError, KeyError, httpx.HTTPStatusError) as exc:
            message = (
                str(exc)
                if isinstance(exc, RuntimeError)
                else "节点响应无效。请在后台测试连接后重试"
            )
            with database(ROOT) as db:
                db.execute(
                    "UPDATE scenes SET stage=CASE WHEN stage='queued' THEN 'queued' ELSE 'failed' END,node=CASE WHEN stage='queued' THEN NULL ELSE node END,error=? WHERE id=? AND run=? AND stage!='canceled'",
                    (message, key, run),
                )
        except (httpx.TransportError, OSError):
            with database(ROOT) as db:
                db.execute(
                    "UPDATE scenes SET error=?,node=CASE WHEN stage='queued' THEN NULL ELSE node END WHERE id=? AND run=? AND stage!='canceled'",
                    ("节点暂时失联，恢复后会自动继续", key, run),
                )
    with database(ROOT) as db:
        pending = db.execute("SELECT * FROM cleanup LIMIT 8").fetchall()
    for item in pending:
        try:
            with worker_client(item["origin"]) as client:
                url = "/v1/runs/" + item["run"]
                response = client.delete(url, timeout=5)
                if response.status_code == 409:
                    client.post(url + "/cancel", timeout=5)
            if response.is_success or response.status_code == 404:
                with database(ROOT) as db:
                    db.execute("DELETE FROM cleanup WHERE run=?", (item["run"],))
        except (ValueError, RuntimeError, httpx.HTTPError):
            pass


@asynccontextmanager
async def lifespan(_):
    initialize()
    stop = threading.Event()

    def dispatch():
        while not stop.is_set():
            tick()
            stop.wait(2)

    thread = threading.Thread(target=dispatch, daemon=True)
    thread.start()
    yield
    stop.set()
    thread.join(timeout=6)


app = FastAPI(title="MobileGS Studio", version="1.0", lifespan=lifespan)
mobile = APIRouter(prefix="/v1/scenes", dependencies=[Depends(require("CLIENT"))])
admin = APIRouter(prefix="/v1/admin", dependencies=[Depends(require("ADMIN"))])


@mobile.get("/capture-limits")
def capture_limits():
    return {
        "images": sorted(IMAGE_TYPES),
        "videos": sorted(VIDEO_TYPES),
        "min_images": MIN_IMAGES,
        "max_files": MAX_FILES,
        "max_bytes": MAX_BYTES,
    }


def public(row):
    result = {k: row[k] for k in PUBLIC_FIELDS.split(",")}
    result["prune"] = bool(result["prune"])
    if row["run"] and row["stage"] not in FINISHED:
        result["preview"] = preview_revision(ROOT / row["id"] / row["run"])
    return result


@mobile.get("")
@admin.get("/scenes")
def scenes():
    with database(ROOT) as db:
        return [
            public(r)
            for r in db.execute(
                f"SELECT {PUBLIC_FIELDS},run FROM scenes ORDER BY created DESC,rowid DESC"
            )
        ]


@mobile.post("", status_code=201)
def create(body: Scene):
    key = uuid4().hex
    with database(ROOT) as db:
        db.execute(
            "INSERT INTO scenes(id,name,stage,method,budget,prune) VALUES (?,?,'draft',?,?,?)",
            (key, body.name, body.method, body.budget, body.prune),
        )
    return {"id": key}


@mobile.put("/{scene_id}/media/{index}")
async def upload(
    scene_id: UUID, index: int, request: Request, ext: str = Query(max_length=6)
):
    key = scene_id.hex
    ext = ext.lower()
    root = ROOT / key / "media"
    if not 0 <= index < MAX_FILES or ext not in IMAGE_TYPES | VIDEO_TYPES:
        raise HTTPException(422, "不支持这种文件格式")
    with database(ROOT) as db:
        if scene(db, key)["stage"] != "draft":
            raise HTTPException(409, "场景已提交，素材不能再修改")
    path = await receive(request, ROOT / "incoming", MAX_BYTES)
    try:
        with database(ROOT) as db:
            db.execute("BEGIN IMMEDIATE")
            if scene(db, key)["stage"] != "draft":
                raise HTTPException(409, "场景已提交，素材不能再修改")
            root.mkdir(parents=True, exist_ok=True)
            name = f"{index:04}"
            others = [p for p in root.iterdir() if p.stem != name]
            if sum(p.stat().st_size for p in others) + path.stat().st_size > MAX_BYTES:
                raise HTTPException(413, "素材总计超过 512 MiB")
            path.replace(root / (name + ext))
            for p in root.glob(name + ".*"):
                if p.suffix != ext:
                    p.unlink()
    finally:
        path.unlink(missing_ok=True)
    return {"index": index}


@mobile.post("/{scene_id}/submit")
def submit(scene_id: UUID):
    key = scene_id.hex
    root = ROOT / key
    with database(ROOT) as db:
        db.execute("BEGIN IMMEDIATE")
        current = scene(db, key)
        if current["stage"] != "draft":
            return {"stage": current["stage"]}
        paths = sorted((root / "media").glob("*"))
        if not (
            len(paths) == 1
            and paths[0].suffix in VIDEO_TYPES
            or len(paths) >= MIN_IMAGES
            and all(p.suffix in IMAGE_TYPES for p in paths)
        ):
            raise HTTPException(422, f"请上传一段视频，或至少 {MIN_IMAGES} 张照片")
        with ZipFile(root / "input.part", "w") as z:
            for p in paths:
                z.write(p, p.name)
        (root / "input.part").replace(root / "input.zip")
        db.execute(
            "UPDATE scenes SET stage='queued',run=? WHERE id=?", (uuid4().hex, key)
        )
    shutil.rmtree(root / "media", ignore_errors=True)
    return {"stage": "queued"}


@mobile.patch("/{scene_id}")
def rename(scene_id: UUID, body: Name):
    with database(ROOT) as db:
        scene(db, scene_id.hex)
        db.execute("UPDATE scenes SET name=? WHERE id=?", (body.name, scene_id.hex))
    return body


@mobile.post("/{scene_id}/cancel")
@admin.post("/scenes/{scene_id}/cancel")
def cancel(scene_id: UUID):
    with database(ROOT) as db:
        db.execute("BEGIN IMMEDIATE")
        row = scene(db, scene_id.hex)
        if row["stage"] == "draft" or row["stage"] in FINISHED:
            raise HTTPException(409, "这次重建已经结束")
        if row["node"]:
            db.execute(
                "INSERT OR IGNORE INTO cleanup SELECT origin,? FROM nodes WHERE id=?",
                (row["run"], row["node"]),
            )
        db.execute(
            "UPDATE scenes SET stage='canceled',error=NULL WHERE id=?", (scene_id.hex,)
        )
    return {"stage": "canceled"}


def asset_directory(row):
    path = ROOT / row["id"]
    attempt = path / row["run"]
    return attempt if attempt.is_dir() else path


@mobile.get("/{scene_id}")
def details(scene_id: UUID):
    with database(ROOT) as db:
        row = scene(db, scene_id.hex)
        result = public(row)
        result["history"] = [
            dict(r)
            for r in db.execute(
                "SELECT stage,at FROM history WHERE id=? AND run=? ORDER BY rowid",
                (scene_id.hex, row["run"]),
            )
        ]
    result["assets"] = (
        [
            {"name": name, "bytes": (asset_directory(row) / name).stat().st_size}
            for name in ASSETS
        ]
        if row["stage"] == "ready"
        else []
    )
    return result


@mobile.post("/{scene_id}/retry")
@admin.post("/scenes/{scene_id}/retry")
def retry(scene_id: UUID):
    key = scene_id.hex
    with database(ROOT) as db:
        db.execute("BEGIN IMMEDIATE")
        if scene(db, key)["stage"] not in ("failed", "canceled"):
            raise HTTPException(409, "只能重试失败或已取消的重建")
        for name in ASSETS:
            (ROOT / key / name).unlink(missing_ok=True)
        db.execute(
            "UPDATE scenes SET stage='queued',error=NULL,node=NULL,run=? WHERE id=?",
            (uuid4().hex, key),
        )
    return {"stage": "queued"}


@mobile.delete("/{scene_id}")
def remove(scene_id: UUID):
    key = scene_id.hex
    with database(ROOT) as db:
        db.execute("BEGIN IMMEDIATE")
        row = scene(db, key)
        if row["stage"] != "draft" and row["stage"] not in FINISHED:
            raise HTTPException(409, "重建仍在进行。请先取消再删除")
        db.execute("DELETE FROM history WHERE id=?", (key,))
        db.execute("DELETE FROM published WHERE id=?", (key,))
        db.execute("DELETE FROM scenes WHERE id=?", (key,))
    shutil.rmtree(ROOT / key, ignore_errors=True)
    return {"removed": True}


@mobile.get("/{scene_id}/preview/{name}")
def live_preview(scene_id: UUID, name: Literal["preview.json", "views.jpg"]):
    with database(ROOT) as db:
        row = scene(db, scene_id.hex)
    path = ROOT / row["id"] / (row["run"] or "-") / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@mobile.get("/{scene_id}/assets/{name}")
def asset(scene_id: UUID, name: str):
    with database(ROOT) as db:
        row = scene(db, scene_id.hex)
    if name not in ASSETS or row["stage"] != "ready":
        raise HTTPException(404)
    return FileResponse(
        asset_directory(row) / name,
        filename=name,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private"},
    )


@admin.get("/nodes")
def nodes():
    with database(ROOT) as db:
        return [dict(row) for row in db.execute("SELECT * FROM nodes ORDER BY name")]


@admin.post("/nodes", status_code=201)
def add_node(body: Node):
    key = uuid4().hex
    with database(ROOT) as db:
        if not db.execute(
            "INSERT OR IGNORE INTO nodes VALUES (?,?,?,?)",
            (key, body.name, body.origin, body.enabled),
        ).rowcount:
            raise HTTPException(409, "已有节点使用这个地址")
    if body.credential:
        session_keys[body.origin] = body.credential.get_secret_value()
    return {"id": key}


@admin.put("/nodes/{node_id}")
def edit_node(node_id: UUID, body: Node):
    with database(ROOT) as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT origin FROM nodes WHERE id=?", (node_id.hex,)
        ).fetchone()
        if not existing:
            raise HTTPException(404)
        if (
            existing["origin"] != body.origin
            and db.execute(
                "SELECT 1 FROM scenes WHERE node=? AND stage NOT IN (?,?,?)",
                (node_id.hex, *FINISHED),
            ).fetchone()
        ):
            raise HTTPException(409, "节点正在重建，完成后才能更换地址")
        if not db.execute(
            "UPDATE OR IGNORE nodes SET name=?,origin=?,enabled=? WHERE id=?",
            (body.name, body.origin, body.enabled, node_id.hex),
        ).rowcount:
            raise HTTPException(409, "已有节点使用这个地址")
    if body.credential:
        session_keys[body.origin] = body.credential.get_secret_value()
    return {"id": node_id.hex}


@admin.post("/nodes/{node_id}/probe")
def probe_node(node_id: UUID):
    with database(ROOT) as db:
        row = db.execute(
            "SELECT origin FROM nodes WHERE id=?", (node_id.hex,)
        ).fetchone()
    if not row:
        raise HTTPException(404)
    try:
        with worker_client(row["origin"]) as client:
            info = check_worker(client)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    except (ValueError, httpx.HTTPError) as exc:
        raise HTTPException(
            502, "无法连接节点。请检查地址，并确认 Worker 正在运行"
        ) from exc
    return {"connected": True, "trainer": info.get("trainer")}


class Box(BaseModel):
    first: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    second: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    invert: bool = False


@mobile.post("/{scene_id}/crop")
def crop(scene_id: UUID, box: Box):
    with database(ROOT) as db:
        row = scene(db, scene_id.hex)
        if row["stage"] != "ready":
            raise HTTPException(409)
    with NamedTemporaryFile(dir=ROOT, suffix=".ply", delete=False) as temp:
        path = Path(temp.name)
    try:
        subset(
            asset_directory(row) / "scene.ply", path, box.first, box.second, box.invert
        )
    except ValueError as exc:
        path.unlink(missing_ok=True)
        raise HTTPException(422, str(exc)) from exc
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return FileResponse(
        path,
        filename="selection.ply",
        background=BackgroundTask(path.unlink, missing_ok=True),
    )


@mobile.put("/{scene_id}/sharing")
def sharing(scene_id: UUID, enabled: bool):
    with database(ROOT) as db:
        db.execute("BEGIN IMMEDIATE")
        if scene(db, scene_id.hex)["stage"] != "ready":
            raise HTTPException(409)
        if enabled:
            db.execute("INSERT OR IGNORE INTO published VALUES (?)", (scene_id.hex,))
        else:
            db.execute("DELETE FROM published WHERE id=?", (scene_id.hex,))
    return {"path": f"/v1/public/{scene_id.hex}" if enabled else None}


@app.get("/v1/public/{scene_id}")
def public_view(scene_id: UUID):
    with database(ROOT) as db:
        row = scene(db, scene_id.hex)
        if not db.execute(
            "SELECT 1 FROM published WHERE id=?", (scene_id.hex,)
        ).fetchone():
            raise HTTPException(404)
    return FileResponse(
        asset_directory(row) / "viewer.html",
        media_type="text/html",
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )


app.include_router(mobile)
app.include_router(admin)
