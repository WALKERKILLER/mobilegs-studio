"""Tests for SSH compute node provisioning, tunnel lifecycle, worker telemetry, and admin scene parity."""

import io
import json
import os
import sqlite3
import stat
import subprocess
import tarfile
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server import api, ssh_nodes
from shared.protocol import ASSETS, MAX_BYTES, PROTOCOL, database
from worker import api as worker_api

ADMIN = {"Authorization": "Bearer admin-secret"}
CLIENT = {"Authorization": "Bearer client-secret"}


class _CaptureWriter:
    def __init__(self):
        self.chunks: list[str] = []
        self.closed = False

    def write(self, text: str):
        self.chunks.append(text)
        return len(text)

    def close(self):
        self.closed = True


@pytest.fixture
def admin_studio(tmp_path, monkeypatch):
    monkeypatch.setenv("MGS_CLIENT_KEY", "client-secret")
    monkeypatch.setenv("MGS_ADMIN_KEY", "admin-secret")
    monkeypatch.setenv("MGS_WORKER_KEY", "worker-secret")
    monkeypatch.delenv("MGS_NODE_KEYS", raising=False)
    monkeypatch.setattr(api, "ROOT", tmp_path / "api")
    monkeypatch.setattr(worker_api, "ROOT", tmp_path / "worker")
    monkeypatch.setattr(api, "session_keys", {})
    monkeypatch.setattr(api, "ssh_manager", ssh_nodes.SshNodeManager())
    api.initialize()
    return TestClient(api.app), tmp_path / "api"


def test_legacy_nodes_table_migrates_without_losing_rows(tmp_path, monkeypatch):
    root = tmp_path / "legacy-api"
    root.mkdir()
    with sqlite3.connect(root / "state.sqlite") as db:
        db.executescript(
            """
            CREATE TABLE nodes(id TEXT PRIMARY KEY,name TEXT,origin TEXT UNIQUE,enabled INTEGER);
            INSERT INTO nodes VALUES ('n1','Lab 4090','http://127.0.0.1:9000',1);
            """
        )
    monkeypatch.setattr(api, "ROOT", root)
    monkeypatch.setenv("MGS_ADMIN_KEY", "admin-secret")
    monkeypatch.setattr(api, "session_keys", {})
    monkeypatch.setattr(api, "ssh_manager", ssh_nodes.SshNodeManager())
    api.initialize()

    client = TestClient(api.app)
    res = client.get("/v1/admin/nodes", headers=ADMIN)
    assert res.status_code == 200
    (node,) = res.json()
    assert node["id"] == "n1"
    assert node["transport"] == "direct"
    assert node["ssh"] is None
    assert node["enabled"] is True


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "Missing SSH", "transport": "ssh"},
        {"name": "Bad Host Flag", "transport": "ssh", "ssh": {"host": "-oProxyCommand=id", "port": 22, "user": "root"}},
        {"name": "Bad Host Shell", "transport": "ssh", "ssh": {"host": "gpu.example.com;rm -rf /", "port": 22, "user": "root"}},
        {"name": "Bad User Flag", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 22, "user": "-root"}},
        {"name": "Bad Dir Traversal", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 22, "user": "root", "remote_dir": "/tmp/../etc"}},
        {"name": "Bad Dir Root", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 22, "user": "root", "remote_dir": "/"}},
        {"name": "Bad Dir Home", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 22, "user": "root", "remote_dir": "~"}},
        {"name": "Bad Dir Other Home", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 22, "user": "root", "remote_dir": "~other/worker"}},
        {"name": "Bad Key Flag", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 22, "user": "root", "key_path": "-oProxyCommand=id"}},
        {"name": "Bad Key Newline", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 22, "user": "root", "key_path": "/tmp/k\nid"}},
        {"name": "Bad Key Other Home", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 22, "user": "root", "key_path": "~other/.ssh/id_ed25519"}},
        {"name": "Bad GPU", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 22, "user": "root", "gpu_index": "0;id"}},
        {"name": "Bad Port", "transport": "ssh", "ssh": {"host": "gpu.example.com", "port": 70000, "user": "root"}},
    ],
)
def test_ssh_node_rejects_malformed_or_injectable_parameters(admin_studio, payload):
    client, _ = admin_studio
    res = client.post("/v1/admin/nodes", headers=ADMIN, json=payload)
    assert res.status_code == 422


