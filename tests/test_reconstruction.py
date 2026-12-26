import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from server import api
from shared.protocol import ASSETS, database
from worker import api as gpu
from worker.pipeline import unpack, select


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "ROOT", tmp_path / "api")
    monkeypatch.setattr(gpu, "ROOT", tmp_path / "worker")
    monkeypatch.setattr(api, "session_keys", {})
    for role in ("ADMIN", "CLIENT", "WORKER"):
        monkeypatch.setenv("MGS_" + role + "_KEY", role.lower())
    api.initialize()
    client = TestClient(api.app, headers={"Authorization": "Bearer client"})
    admin = TestClient(api.app, headers={"Authorization": "Bearer admin"})
    with TestClient(gpu.app, headers={"Authorization": "Bearer worker"}) as worker:
        yield client, admin, worker


def test_permissions_and_node(studio):
    client, admin, _ = studio
    assert client.get("/v1/admin/nodes").status_code == 401
    assert admin.post("/v1/scenes", json={"name": "test"}).status_code == 401
    for origin in (
        "file:///gpu",
        "http://gpu.example.org",
        "https://user@gpu.example.org",
        "https://gpu.example.org/path",
    ):
        assert (
            admin.post(
                "/v1/admin/nodes", json={"name": "node", "origin": origin}
            ).status_code
            == 422
        )
    result = admin.post(
        "/v1/admin/nodes",
        json={
            "name": "A",
            "origin": "https://gpu.example.org",
            "credential": "session-only",
        },
    )
    assert result.status_code == 201
    assert "session-only" not in admin.get("/v1/admin/nodes").text
    assert b"session-only" not in (api.ROOT / "state.sqlite").read_bytes()


def test_rebuild_lifecycle(studio, monkeypatch):
    from contextlib import nullcontext

    client, admin, worker = studio
    monkeypatch.setattr(api, "worker_client", lambda origin: nullcontext(worker))
    monkeypatch.setattr(gpu.shutil, "which", lambda name: "/fixture")
    seen = []

    def engine(root, stage, method, budget, prune):
        paths = root / "raw"
        unpack(root / "input.zip", paths)
        seen.append((len(list(paths.iterdir())), method, budget, prune))
        stage("training")
        if len(seen) == 1:
            raise ValueError("invalid views")
        for name in ASSETS:
            (root / name).write_bytes(b"fixture")

    monkeypatch.setattr(gpu, "reconstruct", engine)
    id = client.post(
        "/v1/scenes", json={"name": "test scene", "budget": 40, "prune": True}
    ).json()["id"]
    scene = "/v1/scenes/" + id
    assert client.post(scene + "/submit").status_code == 422
    for i in range(3):
        assert client.put(scene + f"/media/{i}?ext=.jpg", content=b"fixture").is_success
    assert client.post(scene + "/submit").json()["stage"] == "queued"
    assert client.post(scene + "/submit").json()["stage"] == "queued"
    assert client.put(scene + "/media/0?ext=.jpg", content=b"x").status_code == 409
    assert client.get(scene + "/assets/scene.ply").status_code == 404
    node = admin.post(
        "/v1/admin/nodes", json={"name": "GPU", "origin": "http://localhost:9000"}
    ).json()["id"]
    assert admin.post("/v1/admin/nodes/" + node + "/probe").is_success

    def until(stage):
        for _ in range(80):
            api.tick()
            row = client.get("/v1/scenes").json()[0]
            if row["stage"] == stage:
                return row
            time.sleep(0.015)
        pytest.fail(f"expected {stage}")

    assert until("failed")["error"]
    assert client.post(scene + "/retry").is_success
    until("ready")
    # The pruning choice survives storage, dispatch and a retry.
    assert seen == [(3, "diverse", 40, True)] * 2
    assert client.get("/v1/scenes").json()[0]["prune"] is True
    assert client.get(scene + "/assets/scene.ply").content == b"fixture"
    assert client.get("/v1/public/" + id).status_code == 404
    public = client.put(scene + "/sharing?enabled=true").json()["path"]
    assert client.get(public).is_success
    assert client.put(scene + "/sharing?enabled=false").is_success
    assert client.get(public).status_code == 404
    assert client.patch(scene, json={"name": "renamed"}).is_success
    api.initialize()
    assert client.get("/v1/scenes").json()[0]["name"] == "renamed"
    assert client.delete(scene).is_success
    assert not (api.ROOT / id).exists()


