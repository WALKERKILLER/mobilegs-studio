"""Shared wire limits and storage conventions for the API and GPU service."""

import hmac
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import Header, HTTPException, Request

PROTOCOL = "mobilegs/1"
# An attempt in one of these stages never changes again; retry starts a new attempt.
FINISHED = ("ready", "failed", "canceled")
GIB = 1024**3
# Zip headers the API adds around the uploaded files when it forwards them.
ARCHIVE_OVERHEAD = 65536
# Workers that predate the max_bytes health field accepted this much.
LEGACY_MAX_BYTES = 512 * 1024 * 1024


def upload_limit():
    """Total media bytes one scene may upload: MGS_MAX_UPLOAD_BYTES, default 4 GiB.

    The bound protects the API and Worker disks and caps what an input archive
    may unpack to, so it can be raised but not switched off.
    """
    raw = os.getenv("MGS_MAX_UPLOAD_BYTES", "").strip()
    if not raw:
        return 4 * GIB
    if not (raw.isascii() and raw.isdigit()) or int(raw) <= 0:
        raise RuntimeError("MGS_MAX_UPLOAD_BYTES 必须是正整数字节数")
    return int(raw)


def size_text(size):
    """A byte count as GiB or MiB with at most one decimal, for error messages."""
    unit, value = ("GiB", size / GIB) if size >= GIB else ("MiB", size / 2**20)
    return f"{value:.1f}".removesuffix(".0") + " " + unit


MAX_BYTES = upload_limit()
MAX_FILES = 240
MAX_VIDEO_SECONDS = 600
MIN_IMAGES = 3
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_TYPES = {".mp4", ".mov", ".m4v"}
ASSETS = (
    "scene.ply",
    "scene.sog",
    "viewer.html",
    "lite.html",
    "cover.jpg",
    "metrics.json",
)


def preview_revision(directory: Path) -> int:
    """Revision of the live preview a reconstruction attempt has published, 0 before any."""
    path = directory / "preview.json"
    return json.loads(path.read_text())["rev"] if path.is_file() else 0


def require(role):
    def verify(authorization: str = Header(default="")):
        secret = os.environ.get(f"MGS_{role}_KEY", "")
        if not secret or not hmac.compare_digest(
            authorization.encode(), f"Bearer {secret}".encode()
        ):
            raise HTTPException(
                401, "凭据不正确", headers={"WWW-Authenticate": "Bearer"}
            )

    return verify


@contextmanager
def database(root: Path):
    db = sqlite3.connect(root / "state.sqlite", timeout=15)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


async def receive(request: Request, directory: Path, limit: int) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(prefix=".upload-", dir=directory, delete=False) as out:
        path = Path(out.name)
        try:
            size = 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"素材超过 {size_text(limit)} 上限")
                out.write(chunk)
            if not size:
                raise HTTPException(422, "文件为空")
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return path
