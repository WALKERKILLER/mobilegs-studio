"""SSH-managed GPU worker provisioning and loopback tunnel lifecycle.

Allows a local control API to onboard remote Linux GPU servers over SSH without
exposing public ports or persisting SSH passwords or worker bearer tokens.
"""

from __future__ import annotations

import io
import os
import re
import secrets
import selectors
import shlex
import signal
import socket
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field, field_validator

from shared.protocol import MAX_BYTES

REPO_ROOT = Path(__file__).resolve().parent.parent
HOST_RE = re.compile(r"^[A-Za-z0-9._:\-]+$")
USER_RE = re.compile(r"^[A-Za-z0-9._\-]+$")
REMOTE_DIR_RE = re.compile(r"^[A-Za-z0-9._/~+\-]+$")
GPU_RE = re.compile(r"^[0-9]+(,[0-9]+)*$")
MAX_LOG_LINES = 160
PROVISION_TIMEOUT_S = 900.0
ALLOWED_SSH_ENV_KEYS = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL")
BUNDLE_FILES = (
    "requirements.txt",
    "scripts/bootstrap-worker.sh",
    "shared/__init__.py",
    "shared/protocol.py",
    "worker/__init__.py",
    "worker/api.py",
    "worker/pipeline.py",
    "worker/preview.py",
    "worker/viewer-tools.js",
    "worker/package.json",
    "worker/package-lock.json",
)


