#!/usr/bin/env bash
# Idempotently prepare and start a MobileGS GPU Worker on a Linux host.
# Binds strictly to 127.0.0.1:<port> so the control plane reaches it over SSH.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="9000"
GPU_INDEX=""
WORK_DIR=""
STEPS="${MGS_STEPS:-5000}"
MAX_UPLOAD_BYTES="${MGS_MAX_UPLOAD_BYTES:-}"
BRUSH_VERSION="v0.3.0"
BRUSH_URL="https://github.com/ArthurBrussee/brush/releases/download/${BRUSH_VERSION}/brush-app-x86_64-unknown-linux-gnu.tar.xz"
BRUSH_SHA256="4f0f9a8785d1951c62df26aae247c02c5bba32b00f40b06df4e1c9b867399e20"
CHECK_ONLY="0"

usage() {
  cat <<'EOF'
Usage: bootstrap-worker.sh [options]
  --dir PATH        Worker installation directory (default: script parent dir)
  --port PORT       Loopback port to listen on (default: 9000)
  --gpu INDEX       CUDA_VISIBLE_DEVICES index for this worker unit (optional)
  --work-dir PATH   Exclusive worker state/run directory (default: <dir>/data/port-<port>)
  --steps N         Default Brush training steps (default: 5000)
  --max-upload-bytes N
                    Largest scene upload the Worker accepts (default: 4 GiB);
                    match the API's MGS_MAX_UPLOAD_BYTES
  --check-only      Report detected environment without installing or starting
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dir) APP_DIR="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --gpu) GPU_INDEX="$2"; shift 2 ;;
    --work-dir) WORK_DIR="$2"; shift 2 ;;
    --steps) STEPS="$2"; shift 2 ;;
    --max-upload-bytes) MAX_UPLOAD_BYTES="$2"; shift 2 ;;
    --check-only) CHECK_ONLY="1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

case "$PORT" in
  ''|*[!0-9]*) echo "Invalid port: $PORT" >&2; exit 2 ;;
esac
if [ "$PORT" -lt 1024 ] || [ "$PORT" -gt 65535 ]; then
  echo "Port must be between 1024 and 65535: $PORT" >&2
  exit 2
fi
case "$MAX_UPLOAD_BYTES" in
  '') ;;
  *[!0-9]*|0) echo "Invalid upload limit: $MAX_UPLOAD_BYTES" >&2; exit 2 ;;
esac
if [ -n "$GPU_INDEX" ]; then
  case "$GPU_INDEX" in
    *[!0-9,]*) echo "Invalid GPU index: $GPU_INDEX" >&2; exit 2 ;;
  esac
fi

# Read MGS_WORKER_KEY from stdin immediately before any subprocess can drain fd 0,
# then detach stdin so apt-get / pip / npm run cleanly non-interactively.
WORKER_KEY="${MGS_WORKER_KEY:-}"
if [ "$CHECK_ONLY" != "1" ] && [ -z "$WORKER_KEY" ] && [ ! -t 0 ]; then
  IFS= read -r WORKER_KEY || true
fi
if [ "$CHECK_ONLY" != "1" ]; then
  exec </dev/null
fi

log() {
  printf '[bootstrap] %s\n' "$*"
}

as_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    sudo "$@"
  else
    return 1
  fi
}

APT_UPDATED="0"
apt_install() {
  if ! command -v apt-get >/dev/null 2>&1 || ! as_root true; then
    return 1
  fi
  if [ "$APT_UPDATED" != "1" ]; then
    as_root env DEBIAN_FRONTEND=noninteractive apt-get update -qq
    APT_UPDATED="1"
  fi
  as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$@"
}

if [ "$CHECK_ONLY" = "1" ]; then
  export PATH="${APP_DIR}/bin:${HOME}/.local/bin:${PATH}"
  log "Directory: ${APP_DIR} | Port: 127.0.0.1:${PORT} | GPU: ${GPU_INDEX:-all}"
  if command -v nvidia-smi >/dev/null 2>&1; then
    log "Detected GPUs:"
    nvidia-smi --query-gpu=index,name,memory.total --format=csv,noheader | sed 's/^/  /'
  else
    log "WARNING: nvidia-smi not found; worker will rely on available compute devices."
  fi
  for tool in python3 ffmpeg ffprobe colmap brush_app node npm; do
    if command -v "$tool" >/dev/null 2>&1; then
      log "ok: $tool -> $(command -v "$tool")"
    else
      log "missing: $tool"
    fi
  done
  exit 0
fi

# Canonicalize APP_DIR and WORK_DIR with restricted permissions before writing secrets.
mkdir -p "$APP_DIR"
APP_DIR="$(cd "$APP_DIR" && pwd)"
WORK_DIR="${WORK_DIR:-${APP_DIR}/data/port-${PORT}}"
BIN_DIR="${APP_DIR}/bin"
umask 077
mkdir -p "$BIN_DIR" "$WORK_DIR"
chmod 700 "$WORK_DIR"
WORK_DIR="$(cd "$WORK_DIR" && pwd)"
export PATH="${BIN_DIR}:${HOME}/.local/bin:${PATH}"

