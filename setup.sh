#!/usr/bin/env bash
# Setup for the personal AI agent on Linux and macOS.
# Installs Ollama (if missing), pulls local models that fit this machine's
# RAM, creates a Python venv, installs dependencies, sets up autostart and
# schedules the new-model watcher (every 6 hours). Safe to re-run.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"
OS="$(uname -s)"
echo "Setting up the personal AI agent on $OS ($PROJECT_DIR)"

# --- Ollama ---------------------------------------------------------------
if command -v ollama >/dev/null 2>&1; then
  echo "Ollama is already installed."
else
  echo "Ollama not found, installing..."
  if [ "$OS" = "Darwin" ]; then
    if command -v brew >/dev/null 2>&1; then
      brew install --cask ollama || echo "Homebrew install failed - get Ollama from https://ollama.com/download/mac"
    else
      echo "Homebrew is not installed. Download Ollama from https://ollama.com/download/mac"
      echo "then re-run this script. Continuing with the rest of setup..."
    fi
  else
    # Linux: the official installer. Needs root for /usr/local/bin; if it
    # fails, the manual steps are printed and setup continues.
    curl -fsSL https://ollama.com/install.sh | sh \
      || echo "Ollama install failed - run 'curl -fsSL https://ollama.com/install.sh | sh' with sudo, then re-run setup.sh"
  fi
fi

# Make sure Ollama is actually serving before pulling models.
if command -v ollama >/dev/null 2>&1; then
  if ! curl -fsS --max-time 3 http://localhost:11434/api/tags >/dev/null 2>&1; then
    echo "Starting Ollama in the background..."
    (ollama serve >/dev/null 2>&1 &) || true
    sleep 5
  fi
fi

# --- How much RAM? Pick models that fit. ----------------------------------
if [ "$OS" = "Darwin" ]; then
  TOTAL_GB=$(( $(sysctl -n hw.memsize) / 1024 / 1024 / 1024 ))
else
  TOTAL_GB=$(free -g | awk '/^Mem:/{print $2}')
fi
echo "Detected RAM: ${TOTAL_GB} GB"

if [ "$TOTAL_GB" -ge 16 ]; then
  MODELS="llama3.2 qwen2.5-coder:7b llava:7b"
elif [ "$TOTAL_GB" -ge 8 ]; then
  MODELS="llama3.2 qwen2.5-coder:7b"
else
  MODELS="llama3.2:3b"
  echo "Less than 8 GB RAM: only the small general model will be pulled."
fi

if command -v ollama >/dev/null 2>&1 && curl -fsS --max-time 3 http://localhost:11434/api/tags >/dev/null 2>&1; then
  for model in $MODELS; do
    echo "Pulling $model (this can take a while)..."
    ollama pull "$model" || echo "Warning: could not pull $model - try again later with 'ollama pull $model'"
  done
else
  echo "Ollama is not running, skipping model downloads."
  echo "Once Ollama works, pull models yourself, e.g.: ollama pull llama3.2"
fi

# --- Python venv and dependencies ------------------------------------------
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is not installed. On macOS run: xcode-select --install"
  echo "On Linux install it with your package manager, then re-run setup.sh."
  exit 1
fi
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install -r requirements.txt

# Browser tool: Playwright + Chromium. If this fails, the rest still works -
# the browser tool just reports "browser not installed" until you run
# '.venv/bin/python -m playwright install chromium' yourself. On Linux, if
# Chromium later fails to launch for missing system libraries, run:
#   sudo .venv/bin/python -m playwright install-deps chromium
.venv/bin/python -m playwright install chromium \
  || echo "Warning: Chromium install failed - the browser tool will be unavailable until you install it. Everything else still works."

# --- .env -------------------------------------------------------------------
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example - add hosted API keys there if you use them."
fi

mkdir -p logs data workspace

# --- Autostart --------------------------------------------------------------
if [ "$OS" = "Darwin" ]; then
  PLIST="$HOME/Library/LaunchAgents/com.user.personal-ai-agent.plist"
  mkdir -p "$HOME/Library/LaunchAgents"
  sed "s|__PROJECT_DIR__|$PROJECT_DIR|g" service/com.user.personal-ai-agent.plist > "$PLIST"
  launchctl unload "$PLIST" 2>/dev/null || true
  launchctl load "$PLIST" && echo "Autostart installed (launchd). The agent starts at login."
else
  if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
    SERVICE_DIR="$HOME/.config/systemd/user"
    mkdir -p "$SERVICE_DIR"
    sed "s|__PROJECT_DIR__|$PROJECT_DIR|g" service/personal-ai-agent.service > "$SERVICE_DIR/personal-ai-agent.service"
    systemctl --user daemon-reload
    systemctl --user enable --now personal-ai-agent.service \
      && echo "Autostart installed (systemd user service)."
  else
    echo "No systemd user session found - skipping autostart."
    echo "Start the agent manually with: ./start.sh"
  fi
fi

# --- New-model watcher, every 6 hours ---------------------------------------
CRON_LINE="0 */6 * * * cd $PROJECT_DIR && $PROJECT_DIR/.venv/bin/python backend/watcher.py >> $PROJECT_DIR/logs/watcher.log 2>&1"
if crontab -l 2>/dev/null | grep -q "personal-ai-agent.*watcher.py"; then
  echo "Watcher cron job is already installed."
else
  (crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -
  echo "Watcher scheduled (cron, every 6 hours)."
fi

echo ""
echo "Done. The agent is at http://localhost:8000"
if command -v tailscale >/dev/null 2>&1; then
  echo "Tailscale IP: http://$(tailscale ip -n 1):8000"
fi
echo "Start it manually with ./start.sh, or log out and back in for autostart."