def test_scenes_from_before_pruning_option(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setattr(api, "ROOT", tmp_path)
    old = sqlite3.connect(tmp_path / "state.sqlite")
    old.executescript("""
        CREATE TABLE scenes(id TEXT PRIMARY KEY,name TEXT,stage TEXT,error TEXT,method TEXT,budget INTEGER,
        created TEXT DEFAULT CURRENT_TIMESTAMP,run TEXT,node TEXT);
        INSERT INTO scenes(id,name,stage,method,budget) VALUES ('old','old scene','ready','diverse',80);
    """)
    old.commit()
    old.close()
    api.initialize()
    api.initialize()
    with database(tmp_path) as db:
        row = db.execute("SELECT * FROM scenes WHERE id='old'").fetchone()
        assert api.public(row)["prune"] is False


def test_recover_interrupted_worker(studio):
    _, _, worker = studio
    key = uuid4().hex
    with database(gpu.ROOT) as db:
        db.execute("INSERT INTO runs VALUES (?,?,NULL)", (key, "training"))
    with TestClient(gpu.app):
        pass
    assert worker.get("/v1/runs/" + key).json()["stage"] == "failed"


def test_selection_and_crop(tmp_path):
    from server.crop import subset

    paths = []
    for i in range(6):
        f = tmp_path / f"{i}.jpg"
        Image.new("RGB", (40, 40), (i * 35, 25, 60)).save(f)
        paths.append(f)
    assert len(select(paths, 3, "uniform")) == 3
    assert len(select(paths, 3, "diverse")) == 3
    with pytest.raises(ValueError):
        select([paths[0]] * 6, 3, "diverse")
    header = b"ply\nformat binary_little_endian 1.0\nelement vertex 2\nproperty float x\nproperty float y\nproperty float z\nproperty float opacity\nend_header\n"
    a = struct.pack("<4f", 0, 0, 0, 0.2)
    b = struct.pack("<4f", 2, 2, 2, 0.7)
    p = tmp_path / "src.ply"
    p.write_bytes(header + a + b)
    for invert, expected in ((False, a), (True, b)):
        out = tmp_path / "out.ply"
        assert subset(p, out, [-1] * 3, [1] * 3, invert) == 1
        assert out.read_bytes() == header.replace(b"vertex 2", b"vertex 1") + expected


def test_diverse_preserves_fine_detail_over_a_small_brightness_change(tmp_path):
    import numpy as np
    from PIL import ImageFilter
    from worker.pipeline import describe

    # Four-pixel stripes vanish on the comparison grid. The blurred frame is
    # slightly brighter, so novelty alone would prefer it over its sharp neighbour.
    stripes = np.tile([115] * 4 + [135] * 4, (540, 120)).astype(np.uint8)
    first, blurred, sharp, last = [tmp_path / f"{i}.png" for i in range(4)]
    Image.new("L", (80, 60), 90).save(first)
    Image.fromarray(stripes + 5).filter(ImageFilter.BoxBlur(3)).save(blurred)
    Image.fromarray(stripes).save(sharp)
    Image.new("L", (80, 60), 180).save(last)

    paths = [first, first, blurred, sharp, last, last]
    assert select(paths, 3, "diverse") == [first, sharp, last]
    assert select(paths, 3, "novel") == [first, blurred, last]
    quality, descriptor = describe(sharp)
    portrait = tmp_path / "portrait.png"
    Image.fromarray(stripes.T).save(portrait)
    assert describe(portrait)[0] == pytest.approx(quality)
    assert descriptor.shape == (72, 96)


@pytest.mark.parametrize(
    "probe",
    [
        b'{"format":{"duration":"40.0"},"streams":[{"avg_frame_rate":"0/0"}]}',
        b'{"format":{"duration":"40.0"},"streams":[{"avg_frame_rate":"N/A"}]}',
        b'{"format":{"duration":"40.0"},"streams":[{}]}',
    ],
)
def test_video_extraction_with_unknown_source_rate(tmp_path, monkeypatch, probe):
    from worker import pipeline

    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: probe)
    calls = []
    monkeypatch.setattr(pipeline, "run", lambda *args, **kwargs: calls.append(args))
    pipeline.extract_frames(tmp_path / "clip.mp4", tmp_path / "frames", 80)
    (args,) = calls
    assert args[args.index("-vf") + 1].startswith("fps=10.00000,")
    assert args[args.index("-q:v") + 1] == 2
    assert args[args.index("-frames:v") + 1] == 400


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="requires FFmpeg"
)
@pytest.mark.parametrize("rate,budget,expected", [(30, 3, 15), (30, 8, 24), (10, 8, 10)])
def test_video_sampling_respects_budget_and_frame_rates(tmp_path, rate, budget, expected):
    from worker.pipeline import extract_frames

    clip = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi",
            "-i", f"testsrc2=size=320x180:rate={rate}:duration=1",
            "-c:v", "mpeg4", clip,
        ],
        check=True,
        timeout=15,
    )
    frames = tmp_path / "frames"
    assert extract_frames(clip, frames, budget) == pytest.approx(1)
    candidates = sorted(frames.glob("*.jpg"))
    assert len(candidates) == expected
    with Image.open(candidates[-1]) as image:
        assert image.size == (320, 180)


