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
MAX_BYTES = 512 * 1024 * 1024
MAX_FILES = 240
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
                    raise HTTPException(413, "素材超过 512 MiB 上限")
                out.write(chunk)
            if not size:
                raise HTTPException(422, "文件为空")
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return path