class SshConfig(BaseModel):
    """Non-secret SSH connection parameters persisted for an SSH-managed node."""

    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=22, ge=1, le=65535)
    user: str = Field(default="root", min_length=1, max_length=64)
    key_path: str | None = Field(default=None, max_length=512)
    gpu_index: str | None = Field(default=None, max_length=32)
    remote_port: int = Field(default=9000, ge=1024, le=65535)
    remote_dir: str = Field(default="~/mobilegs-worker", min_length=1, max_length=256)
    local_port: int | None = Field(default=None, ge=1024, le=65535)

    @field_validator("host")
    @classmethod
    def check_host(cls, value: str) -> str:
        text = value.strip()
        if not text or text.startswith("-") or not HOST_RE.match(text):
            raise ValueError("SSH 主机地址格式不正确")
        return text

    @field_validator("user")
    @classmethod
    def check_user(cls, value: str) -> str:
        text = value.strip()
        if not text or text.startswith("-") or not USER_RE.match(text):
            raise ValueError("SSH 用户名格式不正确")
        return text

    @field_validator("key_path")
    @classmethod
    def check_key_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text:
            return None
        if (
            text.startswith("-")
            or (text.startswith("~") and not (text == "~" or text.startswith("~/")))
            or any(ch in text for ch in ("\n", "\r", "\x00"))
        ):
            raise ValueError("SSH 私钥路径格式不正确")
        return text

    @field_validator("gpu_index")
    @classmethod
    def check_gpu_index(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text:
            return None
        if not GPU_RE.match(text):
            raise ValueError("GPU 编号应为数字，例如 0 或 0,1")
        return text

    @field_validator("remote_dir")
    @classmethod
    def check_remote_dir(cls, value: str) -> str:
        text = value.strip().rstrip("/")
        if (
            not text
            or text in ("/", "~")
            or text.startswith("-")
            or (text.startswith("~") and not text.startswith("~/"))
            or ".." in text.split("/")
            or not REMOTE_DIR_RE.match(text)
        ):
            raise ValueError("远端工作目录路径格式不正确，请指定具体子目录")
        return text


def allocate_local_port(reserved: set[int] | None = None) -> int:
    """Pick an unused loopback TCP port in 19000-19999 (falling back to OS ephemeral)."""
    used = reserved or set()
    for port in range(19000, 20000):
        if port in used:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def build_worker_bundle(repo_root: Path = REPO_ROOT) -> bytes:
    """Create an in-memory .tar.gz carrying only the Worker runtime and bootstrap script."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel in BUNDLE_FILES:
            src = repo_root / rel
            if src.is_file():
                tar.add(src, arcname=rel)
    return buf.getvalue()


def _cleanup_paths(paths: list[Path]) -> None:
    for p in paths:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def _prepare_ssh_auth(
    config: SshConfig, password: str | None
) -> tuple[list[str], dict[str, str], list[Path]]:
    """Return hardened ssh CLI args, minimal env (no MGS_* secrets), and ephemeral files."""
    args = [
        "ssh",
        "-F",
        "/dev/null",
        "-p",
        str(config.port),
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ForwardX11=no",
        "-o",
        "PermitLocalCommand=no",
    ]
    env = {k: os.environ[k] for k in ALLOWED_SSH_ENV_KEYS if k in os.environ}
    if not password and not config.key_path and "SSH_AUTH_SOCK" in os.environ:
        env["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]

    ephemeral: list[Path] = []
    if config.key_path:
        key_file = Path(config.key_path).expanduser()
        try:
            st = key_file.stat()
        except OSError as exc:
            raise RuntimeError("找不到指定的 SSH 私钥文件") from exc
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError("SSH 私钥路径必须是普通文件")
        args.extend(["-i", str(key_file), "-o", "IdentitiesOnly=yes"])

    if password:
        # Store the one-time password in a 0600 file consumed & unlinked by askpass,
        # so the password never lives in /proc/<pid>/environ of long-lived tunnels.
        pfd, praw = tempfile.mkstemp(prefix="mgs-pass-")
        pass_path = Path(praw)
        os.fchmod(pfd, stat.S_IRUSR | stat.S_IWUSR)
        os.write(pfd, password.encode("utf-8"))
        os.close(pfd)

        afd, araw = tempfile.mkstemp(prefix="mgs-askpass-", suffix=".sh")
        askpass_path = Path(araw)
        script = (
            "#!/bin/sh\n"
            f"p={shlex.quote(str(pass_path))}\n"
            'if [ -f "$p" ]; then cat "$p"; printf "\\n"; rm -f "$p"; fi\n'
        )
        os.fchmod(afd, stat.S_IRWXU)
        os.write(afd, script.encode("utf-8"))
        os.close(afd)

        ephemeral.extend([pass_path, askpass_path])
        env["SSH_ASKPASS"] = str(askpass_path)
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env["DISPLAY"] = os.environ.get("DISPLAY") or "none"
        args.extend(["-o", "NumberOfPasswordPrompts=1"])
    else:
        args.extend(["-o", "BatchMode=yes"])
    return args, env, ephemeral


def _remote_dir_expr(remote_dir: str) -> str:
    if remote_dir.startswith("~/"):
        return '"$HOME"/' + shlex.quote(remote_dir[2:])
    return shlex.quote(remote_dir)


def _sanitize_line(text: str, secrets_to_mask: list[str]) -> str:
    cleaned = text.rstrip("\r\n")
    for secret in secrets_to_mask:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


def _port_open(port: int, timeout: float = 0.25) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _kill_process_group(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=2)
    except OSError:
        pass


class SshNodeManager:
    """Owns in-memory SSH tunnel subprocesses and asynchronous bootstrap progress."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tunnel_op_lock = threading.Lock()
        self._tunnels: dict[str, tuple[subprocess.Popen, list[Path], int]] = {}
        self._jobs: dict[str, dict] = {}

    def tunnel_active(self, node_id: str) -> bool:
        with self._lock:
            entry = self._tunnels.get(node_id)
            if not entry:
                return False
            proc, ephemeral, _ = entry
            if proc.poll() is not None:
                self._tunnels.pop(node_id, None)
                _cleanup_paths(ephemeral)
                return False
            return True

    def stop_tunnel(self, node_id: str) -> None:
        with self._tunnel_op_lock:
            self._stop_tunnel_unlocked(node_id)

    def _stop_tunnel_unlocked(self, node_id: str) -> None:
        with self._lock:
            entry = self._tunnels.pop(node_id, None)
        if not entry:
            return
        proc, ephemeral, _ = entry
        try:
            _kill_process_group(proc)
        finally:
            if proc.stderr:
                try:
                    proc.stderr.close()
                except OSError:
                    pass
            _cleanup_paths(ephemeral)

    def forget_node(self, node_id: str) -> None:
        self.stop_tunnel(node_id)
        with self._lock:
            self._jobs.pop(node_id, None)

    def start_tunnel(
        self, node_id: str, config: SshConfig, password: str | None = None
    ) -> int:
        if not config.local_port:
            raise ValueError("缺少本地映射端口")
        with self._tunnel_op_lock:
            self._stop_tunnel_unlocked(node_id)
            if _port_open(config.local_port):
                raise RuntimeError(
                    f"本地端口 127.0.0.1:{config.local_port} 已被占用，请更换端口或清理旧进程"
                )
            base_args, env, ephemeral = _prepare_ssh_auth(config, password)
            cmd = [
                *base_args,
                "-N",
                "-T",
                "-o",
                "ExitOnForwardFailure=yes",
                "-L",
                f"127.0.0.1:{config.local_port}:127.0.0.1:{config.remote_port}",
                f"{config.user}@{config.host}",
            ]
            try:
                proc = subprocess.Popen(
                    cmd,
                    env=env,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            except OSError as exc:
                _cleanup_paths(ephemeral)
                raise RuntimeError(f"无法启动 ssh 客户端：{exc}") from exc

            # Continuously drain stderr so a long-lived tunnel can never deadlock on a full pipe.
            stderr_tail: deque[str] = deque(maxlen=32)

            def drain_stderr() -> None:
                if not proc.stderr:
                    return
                try:
                    for line in proc.stderr:
                        cleaned = _sanitize_line(line, [password or ""])
                        if cleaned:
                            stderr_tail.append(cleaned)
                except OSError:
                    pass
                finally:
                    try:
                        proc.stderr.close()
                    except OSError:
                        pass

            drain_thread = threading.Thread(target=drain_stderr, daemon=True)
            drain_thread.start()

            deadline = time.monotonic() + 12.0
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    drain_thread.join(timeout=0.5)
                    _cleanup_paths(ephemeral)
                    msg = stderr_tail[-1] if stderr_tail else "请检查主机、凭据与网络"
                    raise RuntimeError(f"SSH 隧道建立失败：{msg}")
                if _port_open(config.local_port) and proc.poll() is None:
                    _cleanup_paths(ephemeral)
                    ephemeral = []
                    with self._lock:
                        self._tunnels[node_id] = (proc, ephemeral, config.local_port)
                    return config.local_port
                time.sleep(0.15)

            _kill_process_group(proc)
            drain_thread.join(timeout=0.5)
            _cleanup_paths(ephemeral)
            raise RuntimeError("SSH 隧道连接超时，请检查主机地址、端口和鉴权信息")

    def _provision_state_locked(self, node_id: str) -> dict:
        job = self._jobs.get(node_id)
        if not job:
            return {"status": "idle", "step": None, "error": None, "logs": []}
        return {
            "status": job["status"],
            "step": job["step"],
            "error": job["error"],
            "logs": list(job["logs"]),
            "updated_at": job["updated_at"],
        }

    def provision_state(self, node_id: str) -> dict:
        with self._lock:
            return self._provision_state_locked(node_id)

    def start_provision(
        self,
        node_id: str,
        config: SshConfig,
        *,
        password: str | None = None,
        worker_key: str | None = None,
        steps: int = 5000,
        is_valid: Callable[[], bool] | None = None,
        on_ready: Callable[[str], None] | None = None,
    ) -> dict:
        with self._lock:
            current = self._jobs.get(node_id)
            if current and current["status"] == "running":
                return self._provision_state_locked(node_id)
            job = {
                "status": "running",
                "step": "uploading",
                "error": None,
                "logs": deque(maxlen=MAX_LOG_LINES),
                "updated_at": time.time(),
            }
            self._jobs[node_id] = job
            initial_snapshot = self._provision_state_locked(node_id)

        resolved_key = worker_key or secrets.token_urlsafe(32)
        masks = [password or "", resolved_key]

        def append(line: str) -> None:
            cleaned = _sanitize_line(line, masks)
            if not cleaned:
                return
            with self._lock:
                job["logs"].append(cleaned)
                job["updated_at"] = time.time()

        def set_step(step: str) -> None:
            with self._lock:
                job["step"] = step
                job["updated_at"] = time.time()

        def worker() -> None:
            ephemeral_upload: list[Path] = []
            ephemeral_boot: list[Path] = []
            child: subprocess.Popen | None = None
            try:
                append(f"Connecting to {config.user}@{config.host}:{config.port}...")
                dir_expr = _remote_dir_expr(config.remote_dir)

                # Step 1: stream runtime bundle via ssh stdin
                bundle = build_worker_bundle()
                base_args, env, ephemeral_upload = _prepare_ssh_auth(config, password)
                upload_cmd = [
                    *base_args,
                    f"{config.user}@{config.host}",
                    f"mkdir -p {dir_expr} && tar -xz -C {dir_expr}",
                ]
                append("Uploading MobileGS Worker runtime bundle...")
                proc = subprocess.run(
                    upload_cmd,
                    input=bundle,
                    env=env,
                    start_new_session=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=90,
                )
                _cleanup_paths(ephemeral_upload)
                ephemeral_upload = []
                if proc.returncode != 0:
                    err = proc.stderr.decode("utf-8", errors="replace").strip()
                    raise RuntimeError(
                        f"上传运行包失败：{err.splitlines()[-1] if err else 'SSH 认证或目录权限错误'}"
                    )

                # Step 2: run idempotent bootstrap script, passing MGS_WORKER_KEY via stdin
                set_step("bootstrapping")
                base_args, env, ephemeral_boot = _prepare_ssh_auth(config, password)
                boot_parts = [
                    "bash",
                    f"{dir_expr}/scripts/bootstrap-worker.sh",
                    "--dir",
                    dir_expr,
                    "--port",
                    str(config.remote_port),
                    "--steps",
                    str(steps),
                    # The node must accept every archive this API lets a scene upload.
                    "--max-upload-bytes",
                    str(MAX_BYTES),
                ]
                if config.gpu_index:
                    boot_parts.extend(["--gpu", shlex.quote(config.gpu_index)])
                boot_cmd = [
                    *base_args,
                    f"{config.user}@{config.host}",
                    " ".join(boot_parts),
                ]
                append("Running remote environment bootstrap & starting worker...")
                child = subprocess.Popen(
                    boot_cmd,
                    env=env,
                    start_new_session=True,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                assert child.stdin is not None and child.stdout is not None
                try:
                    child.stdin.write(resolved_key + "\n")
                    child.stdin.close()
                except BrokenPipeError:
                    pass

                # Read output with an enforced overall deadline so a hung remote process cannot wedge forever.
                deadline = time.monotonic() + PROVISION_TIMEOUT_S
                if hasattr(child.stdout, "fileno"):
                    try:
                        child.stdout.fileno()
                        use_selector = True
                    except (OSError, ValueError):
                        use_selector = False
                else:
                    use_selector = False

                if use_selector:
                    with selectors.DefaultSelector() as sel:
                        sel.register(child.stdout, selectors.EVENT_READ)
                        while True:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                _kill_process_group(child)
                                raise RuntimeError("远端环境准备超时（超过 15 分钟）")
                            events = sel.select(timeout=min(1.0, remaining))
                            if events:
                                line = child.stdout.readline()
                                if not line:
                                    break
                                append(line)
                            elif child.poll() is not None:
                                for rest in child.stdout:
                                    append(rest)
                                break
                else:
                    for line in child.stdout:
                        append(line)

                code = child.wait(timeout=max(1.0, deadline - time.monotonic()))
                _cleanup_paths(ephemeral_boot)
                ephemeral_boot = []
                if code != 0:
                    raise RuntimeError(f"远端环境准备脚本失败（退出码 {code}）")

                if is_valid and not is_valid():
                    raise RuntimeError("节点已被修改或删除，已中止后续隧道建立")

                # Step 3: establish loopback SSH tunnel
                set_step("tunneling")
                append(
                    f"Opening local SSH tunnel 127.0.0.1:{config.local_port} -> 127.0.0.1:{config.remote_port}..."
                )
                self.start_tunnel(node_id, config, password=password)
                if is_valid and not is_valid():
                    self.stop_tunnel(node_id)
                    raise RuntimeError("节点已被修改或删除，已关闭临时隧道")
                if on_ready:
                    on_ready(resolved_key)
                append("SSH tunnel active and worker credential registered in API memory.")
                with self._lock:
                    job["status"] = "succeeded"
                    job["step"] = "ready"
                    job["updated_at"] = time.time()
            except Exception as exc:
                msg = _sanitize_line(str(exc), masks) or "部署失败"
                append(f"ERROR: {msg}")
                with self._lock:
                    job["status"] = "failed"
                    job["error"] = msg[:240]
                    job["updated_at"] = time.time()
            finally:
                if child is not None:
                    _kill_process_group(child)
                    if child.stdout:
                        try:
                            child.stdout.close()
                        except OSError:
                            pass
                _cleanup_paths(ephemeral_upload)
                _cleanup_paths(ephemeral_boot)

        threading.Thread(target=worker, daemon=True).start()
        return initial_snapshot

    def close_all(self) -> None:
        with self._lock:
            ids = list(self._tunnels.keys())
        for node_id in ids:
            self.stop_tunnel(node_id)