def test_cancel_queued_attempt(studio):
    client, _, _ = studio
    scene = (
        "/v1/scenes/" + client.post("/v1/scenes", json={"name": "cancel"}).json()["id"]
    )
    client.put(scene + "/media/0?ext=.mp4", content=b"fixture").raise_for_status()
    client.post(scene + "/submit").raise_for_status()
    client.post(scene + "/cancel").raise_for_status()
    details = client.get(scene).json()
    assert details["stage"] == "canceled" and details["assets"] == []
    assert [s["stage"] for s in details["history"]] == ["queued", "canceled"]
    client.post(scene + "/retry").raise_for_status()
    assert client.get(scene).json()["stage"] == "queued"


def test_missing_media_releases_node(studio, monkeypatch):
    from contextlib import nullcontext

    client, admin, worker = studio
    monkeypatch.setattr(api, "worker_client", lambda origin: nullcontext(worker))
    monkeypatch.setattr(gpu.shutil, "which", lambda name: "/fixture")
    id = client.post("/v1/scenes", json={"name": "lost"}).json()["id"]
    client.put(f"/v1/scenes/{id}/media/0?ext=.mp4", content=b"x").raise_for_status()
    client.post(f"/v1/scenes/{id}/submit").raise_for_status()
    (api.ROOT / id / "input.zip").unlink()
    admin.post("/v1/admin/nodes", json={"name": "GPU", "origin": "http://localhost:9000"})
    api.tick()
    row = client.get(f"/v1/scenes/{id}").json()
    assert row["stage"] == "failed" and "素材" in row["error"]


def test_initial_view_from_registered_photo(tmp_path):
    from worker.pipeline import scene_geometry

    (tmp_path / "images.txt").write_text(
        "3 1 0 0 0 -2 0 0 1 0002.jpg\n\n1 1 0 0 0 0 0 0 1 0000.jpg\n\n2 1 0 0 0 -1 0 0 1 0001.jpg\n\n"
    )
    (tmp_path / "cameras.txt").write_text("1 SIMPLE_RADIAL 800 600 300 400 300 0\n")
    (tmp_path / "points3D.txt").write_text("1 1 0 5 0 0 0 0.2\n")
    camera, sectors, error = scene_geometry(tmp_path)
    assert camera == {"position": [-1, 0, 0], "target": [-1, 0, 5], "fov": 90}
    assert sum(sectors) == 3 and error == 0.2


def test_capture_limits_match_worker(studio):
    from shared.protocol import (
        IMAGE_TYPES,
        MAX_BYTES,
        MAX_FILES,
        MAX_VIDEO_SECONDS,
        MIN_IMAGES,
    )

    client, _, worker = studio
    limits = client.get("/v1/scenes/capture-limits").json()
    assert (set(limits["images"]), limits["max_files"], limits["min_images"]) == (
        IMAGE_TYPES,
        MAX_FILES,
        MIN_IMAGES,
    )
    assert (limits["max_bytes"], limits["max_video_seconds"]) == (
        MAX_BYTES,
        MAX_VIDEO_SECONDS,
    )
    assert worker.get("/v1/health").json()["max_bytes"] == MAX_BYTES


