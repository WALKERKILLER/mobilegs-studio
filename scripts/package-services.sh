#!/usr/bin/env bash
set -euo pipefail
tar --exclude='__pycache__' -czf "$1" shared server worker/*.py worker/*.js worker/package*.json requirements.txt scripts/bootstrap-worker.sh docs/development.md