log "Directory: ${APP_DIR} | Port: 127.0.0.1:${PORT} | GPU: ${GPU_INDEX:-all}"
if command -v nvidia-smi >/dev/null 2>&1; then
  log "Detected GPUs:"
  nvidia-smi --query-gpu=index,name,memory.total --format=csv,noheader | sed 's/^/  /'
else
  log "WARNING: nvidia-smi not found; worker will rely on available compute devices."
fi

# 1. System tools: ffmpeg, ffprobe, colmap, curl, tar, xz
MISSING_APT=()
command -v curl >/dev/null 2>&1 || MISSING_APT+=(curl)
command -v xz >/dev/null 2>&1 || MISSING_APT+=(xz-utils)
command -v ffmpeg >/dev/null 2>&1 || MISSING_APT+=(ffmpeg)
command -v ffprobe >/dev/null 2>&1 || MISSING_APT+=(ffmpeg)
command -v colmap >/dev/null 2>&1 || MISSING_APT+=(colmap)
if [ "${#MISSING_APT[@]}" -gt 0 ]; then
  log "Installing missing system packages via apt-get: ${MISSING_APT[*]}"
  if ! apt_install "${MISSING_APT[@]}"; then
    log "WARNING: Missing tools (${MISSING_APT[*]}) and passwordless apt-get is unavailable."
  fi
fi

# 2. Python virtualenv + dependencies
PYTHON_BIN=""
for candidate in python3.12 python3.13 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v "$candidate")"
    break
  fi
done
if [ -z "$PYTHON_BIN" ]; then
  echo "python3 is required on the worker host." >&2
  exit 1
fi
if [ ! -x "${APP_DIR}/.venv/bin/python" ]; then
  log "Creating Python virtual environment with ${PYTHON_BIN}..."
  if ! "$PYTHON_BIN" -m venv "${APP_DIR}/.venv" 2>/dev/null; then
    if apt_install python3-venv; then
      "$PYTHON_BIN" -m venv "${APP_DIR}/.venv"
    else
      echo "Failed to create Python venv (install python3-venv)." >&2
      exit 1
    fi
  fi
fi
log "Installing Python worker dependencies..."
"${APP_DIR}/.venv/bin/python" -m pip install -q --upgrade pip >/dev/null 2>&1 || true
"${APP_DIR}/.venv/bin/python" -m pip install -q -r "${APP_DIR}/requirements.txt"

# 3. Brush v0.3.0 (SHA-256 verified)
if ! command -v brush_app >/dev/null 2>&1; then
  ARCH="$(uname -m)"
  if [ "$ARCH" != "x86_64" ]; then
    echo "Automatic Brush download supports x86_64 Linux; install brush_app manually for ${ARCH}." >&2
    exit 1
  fi
  log "Downloading Brush ${BRUSH_VERSION}..."
  TMP_TAR="$(mktemp)"
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_TAR" "$TMP_DIR"' EXIT
  curl -fsSL "$BRUSH_URL" -o "$TMP_TAR"
  printf '%s  %s\n' "$BRUSH_SHA256" "$TMP_TAR" | sha256sum -c - >/dev/null
  tar -xJf "$TMP_TAR" -C "$TMP_DIR"
  FOUND_BRUSH="$(find "$TMP_DIR" -maxdepth 3 -type f -name brush_app | head -n 1)"
  if [ -z "$FOUND_BRUSH" ]; then
    echo "brush_app binary not found inside release archive." >&2
    exit 1
  fi
  install -m 755 "$FOUND_BRUSH" "${BIN_DIR}/brush_app"
  rm -rf "$TMP_TAR" "$TMP_DIR"
  trap - EXIT
fi
log "Brush ready: $(command -v brush_app)"

# 4. Node.js + PlayCanvas splat-transform
if [ ! -x "${APP_DIR}/worker/node_modules/.bin/splat-transform" ] && ! command -v splat-transform >/dev/null 2>&1; then
  if ! command -v npm >/dev/null 2>&1; then
    log "Installing nodejs and npm..."
    if ! apt_install nodejs npm; then
      echo "Node.js / npm is required to install @playcanvas/splat-transform." >&2
      exit 1
    fi
  fi
  log "Installing PlayCanvas splat-transform in ${APP_DIR}/worker..."
  npm ci --prefix "${APP_DIR}/worker" --no-audit --no-fund
fi

SPLAT_GPU="${MGS_SPLAT_GPU:-cpu}"
if [ -z "${MGS_SPLAT_GPU:-}" ]; then
  CONVERTER="${APP_DIR}/worker/node_modules/.bin/splat-transform"
  command -v splat-transform >/dev/null 2>&1 && CONVERTER="$(command -v splat-transform)"
  if [ -x "$CONVERTER" ]; then
    GPU_LINE="$("$CONVERTER" --list-gpus 2>/dev/null | grep -E '^[[:space:]]*\[?[0-9]+\]?' | head -n 1 || true)"
    if [ -n "$GPU_LINE" ]; then
      DETECTED_IDX="$(printf '%s' "$GPU_LINE" | sed -E 's/^[[:space:]]*\[?([0-9]+)\]?.*/\1/')"
      if [ -n "$DETECTED_IDX" ]; then
        SPLAT_GPU="$DETECTED_IDX"
      fi
    fi
  fi
