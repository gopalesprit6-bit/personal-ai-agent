@echo off
REM Chrome (AI Agent) - Windows launcher.
REM Starts Chrome with the remote-debugging port the personal AI agent
REM needs to see and help on your tabs (TryHackMe, GitHub, any site).
REM If Chrome is already running WITHOUT the flag, Chrome ignores the
REM flag on a new window - so this closes Chrome first and relaunches
REM it. Your tabs restore on relaunch (Chrome's "On startup" setting).
tasklist /FI "IMAGENAME eq chrome.exe" 2>nul | find /I "chrome.exe" >nul
if %errorlevel%==0 (
  echo Chrome is running without the debugging port - restarting it with the flag...
  taskkill /IM chrome.exe /F >nul 2>&1
  timeout /t 3 /nobreak >nul
)
start "" "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222
echo Chrome started with debugging port 9222.