def test_upload_limit_is_configurable_but_bounded(monkeypatch):
    from shared.protocol import GIB, size_text, upload_limit

    monkeypatch.delenv("MGS_MAX_UPLOAD_BYTES", raising=False)
    assert upload_limit() == 4 * GIB
    monkeypatch.setenv("MGS_MAX_UPLOAD_BYTES", str(16 * GIB))
    assert upload_limit() == 16 * GIB
    for invalid in ("0", "-1", "4GiB", "1e9", "²"):
        monkeypatch.setenv("MGS_MAX_UPLOAD_BYTES", invalid)
        with pytest.raises(RuntimeError, match="MGS_MAX_UPLOAD_BYTES"):
            upload_limit()
    assert (size_text(4 * GIB), size_text(512 * 2**20), size_text(GIB * 3 // 2)) == (
        "4 GiB",
        "512 MiB",
        "1.5 GiB",
    )


def test_upload_over_the_configured_limit_is_refused(studio, monkeypatch):
    client, _, _ = studio
    monkeypatch.setattr(api, "MAX_BYTES", 8)
    scene = "/v1/scenes/" + client.post("/v1/scenes", json={"name": "big"}).json()["id"]
    client.put(scene + "/media/0?ext=.jpg", content=b"12345").raise_for_status()
    reply = client.put(scene + "/media/1?ext=.jpg", content=b"12345")
    assert reply.status_code == 413 and "素材总计超过" in reply.json()["detail"]
    assert list((api.ROOT / "incoming").iterdir()) == []


def test_node_with_a_smaller_limit_fails_the_scene_clearly(studio, monkeypatch):
    from contextlib import nullcontext

    client, admin, worker = studio
    monkeypatch.setattr(api, "worker_client", lambda origin: nullcontext(worker))
    monkeypatch.setattr(gpu.shutil, "which", lambda name: "/fixture")
    monkeypatch.setattr(gpu, "MAX_BYTES", 1)
    id = client.post("/v1/scenes", json={"name": "large"}).json()["id"]
    client.put(f"/v1/scenes/{id}/media/0?ext=.mp4", content=b"x" * 70000).raise_for_status()
    client.post(f"/v1/scenes/{id}/submit").raise_for_status()
    admin.post("/v1/admin/nodes", json={"name": "GPU", "origin": "http://localhost:9000"})
    api.tick()
    row = client.get(f"/v1/scenes/{id}").json()
    assert row["stage"] == "failed" and "MGS_MAX_UPLOAD_BYTES" in row["error"]
    assert list(gpu.ROOT.glob("*/input.zip")) == []


def test_probe_names_missing_tools(studio, monkeypatch):
    from contextlib import nullcontext

    _, admin, worker = studio
    monkeypatch.setattr(api, "worker_client", lambda origin: nullcontext(worker))
    monkeypatch.setattr(
        gpu.shutil, "which", lambda name: None if name == "colmap" else "/fixture"
    )
    node = admin.post(
        "/v1/admin/nodes", json={"name": "GPU", "origin": "http://localhost:9000"}
    ).json()["id"]
    reply = admin.post(f"/v1/admin/nodes/{node}/probe")
    assert reply.status_code == 502 and "colmap" in reply.json()["detail"]


def test_live_preview_reaches_phones(studio, tmp_path):
    import base64

    import numpy as np

    from worker import preview

    client, _, worker = studio
    text = tmp_path / "geometry"
    text.mkdir()
    (text / "images.txt").write_text(
        "".join(
            f"{i + 1} 1 0 0 0 {x} 0 0 1 {i:04}.jpg\n\n"
            for i, x in enumerate([-1, 0, 1])
        )
    )
    (text / "points3D.txt").write_text(
        "1 0 0 5 255 0 0 0.2\n2 1 0 6 0 255 0 0.2\n3 0 1 5 0 0 255 0.2\n"
    )
    space, cameras, xyz, rgb = preview.frame(text)
    cloud = preview.sparse_cloud(space, xyz, rgb)
    assert [c[0] for c in cameras] == [0, 1, 2]
    assert len(base64.b64decode(cloud["points"])) == 3 * preview.RECORD.itemsize
    # A PLY still being written is skipped rather than half-read.
    ply = tmp_path / "snapshot.ply"
    names = ["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2", "opacity"]
    names += ["scale_0", "scale_1", "scale_2"]
    header = "ply\nformat binary_little_endian 1.0\nelement vertex 2\n"
    header += "".join(f"property float {n}\n" for n in names) + "end_header\n"
    body = np.zeros((2, len(names)), "<f4").tobytes()
    ply.write_bytes(header.encode() + body[:-4])
    assert preview.splat_cloud(space, ply) is None
    ply.write_bytes(header.encode() + body)
    assert preview.splat_cloud(space, ply)["splats"] == 2

    key = uuid4().hex
    with database(gpu.ROOT) as db:
        db.execute("INSERT INTO runs VALUES (?,?,NULL)", (key, "poses"))
    run = gpu.ROOT / key
    run.mkdir()
    preview.publish(run, cameras=cameras, kind="sparse", **cloud)
    assert worker.get("/v1/runs/" + key).json()["preview"] == 1
    scene = uuid4().hex
    with database(api.ROOT) as db:
        db.execute(
            "INSERT INTO scenes(id,name,stage,run) VALUES (?,?,?,?)",
            (scene, "live", "poses", key),
        )
    api.relay_preview(worker, "/v1/runs/" + key, api.ROOT / scene / key, 1)
    assert client.get("/v1/scenes").json()[0]["preview"] == 1
    relayed = client.get(f"/v1/scenes/{scene}/preview/preview.json").json()
    assert relayed["count"] == 3 and relayed["kind"] == "sparse"
    assert client.get(f"/v1/scenes/{scene}/preview/views.jpg").status_code == 404


def test_same_dimensions(tmp_path):
    from worker.pipeline import same_dimensions

    uniform = tmp_path / "uniform"
    uniform.mkdir()
    for i in range(3):
        Image.new("RGB", (64, 48)).save(uniform / f"{i:04}.jpg")
    assert same_dimensions(uniform) is True

    mixed = tmp_path / "mixed"
    mixed.mkdir()
    Image.new("RGB", (64, 48)).save(mixed / "0000.jpg")
    Image.new("RGB", (48, 64)).save(mixed / "0001.jpg")
    assert same_dimensions(mixed) is False


def test_match_features_and_brush_options(tmp_path, monkeypatch):
    from worker import pipeline

    calls = []
    monkeypatch.setattr(pipeline, "run", lambda *args, **_: calls.append(args))
    db = tmp_path / "cameras.db"
    images = tmp_path / "images"

    pipeline.match_features(db, images, single_camera=True, matcher="exhaustive")
    assert "--ImageReader.single_camera" in calls[0]
    assert calls[1][:2] == ("colmap", "exhaustive_matcher")

    calls.clear()
    pipeline.match_features(db, images, single_camera=False, matcher="sequential")
    assert "--ImageReader.single_camera" not in calls[0]
    assert calls[1][:2] == ("colmap", "sequential_matcher")

    calls.clear()
    pipeline.match_features(db, images, wide=True)
    assert "--SiftExtraction.estimate_affine_shape" in calls[0]
    assert "--FeatureMatching.guided_matching" in calls[1]

    with pytest.raises(ValueError):
        pipeline.match_features(db, images, matcher="invalid")

    for name in (
        "MGS_MAX_RESOLUTION",
        "MGS_MAX_SPLATS",
        "MGS_OPAC_LOSS_WEIGHT",
        "MGS_REFINE_EVERY",
    ):
        monkeypatch.delenv(name, raising=False)
    assert pipeline.DEFAULT_STEPS == 5000
    args, cfg = pipeline.brush_options(pipeline.DEFAULT_STEPS, 64, 1000, tmp_path)
    assert cfg == {
        "steps": 5000,
        "max_resolution": 1200,
        "max_splats": 500000,
        "opac_loss_weight": None,
        "refine_every": None,
    }
    assert "--opac-loss-weight" not in args
    assert "--refine-every" not in args

    monkeypatch.setenv("MGS_MAX_RESOLUTION", "1600")
    monkeypatch.setenv("MGS_MAX_SPLATS", "1000000")
    monkeypatch.setenv("MGS_OPAC_LOSS_WEIGHT", "1e-5")
    monkeypatch.setenv("MGS_REFINE_EVERY", "auto")
    args, cfg = pipeline.brush_options(15000, 64, 3000, tmp_path)
    assert cfg == {
        "steps": 15000,
        "max_resolution": 1600,
        "max_splats": 1000000,
        "opac_loss_weight": 1e-5,
        "refine_every": 64,
    }
    assert "--opac-loss-weight" in args and "--refine-every" in args

    monkeypatch.setenv("MGS_REFINE_EVERY", "120")
    _, cfg = pipeline.brush_options(5000, 64, 1000, tmp_path)
    assert cfg["refine_every"] == 120


def test_register_views_retries_with_wide_sift(tmp_path, monkeypatch):
    from worker import pipeline

    def write_model(sparse, size):
        (sparse / "0").mkdir()
        (sparse / "0" / "images.bin").write_bytes(size.to_bytes(8, "little"))

    registered = {"sparse": 70, "sparse-wide": 78}
    tried = []

    def fake_run(*args, **_):
        if args[1] == "mapper":
            sparse = Path(args[-1])
            tried.append(sparse.name)
            write_model(sparse, registered[sparse.name])

    monkeypatch.setattr(pipeline, "run", fake_run)
    options = {"single_camera": True, "matcher": "exhaustive"}
    for name in "abcd":
        (tmp_path / name).mkdir()

    monkeypatch.delenv("MGS_WIDE_SIFT", raising=False)
    db, models, wide = pipeline.register_views(tmp_path / "a", tmp_path, 80, **options)
    assert tried == ["sparse", "sparse-wide"] and wide and db.name == "cameras-wide.db"
    assert pipeline.model_size(models[0]) == 78

    tried.clear()
    registered["sparse"] = 79
    *_, wide = pipeline.register_views(tmp_path / "b", tmp_path, 80, **options)
    assert tried == ["sparse"] and not wide

    tried.clear()
    registered["sparse"] = 70
    monkeypatch.setenv("MGS_WIDE_SIFT", "0")
    *_, wide = pipeline.register_views(tmp_path / "c", tmp_path, 80, **options)
    assert tried == ["sparse"] and not wide

    monkeypatch.setenv("MGS_WIDE_SIFT", "yes")
    with pytest.raises(ValueError):
        pipeline.register_views(tmp_path / "d", tmp_path, 80, **options)


def test_effective_cpus_and_colmap_mapper_gpu_tuning(tmp_path, monkeypatch):
    from worker import pipeline

    # Respect cgroup v2 hierarchy via /proc/self/cgroup (taking tightest ancestor quota)
    monkeypatch.delenv("MGS_THREADS", raising=False)
    monkeypatch.setattr(pipeline.os, "sched_getaffinity", lambda _pid: set(range(128)), raising=False)
    cg_root = tmp_path / "cgroup"
    slice_dir = cg_root / "system.slice" / "worker.service"
    slice_dir.mkdir(parents=True)
    (cg_root / "system.slice" / "cpu.max").write_text("1400000 100000\n")
    (slice_dir / "cpu.max").write_text("max 100000\n")
    proc_cg = tmp_path / "proc_cgroup"
    proc_cg.write_text("0::/system.slice/worker.service\n")
    assert (
        pipeline.effective_cpus(
            cgroup_v1_quota=tmp_path / "none",
            cgroup_v1_period=tmp_path / "none",
            proc_cgroup=proc_cg,
            cgroup_root=cg_root,
        )
        == 14
    )

    # Fall back to cgroup v1 quota/period when v2 is absent
    v1_quota = tmp_path / "cfs_quota_us"
    v1_period = tmp_path / "cfs_period_us"
    v1_quota.write_text("600000\n")
    v1_period.write_text("100000\n")
    assert (
        pipeline.effective_cpus(
            cgroup_v2=tmp_path / "missing_v2",
            cgroup_v1_quota=v1_quota,
            cgroup_v1_period=v1_period,
        )
        == 6
    )

    # MGS_THREADS overrides cgroup detection; non-positive or non-integer values fail clearly
    monkeypatch.setenv("MGS_THREADS", "4")
    assert pipeline.effective_cpus(cgroup_v2=tmp_path / "missing_v2") == 4
    for bad in ("0", "-2", "four"):
        monkeypatch.setenv("MGS_THREADS", bad)
        with pytest.raises(ValueError, match="MGS_THREADS"):
            pipeline.effective_cpus(cgroup_v2=tmp_path / "missing_v2")
    monkeypatch.delenv("MGS_THREADS", raising=False)

    # colmap_command_flags parses --Section.option flags and rejects non-zero exit codes
    pipeline.colmap_command_flags.cache_clear()
    monkeypatch.setattr(pipeline.shutil, "which", lambda name: "/usr/bin/colmap" if name == "colmap" else None)

    def fake_help(cmd, **_kwargs):
        if cmd[1] == "mapper":
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="  --Mapper.num_threads arg (=-1)\n  --Mapper.ba_use_gpu arg (=0)\n",
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Unknown command --Fake.opt\n")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_help)
    assert pipeline.colmap_command_flags("mapper") == frozenset({"--Mapper.num_threads", "--Mapper.ba_use_gpu"})
    assert pipeline.colmap_command_flags("global_mapper") == frozenset()
    pipeline.colmap_command_flags.cache_clear()

    # End-to-end wiring through solve_poses -> match_features + mapper (flags, ordering, and thread_env)
    flag_table = {
        "feature_extractor": frozenset({"--FeatureExtraction.num_threads"}),
        "exhaustive_matcher": frozenset({"--FeatureMatching.num_threads"}),
        "mapper": frozenset(
            {
                "--Mapper.num_threads",
                "--Mapper.ba_use_gpu",
                "--Mapper.ba_global_ignore_redundant_points3D",
            }
        ),
        "global_mapper": frozenset(
            {
                "--GlobalMapper.num_threads",
                "--GlobalMapper.gp_use_gpu",
                "--GlobalMapper.ba_ceres_use_gpu",
            }
        ),
    }
    monkeypatch.setattr(pipeline, "colmap_command_flags", lambda sub: flag_table.get(sub, frozenset()))
    monkeypatch.setattr(pipeline, "has_cuda_gpu", lambda: True)
    monkeypatch.setenv("MGS_THREADS", "14")
    monkeypatch.delenv("MGS_MAPPER", raising=False)
    monkeypatch.delenv("MGS_BA_GPU", raising=False)

    recorded = []
    monkeypatch.setattr(pipeline, "run", lambda *args, **kwargs: recorded.append((args, kwargs.get("env"))))
    run_root = tmp_path / "pose_run"
    run_root.mkdir()
    pipeline.solve_poses(run_root, tmp_path / "images", single_camera=True, matcher="exhaustive", wide=False)
    assert [args[1] for args, _ in recorded] == ["feature_extractor", "exhaustive_matcher", "mapper"]
    assert recorded[0][0][recorded[0][0].index("--FeatureExtraction.num_threads") + 1] == "14"
    assert recorded[1][0][recorded[1][0].index("--FeatureMatching.num_threads") + 1] == "14"
    mapper_args, mapper_env = recorded[2]
    assert mapper_args[-2:] == ("--output_path", run_root / "sparse")
    assert "--Mapper.num_threads" in mapper_args and mapper_args[mapper_args.index("--Mapper.num_threads") + 1] == "14"
    assert "--Mapper.ba_use_gpu" in mapper_args and mapper_args[mapper_args.index("--Mapper.ba_use_gpu") + 1] == "1"
    assert "--Mapper.ba_global_ignore_redundant_points3D" in mapper_args
    assert all(env["OMP_NUM_THREADS"] == "14" and env["OPENBLAS_NUM_THREADS"] == "14" for _, env in recorded)

    # MGS_BA_GPU=0 explicitly disables GPU BA while keeping thread cap
    monkeypatch.setenv("MGS_BA_GPU", "0")
    sub, opts = pipeline.mapper_options(8)
    assert sub == "mapper"
    assert opts[opts.index("--Mapper.ba_use_gpu") + 1] == "0"
    assert opts[:2] == ["--Mapper.num_threads", "8"]

    # MGS_MAPPER=global selects COLMAP 4.2 global_mapper with GPU positioning & GPU Ceres BA
    monkeypatch.setenv("MGS_MAPPER", "global")
    monkeypatch.setenv("MGS_BA_GPU", "1")
    sub, opts = pipeline.mapper_options(14)
    assert sub == "global_mapper"
    assert opts == [
        "--GlobalMapper.num_threads",
        "14",
        "--GlobalMapper.gp_use_gpu",
        "1",
        "--GlobalMapper.ba_ceres_use_gpu",
        "1",
    ]

    # Unsupported global_mapper or forced MGS_BA_GPU=1 without flag raise clear errors
    monkeypatch.setattr(pipeline, "colmap_command_flags", lambda _sub: frozenset())
    with pytest.raises(ValueError, match="global_mapper"):
        pipeline.mapper_options(14)
    monkeypatch.setenv("MGS_MAPPER", "incremental")
    with pytest.raises(ValueError, match="ba_use_gpu"):
        pipeline.mapper_options(14)

    # Invalid MGS_MAPPER / MGS_BA_GPU fail cleanly
    monkeypatch.setenv("MGS_MAPPER", "bogus")
    with pytest.raises(ValueError):
        pipeline.mapper_options(14)
    monkeypatch.setenv("MGS_MAPPER", "incremental")
    monkeypatch.setenv("MGS_BA_GPU", "maybe")
    with pytest.raises(ValueError):
        pipeline.mapper_options(14)


def test_package_encodes_on_configured_device(tmp_path, monkeypatch):
    from worker import pipeline

    calls = []

    def fake_run(*args):
        calls.append(args)
        output = args[-1]
        if output.suffix == ".html":
            output.write_text("createViewer({ container: document.body, settings, ...options });")

    monkeypatch.setattr(pipeline, "run", fake_run)
    monkeypatch.setattr(pipeline, "splat_transform", lambda: "splat-transform")

    def devices():
        return [c[c.index("-g") + 1] if "-g" in c else None for c in calls]

    monkeypatch.delenv("MGS_SPLAT_GPU", raising=False)
    pipeline.package(tmp_path, {}, "brush")
    assert devices() == ["cpu", "cpu", None, "cpu"]

    calls.clear()
    monkeypatch.setenv("MGS_SPLAT_GPU", "1")
    pipeline.package(tmp_path, {}, "brush")
    assert devices() == ["1", "1", None, "1"]


def test_pup_pruning_replaces_scene(tmp_path, monkeypatch):
    from worker import pipeline

    def ply(path, count):
        path.write_bytes(f"ply\nelement vertex {count}\nend_header\n".encode())

    root = tmp_path / "run"
    dataset = root / "dataset"
    (dataset / "images").mkdir(parents=True)
    (dataset / "sparse").mkdir()
    (dataset / "sparse" / "images.bin").write_bytes(b"")
    ply(root / "scene.ply", 1000)
    repo = tmp_path / "pup"
    repo.mkdir()
    (repo / "prune_finetune.py").write_text("")
    calls = []

    def fake_run(*args, cwd=None):
        calls.append(args)
        flag = dict(zip(args, args[1:]))
        scene, start = Path(flag["-s"]), Path(flag["--start_pointcloud"])
        # PUP's own layout assumptions: COLMAP model under sparse/0, start step in the folder name.
        assert (scene / "sparse" / "0" / "images.bin").is_file()
        assert (scene / "images").is_dir()
        assert start.parent.name == "iteration_30000" and start.is_file()
        end = flag["--save_iterations"]
        assert end == 31000  # PUP resumes at 30000 and fine-tunes 1000 steps
        out = Path(flag["-m"]) / "point_cloud" / f"iteration_{end}" / "point_cloud.ply"
        out.parent.mkdir(parents=True)
        ply(out, 200)

    monkeypatch.setattr(pipeline, "run", fake_run)
    monkeypatch.setenv("MGS_PUP_DIR", str(repo))
    monkeypatch.setenv("MGS_PUP_PYTHON", sys.executable)
    monkeypatch.delenv("MGS_PUP_PERCENT", raising=False)

    result = pipeline.prune_with_pup(root, dataset)
    assert result == {"method": "pup", "percent": 0.8, "finetune_steps": 1000, "splats_before": 1000}
    assert pipeline.ply_vertex_count(root / "scene.ply") == 200
    assert not (root / "pruning").exists()
    assert calls[0][1] == repo / "prune_finetune.py"

    monkeypatch.delenv("MGS_PUP_DIR")
    with pytest.raises(ValueError):
        pipeline.prune_with_pup(root, dataset)


def test_pruned_scenes_train_longer(monkeypatch):
    from worker import pipeline

    monkeypatch.delenv("MGS_STEPS", raising=False)
    monkeypatch.delenv("MGS_PRUNE_STEPS", raising=False)
    assert pipeline.training_steps(prune=False) == 5000
    assert pipeline.training_steps(prune=True) == 15000
    monkeypatch.setenv("MGS_STEPS", "7000")
    monkeypatch.setenv("MGS_PRUNE_STEPS", "20000")
    assert pipeline.training_steps(prune=False) == 7000
    assert pipeline.training_steps(prune=True) == 20000


def test_prune_without_pup_fails_fast_with_actionable_error(studio, monkeypatch):
    from worker import pipeline

    _, _, worker = studio
    monkeypatch.delenv("MGS_PUP_DIR", raising=False)
    monkeypatch.delenv("MGS_PUP_PYTHON", raising=False)
    monkeypatch.setattr(
        pipeline,
        "unpack",
        lambda *a, **kw: pytest.fail("unpack must not run when pruning is unavailable"),
    )

    run_id = uuid4()
    reply = worker.put(f"/v1/runs/{run_id}?prune=true", content=b"not-even-unpacked")
    assert reply.status_code == 200

    state = None
    for _ in range(40):
        state = worker.get(f"/v1/runs/{run_id}").json()
        if state["stage"] == "failed":
            break
        time.sleep(0.02)
    assert state and state["stage"] == "failed"
    assert "剪枝" in (state["error"] or "")
    assert "MGS_PUP_DIR" in (state["error"] or "")


def test_keep_runs_debug_switch(studio, monkeypatch):
    _, _, worker = studio
    kept_id = uuid4()
    removed_id = uuid4()
    for run_id in (kept_id, removed_id):
        (gpu.ROOT / run_id.hex).mkdir()
        with database(gpu.ROOT) as db:
            db.execute("INSERT INTO runs VALUES (?,?,NULL)", (run_id.hex, "ready"))

    monkeypatch.setenv("MGS_KEEP_RUNS", "1")
    reply = worker.delete(f"/v1/runs/{kept_id}")
    assert reply.status_code == 200 and reply.json() == {"removed": False, "kept": True}
    assert (gpu.ROOT / kept_id.hex).is_dir()
    assert worker.get(f"/v1/runs/{kept_id}").status_code == 404

    monkeypatch.delenv("MGS_KEEP_RUNS")
    reply = worker.delete(f"/v1/runs/{removed_id}")
    assert reply.status_code == 200 and reply.json() == {"removed": True}
    assert not (gpu.ROOT / removed_id.hex).exists()