def test_build_worker_bundle_contains_required_runtime_files():
    raw = ssh_nodes.build_worker_bundle()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        names = set(tar.getnames())
    for required in (
        "requirements.txt",
        "scripts/bootstrap-worker.sh",
        "shared/protocol.py",
        "worker/api.py",
        "worker/pipeline.py",
        "worker/preview.py",
    ):
        assert required in names


def test_real_ssh_auth_hardening_and_tunnel_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("MGS_ADMIN_KEY", "top-secret-admin")
    monkeypatch.setenv("MGS_CLIENT_KEY", "top-secret-client")
    key_file = tmp_path / "id_ed25519"
    key_file.write_text("dummy-private-key")
    cfg = ssh_nodes.SshConfig(
        host="10.0.0.9",
        port=2222,
        user="ubuntu",
        key_path=str(key_file),
        remote_port=9000,
        local_port=19421,
    )
    password = "ephemeral-ssh-password-123"
    args, env, ephemeral = ssh_nodes._prepare_ssh_auth(cfg, password)
    try:
        assert "-F" in args and "/dev/null" in args
        assert "StrictHostKeyChecking=accept-new" in args
        assert "ForwardAgent=no" in args
        assert "ForwardX11=no" in args
        assert "PermitLocalCommand=no" in args
        assert "IdentitiesOnly=yes" in args
        assert "MGS_ADMIN_KEY" not in env
        assert "MGS_CLIENT_KEY" not in env
        assert password not in json.dumps(env)
        assert len(ephemeral) == 2
        pass_path, askpass_path = ephemeral
        assert stat.S_IMODE(os.stat(pass_path).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(askpass_path).st_mode) == 0o700
        assert env["SSH_ASKPASS"] == str(askpass_path)
    finally:
        ssh_nodes._cleanup_paths(ephemeral)
    assert not any(p.exists() for p in ephemeral)

    # Local port already in use must fail fast before spawning ssh
    mgr = ssh_nodes.SshNodeManager()
    monkeypatch.setattr(ssh_nodes, "_port_open", lambda port, timeout=0.25: True)
    with pytest.raises(RuntimeError, match="已被占用"):
        mgr.start_tunnel("n-busy", cfg)

    # Real start_tunnel -> tunnel_active -> close_all lifecycle with mocked Popen boundary
    port_ready = {"open": False}
    killed_pids: list[int] = []
    spawned_cmds: list[list[str]] = []
    spawned_ephemeral: list[Path] = []

    class FakeTunnelProc:
        def __init__(self, cmd, **kwargs):
            spawned_cmds.append(cmd)
            if "SSH_ASKPASS" in kwargs.get("env", {}):
                spawned_ephemeral.append(Path(kwargs["env"]["SSH_ASKPASS"]))
            self.pid = 424242
            self._rc = None
            self.stderr = io.StringIO("")
            port_ready["open"] = True

        def poll(self):
            return self._rc

        def wait(self, timeout=None):
            self._rc = 0
            return 0

    def fake_killpg(pid, sig):
        killed_pids.append(pid)

    monkeypatch.setattr(ssh_nodes, "_port_open", lambda port, timeout=0.25: port_ready["open"])
    monkeypatch.setattr(ssh_nodes.subprocess, "Popen", FakeTunnelProc)
    monkeypatch.setattr(ssh_nodes.os, "killpg", fake_killpg)

    local_port = mgr.start_tunnel("n-live", cfg, password=password)
    assert local_port == 19421
    assert mgr.tunnel_active("n-live") is True
    assert spawned_cmds and "-L" in spawned_cmds[0]
    assert f"127.0.0.1:19421:127.0.0.1:9000" in spawned_cmds[0]
    # Ephemeral askpass/password files are cleaned immediately after tunnel binds
    assert spawned_ephemeral and not spawned_ephemeral[0].exists()

    mgr.close_all()
    assert mgr.tunnel_active("n-live") is False
    assert 424242 in killed_pids