fi
log "splat-transform device: ${SPLAT_GPU}"

# 5. Atomically write 0600 env file (avoiding sourcing untrusted/symlinked files)
ENV_FILE="${WORK_DIR}/.worker.env"
if [ -z "$WORKER_KEY" ] && [ -f "$ENV_FILE" ] && [ ! -L "$ENV_FILE" ] && [ -O "$ENV_FILE" ]; then
  WORKER_KEY="$(sed -n 's/^MGS_WORKER_KEY=//p' "$ENV_FILE" | head -n 1 | tr -d "'\"")"
fi
if [ -z "$WORKER_KEY" ]; then
  WORKER_KEY="$("${APP_DIR}/.venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(32))')"
  log "Generated new MGS_WORKER_KEY (stored in ${ENV_FILE}, mode 0600)."
fi

TMP_ENV="$(mktemp "${WORK_DIR}/.worker.env.XXXXXX")"
chmod 600 "$TMP_ENV"
{
  printf 'MGS_WORKER_KEY=%q\n' "$WORKER_KEY"
  printf 'MGS_WORK_DIR=%q\n' "$WORK_DIR"
  printf 'MGS_STEPS=%q\n' "$STEPS"
  printf 'MGS_SPLAT_GPU=%q\n' "$SPLAT_GPU"
  if [ -n "$MAX_UPLOAD_BYTES" ]; then
    printf 'MGS_MAX_UPLOAD_BYTES=%q\n' "$MAX_UPLOAD_BYTES"
  fi
  if [ -n "$GPU_INDEX" ]; then
    printf 'CUDA_VISIBLE_DEVICES=%q\n' "$GPU_INDEX"
  fi
} > "$TMP_ENV"
mv -f "$TMP_ENV" "$ENV_FILE"

# 6. Restart worker bound strictly to 127.0.0.1:<port>
PID_FILE="${WORK_DIR}/worker.pid"
LOG_FILE="${WORK_DIR}/worker.log"
if [ -f "$PID_FILE" ] && [ ! -L "$PID_FILE" ]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ "$OLD_PID" =~ ^[0-9]+$ ]] && [ "$OLD_PID" -gt 1 ] && kill -0 "$OLD_PID" 2>/dev/null; then
    if [ -r "/proc/${OLD_PID}/cmdline" ] && tr '\0' ' ' < "/proc/${OLD_PID}/cmdline" | grep -q 'worker\.api:app'; then
      log "Stopping previous worker process (PID ${OLD_PID})..."
      kill "$OLD_PID" 2>/dev/null || true
      sleep 1
      kill -9 "$OLD_PID" 2>/dev/null || true
    fi
  fi
  rm -f "$PID_FILE"
fi

log "Starting MobileGS Worker on 127.0.0.1:${PORT}..."
(
  export MGS_WORKER_KEY="$WORKER_KEY"
  export MGS_WORK_DIR="$WORK_DIR"
  export MGS_STEPS="$STEPS"
  export MGS_SPLAT_GPU="$SPLAT_GPU"
  if [ -n "$MAX_UPLOAD_BYTES" ]; then
    export MGS_MAX_UPLOAD_BYTES="$MAX_UPLOAD_BYTES"
  fi
  if [ -n "$GPU_INDEX" ]; then
    export CUDA_VISIBLE_DEVICES="$GPU_INDEX"
  fi
  export PATH="${BIN_DIR}:${HOME}/.local/bin:${PATH}"
  cd "$APP_DIR"
  nohup "${APP_DIR}/.venv/bin/python" -m uvicorn worker.api:app \
    --host 127.0.0.1 --port "$PORT" --no-access-log \
    > "$LOG_FILE" 2>&1 < /dev/null &
  echo $! > "$PID_FILE"
)

# 7. Verify /v1/health without exposing MGS_WORKER_KEY in /proc/<pid>/cmdline
READY="0"
for _ in $(seq 1 20); do
  if printf 'header = "Authorization: Bearer %s"\n' "$WORKER_KEY" \
      | curl -fsS -K - "http://127.0.0.1:${PORT}/v1/health" > "${WORK_DIR}/health.json" 2>/dev/null; then
    READY="1"
    break
  fi
  sleep 0.5
done

if [ "$READY" != "1" ]; then
  log "ERROR: Worker did not become healthy on 127.0.0.1:${PORT}. Recent log:"
  tail -n 40 "$LOG_FILE" >&2 || true
  exit 1
fi

log "Worker healthy: $(cat "${WORK_DIR}/health.json")"
