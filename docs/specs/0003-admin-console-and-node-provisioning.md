# Ops console redesign, Web preview and SSH compute node provisioning

Artifact-Version: 1
Status: Implemented

## Intent

Operators run the MobileGS control API and Web console on a local computer and schedule reconstructions across one or more rented or lab Linux GPU servers that typically expose only SSH rather than a public HTTPS domain. Before this change, the console only supported manual HTTPS/loopback registration and a two-tab status table, while live previews, 3D viewers, metrics and scene uploads were reachable only from the mobile client. Scope: SSH-assisted worker onboarding and local tunnel management, an idempotent Linux worker bootstrap script, richer worker health telemetry, admin-scoped scene inspection/preview/asset/upload endpoints, and a shadcn/ui New York operations console redesign. Non-goals: multi-tenant RBAC, persistent storage of SSH passwords or worker keys in SQLite, automated PUP-3DGS or Splatfacto installation in the default bootstrap script, or changing mobile `/v1/scenes` contracts.

## Contract

Compute nodes support two transports: `direct` (existing HTTPS or loopback HTTP origin) and `ssh` (non-secret SSH metadata `host`, `port`, `user`, optional `key_path`, `gpu_index`, `remote_port`, `remote_dir`, and an API-allocated loopback `local_port` mapped to `http://127.0.0.1:<local_port>`). Existing `nodes` rows migrate in place with `transport='direct'`. SSH passwords, key passphrases and worker bearer tokens remain in API process memory only, are never written to SQLite, and are never returned in any API or mobile response.

`scripts/bootstrap-worker.sh` idempotently prepares a Linux GPU worker (Python venv and requirements, FFmpeg/ffprobe, COLMAP check/install, Brush v0.3.0, Node `splat-transform` with optional WebGPU index detection), writes `MGS_WORKER_KEY` to a `0600` env file, starts the Worker bound to `127.0.0.1:<remote_port>` with `CUDA_VISIBLE_DEVICES` scoped to `gpu_index` when provided, and verifies `/v1/health`. Operators can run the script directly on a GPU host or invoke it from the console via `POST /v1/admin/nodes/{id}/provision` and poll sanitized progress/logs via `GET /v1/admin/nodes/{id}/provision`. `POST /v1/admin/nodes/{id}/tunnel` opens or closes a managed `ssh -N -L` loopback tunnel using `StrictHostKeyChecking=accept-new`; all managed tunnels terminate cleanly on API shutdown or node deletion. `DELETE /v1/admin/nodes/{id}` removes an idle node and returns `409` while an active scene is bound to it.

Worker `GET /v1/health` retains `protocol`, `trainer`, `missing`, and `pruning`, and adds optional `busy`, `active_run`, `gpu` (`name`, `memory_total_mb`, `memory_used_mb`, `utilization`), and `splat_gpu`. `POST /v1/admin/nodes/{id}/probe` forwards these fields to the console.

Admin endpoints under `/v1/admin` (authenticated with `MGS_ADMIN_KEY`) expose scene creation, media upload, submission, capture limits, scene detail (including `history`, `assets`, parsed `metrics`, `published`, and assigned `node`), live preview files (`preview.json`, `views.jpg`), finished asset downloads (`ASSETS`), rename, delete, and public sharing toggles without weakening `/v1/scenes` client isolation or exposing node addresses to mobile clients.

The Web console (`admin/`) adopts a shadcn/ui New York operations layout (light/dark toggle, collapsible sidebar, Overview, Compute Nodes, Scenes & Jobs, and Onboarding Wizard) with interactive 3D live preview rendering of `preview.json` + `views.jpg`, embedded `sandbox="allow-scripts allow-downloads"` `viewer.html` / `lite.html` playback loaded via authenticated `Blob` URLs with browser fullscreen toggle (never granting `allow-same-origin` or passing bearer tokens in URLs, and pairing `/v1/public/{id}` with `Content-Security-Policy: sandbox allow-scripts allow-downloads`), metrics visualization, asset downloads, and direct Web capture upload.

## Plan

1. Add `server/ssh_nodes.py` for strict SSH parameter validation, bundle streaming + remote execution of `scripts/bootstrap-worker.sh`, sanitized progress buffering, and managed `ssh -N -L` tunnel lifecycle with clean shutdown.
2. Extend `worker/api.py` `/v1/health` with GPU and busy telemetry, and extend `server/api.py` with backward-compatible `nodes` migration, SSH node/provision/tunnel/delete endpoints, and `/v1/admin` scene detail/preview/asset/upload/sharing endpoints; keep mobile `/v1/scenes` responses free of worker credentials and node origins.
3. Add `scripts/bootstrap-worker.sh` usable both standalone and streamed by `server/ssh_nodes.py`.
4. Rebuild `admin/` on shadcn/ui New York components (`badge`, `button`, `card`, `dialog` with `side="right"` drawer variant, `input`, `switch`, `table`, `tabs`, plus repository-authored `primitives` and native `<select>` / `confirm()`) with Overview, Compute Nodes (SSH & Direct onboarding, `ProvisionDialog` log modal, tunnel controls), Scenes & Jobs (filters, Web uploader, stage timeline, interactive 3D live preview canvas, embedded HD/Lite 3D viewer, metrics & asset downloads), and standalone setup wizard.
5. Update `docs/architecture.md`, `docs/development.md`, and add an ADR in `docs/decisions/` recording the SSH loopback tunnel + standalone bootstrap decision alongside [0004](../decisions/0004-independent-compute-workers.md).

## Verification

Run `node scripts/run-gates.mjs`, `make test`, and `make admin-build`. Add automated tests in `tests/test_admin_console.py` (and `tests/test_ci.py` for `scripts/bootstrap-worker.sh` CI lane coverage) covering backward-compatible `nodes` DB migration, strict SSH parameter rejection (command injection, invalid ports/hosts/paths), secret non-persistence and non-leakage across admin and mobile responses, idle vs busy `DELETE` / `PUT /v1/admin/nodes/{id}` (`200` vs `409`), real `SshNodeManager` tunnel/auth/provision lifecycle with mocked subprocess boundary, Worker `/v1/health` GPU/busy fields, `public_view` CSP sandboxing, and `/v1/admin` scene upload/detail/preview/asset/sharing parity. Validate `scripts/bootstrap-worker.sh` syntax with `bash -n` and `--check-only`, and inspect the built Web console against a running local API + Worker.

## Evidence

Implemented in [server/ssh_nodes.py](../../server/ssh_nodes.py), [server/api.py](../../server/api.py), [worker/api.py](../../worker/api.py), [scripts/bootstrap-worker.sh](../../scripts/bootstrap-worker.sh), and [admin/src/App.tsx](../../admin/src/App.tsx); verified by [admin and SSH tests](../../tests/test_admin_console.py), [CI routing tests](../../tests/test_ci.py), [reconstruction tests](../../tests/test_reconstruction.py), `make admin-build`, and [decision 0014](../decisions/0014-ssh-loopback-worker-provisioning.md).