def test_ssh_node_secrets_never_persist_or_leak_and_concurrent_provision_safe(admin_studio, monkeypatch):
    client, root = admin_studio
    ssh_password = "super-secret-ssh-password-999"
    worker_key = "super-secret-worker-key-888"

    created = client.post(
        "/v1/admin/nodes",
        headers=ADMIN,
        json={
            "name": "AutoDL 4090 #0",
            "transport": "ssh",
            "credential": worker_key,
            "ssh": {
                "host": "connect.westb.seetacloud.com",
                "port": 31245,
                "user": "root",
                "gpu_index": "0",
                "remote_port": 9000,
                "remote_dir": "~/mobilegs-worker",
            },
        },
    )
    assert created.status_code == 201
    node_id = created.json()["id"]
    origin = created.json()["origin"]
    assert origin.startswith("http://127.0.0.1:")

    gate = threading.Event()
    recorded_cmds: list[list[str]] = []
    recorded_envs: list[dict[str, str]] = []
    recorded_stdin: list[str] = []

    def fake_run(cmd, **kwargs):
        recorded_cmds.append(cmd)
        recorded_envs.append(kwargs.get("env") or {})
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    class FakePopen:
        def __init__(self, cmd, **kwargs):
            recorded_cmds.append(cmd)
            recorded_envs.append(kwargs.get("env") or {})
            self.pid = 99999
            self._rc = None
            self.stdin = _CaptureWriter()
            self._lines = [
                f"[bootstrap] using password={ssh_password} key={worker_key}\n",
                "[bootstrap] Worker healthy\n",
            ]
            self.stdout = self._iter_lines()

        def _iter_lines(self):
            gate.wait(timeout=5)
            recorded_stdin.extend(self.stdin.chunks)
            for line in self._lines:
                yield line

        def poll(self):
            return self._rc

        def wait(self, timeout=None):
            self._rc = 0
            return 0

    monkeypatch.setattr(ssh_nodes.subprocess, "run", fake_run)
    monkeypatch.setattr(ssh_nodes.subprocess, "Popen", FakePopen)
    stopped = []
    started = []
    monkeypatch.setattr(
        api.ssh_manager,
        "start_tunnel",
        lambda nid, cfg, password=None: started.append((nid, cfg.local_port)) or cfg.local_port,
    )
    monkeypatch.setattr(
        api.ssh_manager,
        "stop_tunnel",
        lambda nid: stopped.append(nid),
    )

    prov1 = client.post(
        f"/v1/admin/nodes/{node_id}/provision",
        headers=ADMIN,
        json={"ssh_password": ssh_password, "credential": worker_key},
    )
    assert prov1.status_code == 200
    assert prov1.json()["status"] == "running"

    # Second concurrent provision request must return immediately (no lock deadlock)
    # and edit/delete must be rejected with 409 while provisioning is running
    prov2 = client.post(
        f"/v1/admin/nodes/{node_id}/provision",
        headers=ADMIN,
        json={"ssh_password": ssh_password, "credential": worker_key},
    )
    assert prov2.status_code == 200
    assert prov2.json()["status"] == "running"
    assert client.delete(f"/v1/admin/nodes/{node_id}", headers=ADMIN).status_code == 409

    gate.set()

    state = None
    for _ in range(60):
        state = client.get(f"/v1/admin/nodes/{node_id}/provision", headers=ADMIN).json()
        if state["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.05)
    assert state and state["status"] == "succeeded"
    assert started and started[0][0] == node_id

    # Worker key went over stdin, never in argv or child env
    assert "".join(recorded_stdin).strip() == worker_key
    assert all(worker_key not in " ".join(cmd) for cmd in recorded_cmds)
    assert all(ssh_password not in " ".join(cmd) for cmd in recorded_cmds)
    assert all(worker_key not in json.dumps(e) for e in recorded_envs)
    # The provisioned node accepts every archive this API lets a scene upload
    assert any(
        f"--max-upload-bytes {MAX_BYTES}" in " ".join(cmd) for cmd in recorded_cmds
    )
    assert all(ssh_password not in json.dumps(e) for e in recorded_envs)

    # Logs must mask both SSH password and worker bearer token
    joined_logs = "\n".join(state["logs"])
    assert ssh_password not in joined_logs
    assert worker_key not in joined_logs
    assert "***" in joined_logs

    # Verify raw SQLite file never contains secrets even after provision & tunnel
    raw_db = (root / "state.sqlite").read_bytes()
    assert worker_key.encode() not in raw_db
    assert ssh_password.encode() not in raw_db

    # Node listing never exposes secrets
    nodes_resp = client.get("/v1/admin/nodes", headers=ADMIN).json()
    assert len(nodes_resp) == 1
    assert worker_key not in json.dumps(nodes_resp)
    assert nodes_resp[0]["has_credential"] is True

    # Busy node cannot be deleted or structurally modified, but enabled toggle works
    with database(root) as db:
        db.execute(
            "INSERT INTO scenes(id,name,stage,method,budget,prune,run,node) VALUES ('s1','Busy','training','diverse',80,0,'r1',?)",
            (node_id,),
        )
    assert client.delete(f"/v1/admin/nodes/{node_id}", headers=ADMIN).status_code == 409
    assert (
        client.put(
            f"/v1/admin/nodes/{node_id}",
            headers=ADMIN,
            json={
                "name": "AutoDL 4090 #0",
                "transport": "ssh",
                "ssh": {"host": "other.host", "port": 22, "user": "root"},
            },
        ).status_code
        == 409
    )
    assert (
        client.put(
            f"/v1/admin/nodes/{node_id}",
            headers=ADMIN,
            json={
                "name": "AutoDL 4090 #0",
                "enabled": False,
                "transport": "ssh",
                "ssh": {
                    "host": "connect.westb.seetacloud.com",
                    "port": 31245,
                    "user": "root",
                    "gpu_index": "0",
                    "remote_port": 9000,
                    "remote_dir": "~/mobilegs-worker",
                },
            },
        ).status_code
        == 200
    )

    # Once scene finishes, delete succeeds and tears down tunnel + in-memory key
    with database(root) as db:
        db.execute("UPDATE scenes SET stage='canceled' WHERE id='s1'")
    assert client.delete(f"/v1/admin/nodes/{node_id}", headers=ADMIN).status_code == 200
    assert node_id in stopped
    assert origin not in api.session_keys


def test_edit_node_preserves_local_port_evicts_stale_key_and_checks_port_collision(admin_studio, monkeypatch):
    client, _ = admin_studio
    monkeypatch.setenv("MGS_NODE_KEYS", json.dumps({"http://127.0.0.1:19555": "env-secret"}))

    # Colliding explicit local_port with MGS_NODE_KEYS must return 409
    collision = client.post(
        "/v1/admin/nodes",
        headers=ADMIN,
        json={
            "name": "Port Clash",
            "transport": "ssh",
            "ssh": {"host": "10.0.0.5", "port": 22, "user": "ubuntu", "local_port": 19555},
        },
    )
    assert collision.status_code == 409

    created = client.post(
        "/v1/admin/nodes",
        headers=ADMIN,
        json={
            "name": "GPU-1",
            "transport": "ssh",
            "credential": "initial-worker-secret",
            "ssh": {"host": "10.0.0.5", "port": 22, "user": "ubuntu"},
        },
    ).json()
    node_id = created["id"]
    origin = created["origin"]
    listed_before = [n for n in client.get("/v1/admin/nodes", headers=ADMIN).json() if n["id"] == node_id][0]
    allocated_port = listed_before["ssh"]["local_port"]
    assert api.session_keys[origin] == "initial-worker-secret"

    # Editing SSH host without explicit local_port preserves allocated_port and evicts stale session key
    edited = client.put(
        f"/v1/admin/nodes/{node_id}",
        headers=ADMIN,
        json={
            "name": "GPU-1 Migrated",
            "transport": "ssh",
            "ssh": {"host": "10.0.0.6", "port": 22, "user": "ubuntu"},
        },
    )
    assert edited.status_code == 200
    listed_after = [n for n in client.get("/v1/admin/nodes", headers=ADMIN).json() if n["id"] == node_id][0]
    assert listed_after["ssh"]["local_port"] == allocated_port
    assert origin not in api.session_keys


def test_direct_node_rejects_ssh_only_endpoints_and_tunnel_and_probe_work(admin_studio, monkeypatch):
    client, _ = admin_studio
    direct_id = client.post(
        "/v1/admin/nodes",
        headers=ADMIN,
        json={"name": "Local", "origin": "http://127.0.0.1:9000", "credential": "worker-secret"},
    ).json()["id"]
    assert client.post(f"/v1/admin/nodes/{direct_id}/provision", headers=ADMIN, json={}).status_code == 400
    assert client.post(f"/v1/admin/nodes/{direct_id}/tunnel", headers=ADMIN, json={"action": "connect"}).status_code == 400

    # Mock worker_client to verify /probe forwards GPU & busy telemetry
    from contextlib import nullcontext

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "protocol": PROTOCOL,
                "trainer": "brush",
                "missing": [],
                "pruning": False,
                "busy": True,
                "active_run": "run-xyz",
                "splat_gpu": "0",
                "gpu": {"name": "RTX 4090", "memory_total_mb": 24564, "memory_used_mb": 4096, "utilization": 85},
            }

    class FakeClient:
        def get(self, *a, **kw):
            return FakeResp()

    monkeypatch.setattr(api, "worker_client", lambda origin: nullcontext(FakeClient()))
    probe_res = client.post(f"/v1/admin/nodes/{direct_id}/probe", headers=ADMIN)
    assert probe_res.status_code == 200
    probed = probe_res.json()
    assert probed["connected"] is True
    assert probed["busy"] is True
    assert probed["active_run"] == "run-xyz"
    assert probed["splat_gpu"] == "0"
    assert probed["gpu"]["name"] == "RTX 4090"

    ssh_id = client.post(
        "/v1/admin/nodes",
        headers=ADMIN,
        json={
            "name": "Remote SSH",
            "transport": "ssh",
            "ssh": {"host": "10.0.0.5", "port": 22, "user": "ubuntu"},
        },
    ).json()["id"]
    monkeypatch.setattr(api.ssh_manager, "start_tunnel", lambda nid, cfg, password=None: cfg.local_port)
    monkeypatch.setattr(api.ssh_manager, "stop_tunnel", lambda nid: None)
    assert client.post(
        f"/v1/admin/nodes/{ssh_id}/tunnel",
        headers=ADMIN,
        json={"action": "connect"},
    ).json()["tunnel_active"] is True
    assert client.post(
        f"/v1/admin/nodes/{ssh_id}/tunnel",
        headers=ADMIN,
        json={"action": "disconnect"},
    ).json()["tunnel_active"] is False


