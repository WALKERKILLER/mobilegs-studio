"""Compact live previews of a running reconstruction, sized for phones on mobile data."""

import base64
import json
import re

import numpy as np
from PIL import Image, ImageOps

POINTS = 6000
TILE = (120, 90)
COLUMNS = 10
SH_C0 = 0.28209479177387814
# x, y, z quantized to ±4 scene radii, then colour, footprint and opacity.
RECORD = np.dtype(
    [("xyz", "<i2", 3), ("rgb", "u1", 3), ("size", "u1"), ("alpha", "u1")]
)


def rotation(w, x, y, z):
    """World-to-camera rotation of a COLMAP quaternion."""
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
            [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
            [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
        ]
    )


def publish(root, **fields):
    """Merge fields into preview.json and bump its revision; readers see whole files only."""
    path = root / "preview.json"
    state = json.loads(path.read_text()) if path.exists() else {"rev": 0}
    state.update(fields, rev=state["rev"] + 1)
    partial = path.with_suffix(".part")
    partial.write_text(json.dumps(state, separators=(",", ":")))
    partial.replace(path)
    return state


def contact_sheet(images, target):
    """Tile the selected views in order, so camera N shows tile N."""
    rows = -(-len(images) // COLUMNS)
    sheet = Image.new("RGB", (TILE[0] * COLUMNS, TILE[1] * rows))
    for i, image in enumerate(images):
        tile = ImageOps.fit(image, TILE)
        sheet.paste(tile, (i % COLUMNS * TILE[0], i // COLUMNS * TILE[1]))
    sheet.save(target, quality=82)
    return {"views": len(images), "tile": list(TILE), "columns": COLUMNS}


def frame(text):
    """Cameras and a display frame from COLMAP text: origin at the subject, +Y up, unit radius."""
    cameras = []
    lines = [
        line
        for line in (text / "images.txt").read_text().splitlines()
        if not line.startswith("#")
    ]
    for line in lines[::2]:
        if not line.strip():
            continue
        q = line.split()
        if q[9].startswith("eval_"):
            continue
        R = rotation(*map(float, q[1:5]))
        center = -R.T @ np.array(q[5:8], dtype=float)
        view = int(re.sub(r"\D", "", q[9]) or 0)
        cameras.append((view, center, R[2], -R[1]))
    rows = [
        line.split()
        for line in (text / "points3D.txt").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    xyz = np.array([r[1:4] for r in rows], dtype=float).reshape(-1, 3)
    rgb = np.array([r[4:7] for r in rows], dtype=np.uint8).reshape(-1, 3)
    up = np.mean([c[3] for c in cameras], axis=0)
    up /= np.linalg.norm(up) or 1
    # Any horizontal axis completes the basis; the phone orbits around +Y.
    side = np.cross(up, [0, 0, 1] if abs(up[2]) < 0.9 else [1, 0, 0])
    side /= np.linalg.norm(side)
    basis = np.stack([side, up, np.cross(side, up)])
    origin = np.median(xyz, axis=0) if len(xyz) else np.mean([c[1] for c in cameras], 0)
    spread = np.linalg.norm(xyz - origin, axis=1) if len(xyz) else np.ones(1)
    space = {
        "origin": origin.tolist(),
        "basis": basis.tolist(),
        "radius": float(np.percentile(spread, 90)) or 1.0,
    }
    placed = [
        [view]
        + np.round(to_display(space, center[None])[0], 3).tolist()
        + np.round(basis @ forward, 3).tolist()
        + np.round(basis @ up_vector, 3).tolist()
        for view, center, forward, up_vector in sorted(cameras, key=lambda c: c[0])
    ]
    return space, placed, xyz, rgb


def to_display(space, xyz):
    basis = np.array(space["basis"])
    return (np.asarray(xyz) - space["origin"]) @ basis.T / space["radius"]


def encode(space, xyz, rgb, size, alpha):
    """Pack the most visible points of a cloud as base64 records in display space."""
    if len(xyz) > POINTS:
        # Favour opaque, ordinary-sized Gaussians; huge faint background blobs smear a preview.
        typical = np.median(size) * 3
        keep = np.argpartition(-alpha * np.minimum(size, typical), POINTS)[:POINTS]
        xyz, rgb, size, alpha = xyz[keep], rgb[keep], size[keep], alpha[keep]
    out = np.zeros(len(xyz), RECORD)
    out["xyz"] = np.clip(to_display(space, xyz) / 4, -1, 1) * 32767
    out["rgb"] = rgb
    out["size"] = np.clip(np.sqrt(size / space["radius"]) * 400, 1, 255)
    out["alpha"] = np.clip(alpha * 255, 0, 255)
    return {"count": len(out), "points": base64.b64encode(out.tobytes()).decode()}


def sparse_cloud(space, xyz, rgb):
    ones = np.ones(len(xyz))
    return encode(space, xyz, rgb, ones * 0.004 * space["radius"], ones * 0.9)


def read_ply(path):
    """Gaussian centres, base colours, footprints and opacities; None while still being written."""
    with path.open("rb") as f:
        header = b""
        while not header.endswith(b"end_header\n"):
            line = f.readline()
            if not line:
                return None
            header += line
    text = header.decode("ascii", "replace")
    count = int(re.search(r"element vertex (\d+)", text).group(1))
    names = re.findall(r"property (\w+) (\w+)", text)
    types = {
        "float": "<f4",
        "double": "<f8",
        "uchar": "u1",
        "int": "<i4",
        "uint": "<u4",
    }
    dtype = np.dtype([(name, types[kind]) for kind, name in names])
    if path.stat().st_size < len(header) + count * dtype.itemsize:
        return None
    data = np.memmap(path, dtype, "r", len(header), (count,))
    xyz = np.stack([data["x"], data["y"], data["z"]], 1).astype(float)
    dc = np.stack([data[f"f_dc_{i}"] for i in range(3)], 1)
    rgb = (np.clip(0.5 + SH_C0 * dc, 0, 1) * 255).astype(np.uint8)
    size = np.exp(np.mean([data[f"scale_{i}"] for i in range(3)], 0)).astype(float)
    alpha = 1 / (1 + np.exp(-data["opacity"].astype(float)))
    return xyz, rgb, size, alpha


def splat_cloud(space, path):
    cloud = read_ply(path)
    if cloud is None:
        return None
    return {"splats": len(cloud[0]), **encode(space, *cloud)}
