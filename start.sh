#!/usr/bin/env bash
# Start the personal AI agent (Linux / macOS). Used by autostart and by hand.
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8000}"
exec .venv/bin/python -m uvicorn backend.app:app --host 0.0.0.0 --port "$PORT"
