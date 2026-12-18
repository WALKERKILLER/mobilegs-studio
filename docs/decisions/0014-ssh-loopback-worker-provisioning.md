# Onboard remote GPU workers over API-managed SSH loopback tunnels and a standalone bootstrap script

## Status

Accepted

Class: architecture

## Context and Problem Statement

[0004](0004-independent-compute-workers.md) separated the SQLite controller from independent HTTP GPU workers and required remote workers to expose an HTTPS origin. When a maintainer runs the controller on a local computer and rents one or more cloud GPU servers, those servers typically provide only an SSH port without a public domain, TLS certificate, or preinstalled Brush, COLMAP, and `splat-transform` tooling. Manually installing dependencies, starting workers, and maintaining port forwards for every GPU slot is repetitive and error-prone.

## Decision Drivers

Keep the local controller's HTTP worker scheduling model from [0004](0004-independent-compute-workers.md) intact. Never open public HTTP ports on rented GPU hosts, never store SSH passwords or worker bearer tokens in SQLite, and never expose worker addresses or credentials to mobile clients. Support splitting a multi-GPU server into multiple independent worker units and allow manual setup without requiring the console to initiate SSH.

## Considered Options

- API-managed SSH loopback tunnels (`ssh -N -L`) paired with an idempotent `scripts/bootstrap-worker.sh` script that can be triggered from the console or run standalone on the GPU host.
- Require every rented GPU server to configure a public domain and reverse-proxy HTTPS endpoint manually.
- Replace HTTP workers with a reverse-tunnel agent or message broker (Redis/WebSocket) where workers dial back into the local controller.

## Decision Outcome

[server/api.py](../../server/api.py) and [server/ssh_nodes.py](../../server/ssh_nodes.py) provide an `ssh` node transport alongside `direct`. Each SSH node stores only non-secret connection metadata (`host`, `port`, `user`, optional `key_path`, `gpu_index`, `remote_port`, `remote_dir`, and an allocated loopback `local_port`) and maps its Worker origin to `http://127.0.0.1:<local_port>`. [scripts/bootstrap-worker.sh](../../scripts/bootstrap-worker.sh) idempotently prepares Python dependencies, FFmpeg, COLMAP, Brush v0.3.0, and PlayCanvas `splat-transform`, writes `MGS_WORKER_KEY` to a `0600` env file, binds the Worker strictly to `127.0.0.1:<remote_port>`, and verifies `/v1/health`. Triggered from the console, the local API streams the runtime bundle over SSH, runs the bootstrap script with sanitized live logs, and starts a managed `ssh -N -L` loopback tunnel; operators can also copy standalone commands to run manually. All managed tunnels terminate cleanly on API shutdown or node deletion.

## Pros and Cons of the Options

API-managed SSH loopback tunnels reuse the existing HTTP scheduler and loopback origin validation without introducing a broker or requiring public DNS/TLS on rented GPU servers, while keeping remote Workers inaccessible from the internet. Relying on OpenSSH `StrictHostKeyChecking=accept-new` and ephemeral `SSH_ASKPASS` avoids adding Python SSH libraries to `requirements.txt`. The trade-off is that SSH tunnels live in the local API process and must be reconnected after an API restart (or password re-entered when not using key auth). Requiring public HTTPS blocks ordinary rented GPU instances. A pull-based broker would remove outbound SSH from the controller but would require exposing the local PC to the internet or hosting an additional relay service.

## Links

[Independent compute workers 0004](0004-independent-compute-workers.md) · [Spec 0003](../specs/0003-admin-console-and-node-provisioning.md) · [Architecture](../architecture.md) · [SSH node manager](../../server/ssh_nodes.py) · [Worker bootstrap script](../../scripts/bootstrap-worker.sh) · [OpenSSH ssh(1)](https://man.openbsd.org/ssh.1) · [OpenSSH ssh_config(5)](https://man.openbsd.org/ssh_config.5)
