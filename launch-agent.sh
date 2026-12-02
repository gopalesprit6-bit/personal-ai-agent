#!/usr/bin/env bash
# Launcher for the personal AI agent on Kali / Linux.
# Used by the .desktop file (applications menu) and by hand.
#
# Starts the agent if it is not already answering on $PORT, then opens
# http://localhost:$PORT in the default browser. The agent keeps running
# after this script exits (it is a background service / process).
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8001}"

if curl -fsS --max-time 3 "http://localhost:$PORT/api/health" >/dev/null 2>&1; then
  echo "Personal AI Agent is already running at http://localhost:$PORT"
else
  echo "Starting the Personal AI Agent on port $PORT ..."
  if systemctl is-active --quiet personal-ai-agent.service 2>/dev/null; then
    echo "(systemd service is active but not answering yet - waiting)"
  else
    # Fall back to a plain background process when the service is absent.
    nohup .venv/bin/python -m uvicorn backend.app:app --host 0.0.0.0 --port "$PORT" \
      >> logs/server.log 2>&1 &
    echo "Agent started in the background (PID $!)."
  fi
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 2 "http://localhost:$PORT/api/health" >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done
fi

if curl -fsS --max-time 3 "http://localhost:$PORT/api/health" >/dev/null 2>&1; then
  echo "Agent is up at http://localhost:$PORT"
else
  echo "Warning: the agent is not answering on port $PORT yet."
  echo "Check logs/server.log, or run: ./start.sh"
fi

# Open the web UI in the default browser (best effort - no error if it fails).
if command -v xdg-open >/dev/null 2>&1; then
  (xdg-open "http://localhost:$PORT" >/dev/null 2>&1 &) || true
elif command -v x-www-browser >/dev/null 2>&1; then
  (x-www-browser "http://localhost:$PORT" >/dev/null 2>&1 &) || true
fi
