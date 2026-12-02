# Keep Kali (WSL2) alive - Windows side
#
# WSL2 shuts a distro down ~15-30 seconds after its last process exits,
# which kills the Kali agent (port 8001) even though nothing crashed.
# This script keeps Kali alive forever by running a 1-hour sleep inside
# Kali in a loop. Run it at Windows logon (the installer creates a
# Startup shortcut for it) or by hand:
#   powershell -WindowStyle Hidden -NoProfile -ExecutionPolicy Bypass ^
#     -File "C:\Users\gopal\Documents\PersonalAIAgent\keep-kali-alive.ps1"
#
# It does nothing except hold WSL open. Starting Kali also triggers
# systemd, which starts the Personal AI Agent service (port 8001) on
# boot, so the agent is ready whenever you open it. If the agent ever
# stops, the systemd service restarts it (Restart=on-failure).
# To stop the holder, close this PowerShell window or stop the process
# named "powershell" running this file.

$ErrorActionPreference = "Continue"
while ($true) {
    # One hour of sleep inside Kali. If WSL is already running this just
    # adds a sleeping process; if it is stopped, this boots it (and with
    # it, systemd and the agent service).
    wsl -d kali-linux sleep 3600 2>$null
    # Brief pause before the next hold, so a fast exit does not spin.
    Start-Sleep -Seconds 5
}