def test_worker_health_reports_gpu_and_busy_telemetry(monkeypatch):
    monkeypatch.setenv("MGS_WORKER_KEY", "worker-secret")
    monkeypatch.setattr(
        worker_api,
        "gpu_info",
        lambda: {"name": "RTX 4090", "memory_total_mb": 24564, "memory_used_mb": 1024, "utilization": 12},
    )
    client = TestClient(worker_api.app)
    res = client.get("/v1/health", headers={"Authorization": "Bearer worker-secret"})
    assert res.status_code == 200
    body = res.json()
    assert body["gpu"]["name"] == "RTX 4090"
    assert body["busy"] is False
    assert body["active_run"] is None
    assert "splat_gpu" in body


def test_admin_scene_upload_preview_assets_sharing_and_mobile_isolation(admin_studio):
    client, root = admin_studio
    # Client bearer token must be rejected on all admin routes
    assert client.get("/v1/admin/capture-limits", headers=CLIENT).status_code == 401
    assert client.get("/v1/admin/nodes", headers=CLIENT).status_code == 401
    assert client.post("/v1/admin/scenes", headers=CLIENT, json={"name": "Nope"}).status_code == 401

    assert client.get("/v1/admin/capture-limits", headers=ADMIN).status_code == 200

    # Create, upload 3 images, and submit via /v1/admin
    scene_id = client.post(
        "/v1/admin/scenes",
        headers=ADMIN,
        json={"name": "Console Upload", "method": "diverse", "budget": 60, "prune": False},
    ).json()["id"]
    for i in range(3):
        r = client.put(
            f"/v1/admin/scenes/{scene_id}/media/{i}?ext=.jpg",
            headers=ADMIN,
            content=b"\xff\xd8\xff\xd9",
        )
        assert r.status_code == 200
    assert client.post(f"/v1/admin/scenes/{scene_id}/submit", headers=ADMIN).json()["stage"] == "queued"

    # Assign a node and publish live preview + finished assets on disk
    node_id = client.post(
        "/v1/admin/nodes",
        headers=ADMIN,
        json={"name": "GPU-A", "origin": "http://127.0.0.1:9001"},
    ).json()["id"]
    with database(root) as db:
        run_id = db.execute("SELECT run FROM scenes WHERE id=?", (scene_id,)).fetchone()["run"]
        db.execute("UPDATE scenes SET node=?, stage='training' WHERE id=?", (node_id, scene_id))
    run_dir = root / scene_id / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "preview.json").write_text(json.dumps({"rev": 2, "kind": "sparse", "views": 3}))
    (run_dir / "views.jpg").write_bytes(b"jpg-sheet")

    # Mobile client must NOT see node assignment or origin on list or detail; admin DOES
    mobile_list = client.get("/v1/scenes", headers=CLIENT).json()
    assert "node" not in mobile_list[0]
    assert "origin" not in mobile_list[0]
    mobile_detail = client.get(f"/v1/scenes/{scene_id}", headers=CLIENT).json()
    assert "node" not in mobile_detail
    assert "127.0.0.1:9001" not in json.dumps(mobile_detail)

    admin_list = client.get("/v1/admin/scenes", headers=ADMIN).json()
    assert admin_list[0]["node"] == node_id

    # Admin live preview endpoints work and reject client token
    assert client.get(f"/v1/admin/scenes/{scene_id}/preview/preview.json", headers=CLIENT).status_code == 401
    assert client.get(f"/v1/admin/scenes/{scene_id}/preview/preview.json", headers=ADMIN).json()["rev"] == 2
    assert client.get(f"/v1/admin/scenes/{scene_id}/preview/views.jpg", headers=ADMIN).content == b"jpg-sheet"

    # Mark ready with full asset set + metrics
    for name in ASSETS:
        payload = json.dumps({"registered": 3, "splats": 1234}).encode() if name == "metrics.json" else b"ok"
        (run_dir / name).write_bytes(payload)
    with database(root) as db:
        db.execute("UPDATE scenes SET stage='ready' WHERE id=?", (scene_id,))

    detail = client.get(f"/v1/admin/scenes/{scene_id}", headers=ADMIN).json()
    assert detail["metrics"]["splats"] == 1234
    assert len(detail["assets"]) == len(ASSETS)
    assert client.get(f"/v1/admin/scenes/{scene_id}/assets/viewer.html", headers=ADMIN).content == b"ok"

    # Sharing sets sandbox CSP header on /v1/public/{id}, rename and delete via /v1/admin work
    pub = client.put(f"/v1/admin/scenes/{scene_id}/sharing?enabled=true", headers=ADMIN).json()
    assert pub["path"] == f"/v1/public/{scene_id}"
    pub_res = client.get(pub["path"])
    assert pub_res.status_code == 200
    assert pub_res.headers.get("content-security-policy") == "sandbox allow-scripts allow-downloads"
    assert client.patch(f"/v1/admin/scenes/{scene_id}", headers=ADMIN, json={"name": "Renamed"}).status_code == 200
    assert client.delete(f"/v1/admin/scenes/{scene_id}", headers=ADMIN).status_code == 200


def test_bootstrap_worker_script_syntax_and_check_only(tmp_path):
    script = Path(__file__).resolve().parent.parent / "scripts" / "bootstrap-worker.sh"
    subprocess.run(["bash", "-n", str(script)], check=True, timeout=10)
    res = subprocess.run(
        ["bash", str(script), "--dir", str(tmp_path / "worker-app"), "--check-only"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert "[bootstrap] Directory:" in res.stdout
    for invalid in ("0", "4GiB"):
        refused = subprocess.run(
            ["bash", str(script), "--max-upload-bytes", invalid, "--check-only"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert refused.returncode == 2 and "upload limit" in refused.stderr
