#!/bin/bash
# Chrome (AI Agent) — starts Chrome with the remote-debugging port the
# personal AI agent needs to see and help on your tabs.
# If Chrome is already running WITHOUT the flag, it is restarted so the
# port opens (Chrome restores your tabs on relaunch).
if ss -tln 2>/dev/null | grep -q ":9222"; then
  echo "Chrome debugging port 9222 is already open."
  google-chrome >/dev/null 2>&1 &
  exit 0
fi
if pgrep -x chrome >/dev/null; then
  echo "Chrome is running without the debugging port — restarting it with the flag..."
  pkill -x chrome
  sleep 3
  pkill -9 -x chrome 2>/dev/null
  sleep 1
fi
google-chrome --remote-debugging-port=9222 >/dev/null 2>&1 &
echo "Chrome started with debugging port 9222."
