@echo off
REM ============================================================================
REM  Personal AI Agent - Windows installer - double-click to install.
REM
REM  0. Checks prerequisites (Python 3.11+, Git) and auto-installs them
REM     with winget when missing; if winget cannot do it, it prints the
REM     exact download link and stops.
REM  0b. .env handling: if you copied your own .env into this folder it is
REM     used as-is and never overwritten; otherwise .env is created from
REM     .env.example (paste your API keys there afterwards).
REM  1. If there is no Python virtual environment yet, runs setup.ps1
REM     - installs Ollama if missing, pulls local models that fit RAM,
REM       creates .venv, installs dependencies and Playwright.
REM  2. If .venv already exists, just checks dependencies are installed.
REM  3. Creates a Desktop shortcut AND a Start Menu shortcut, both
REM     pointing at start-agent.bat in this folder.
REM  4. Creates a Startup-folder shortcut so the agent starts at logon.
REM     Startup folder is used instead of Task Scheduler because the
REM     scheduler task needs an elevated prompt and failed on this
REM     machine; the Startup shortcut works without elevation.
REM  5. If WSL Kali is installed, creates a Startup shortcut
REM     "Keep Kali Alive" and starts it, so the Kali agent on port 8001
REM     is always ready.
REM  6. Starts the agent if it is not already running, and opens
REM     http://localhost:8000 in the default browser.
REM
REM  The install stays in THIS folder. Do NOT move the folder after
REM  installing - the shortcuts and the .env file point here.
REM  Safe to re-run; it will not delete your .env, chat history,
REM  memory, or saved logins.
REM ============================================================================
setlocal
cd /d "%~dp0"
set "PROJECT=%CD%"

echo Personal AI Agent - Windows installer
echo Installing in: %PROJECT%
echo.

REM --- 0. Prerequisites: Python 3.11+ and Git --------------------------------
REM Checked first, because setup.ps1 needs Python and a fresh PC may have
REM neither. Each one is auto-installed with winget when missing; if winget
REM cannot do it, the installer prints the exact download link and stops.
where python >nul 2>&1
if not errorlevel 1 goto :have_python
echo Python not found - installing Python 3.12 via winget...
winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto :no_python
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PATH=%LOCALAPPDATA%\Programs\Python\Python313;%LOCALAPPDATA%\Programs\Python\Python313\Scripts;%PATH%"
where python >nul 2>&1
if not errorlevel 1 goto :have_python
goto :no_python
:have_python
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 echo Warning: Python 3.11+ is recommended; an older Python is installed. Continuing anyway.
where git >nul 2>&1
if not errorlevel 1 goto :have_git
echo Git not found - installing Git via winget...
winget install --id Git.Git -e --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto :no_git
if exist "%ProgramFiles%\Git\bin\git.exe" set "PATH=%ProgramFiles%\Git\bin;%PATH%"
if exist "%LOCALAPPDATA%\Programs\Git\bin\git.exe" set "PATH=%LOCALAPPDATA%\Programs\Git\bin;%PATH%"
where git >nul 2>&1
if not errorlevel 1 goto :have_git
goto :no_git
:have_git
echo Prerequisites OK: Python and Git found.
echo.

REM --- 0b. API keys (.env) ----------------------------------------------------
REM If you copied your own .env into this folder (next to install.bat),
REM it is used as-is and NEVER overwritten - so your keys work on this PC.
REM If there is no .env, one is created from .env.example; paste your API
REM keys into it afterwards. Local Ollama models need no key at all.
if exist ".env" goto :have_env
if not exist ".env.example" goto :no_env_example
copy /y ".env.example" ".env" >nul
echo Created .env from .env.example.
echo   Hosted models need an API key in .env (Gemini, Groq, DeepSeek, Venice).
echo   To use YOUR keys here, copy your .env file into this folder and
echo   re-run install.bat - it will be used as-is.
goto :env_done
:have_env
echo Using your existing .env - your API keys are kept.
goto :env_done
:no_env_example
echo No .env and no .env.example found - continuing without hosted keys.
echo Local Ollama models will still work.
:env_done
echo.

REM --- 1/2. Virtual environment + dependencies ------------------------------
if exist ".venv\Scripts\python.exe" goto :have_venv
echo No virtual environment found - running full setup.
echo This installs Ollama and pulls models; it can take a while.
powershell -NoProfile -ExecutionPolicy Bypass -File "%PROJECT%\setup.ps1"
if errorlevel 1 goto :setup_failed
goto :venv_done
:have_venv
echo Virtual environment found - checking dependencies...
".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
".venv\Scripts\pip.exe" install --quiet -r requirements.txt
echo Dependencies OK.
:venv_done

REM --- Make sure the runtime folders exist ----------------------------------
if not exist "logs" mkdir logs
if not exist "data" mkdir data
if not exist "workspace" mkdir workspace

REM --- 3/4. Shortcuts - Desktop, Start Menu, Startup ------------------------
echo Creating shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = New-Object -ComObject WScript.Shell; $target = '%PROJECT%\start-agent.bat'; $desktop = [Environment]::GetFolderPath('Desktop'); $startMenu = Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs'; $startup = [Environment]::GetFolderPath('Startup'); foreach ($folder in @($desktop, $startMenu, $startup)) { $lnk = Join-Path $folder 'Personal AI Agent.lnk'; $sc = $s.CreateShortcut($lnk); $sc.TargetPath = $target; $sc.WorkingDirectory = '%PROJECT%'; $sc.Description = 'Personal AI Agent - local AI'; $sc.WindowStyle = 7; $sc.Save(); Write-Host ('  created ' + $lnk); }"

REM --- 5. Keep Kali alive, if Kali is installed ------------------------------
wsl --list --quiet 2>nul | findstr /i /c:"kali-linux" >nul
if not errorlevel 1 goto :no_kali
echo Kali found - creating Keep Kali Alive auto-start...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = New-Object -ComObject WScript.Shell; $startup = [Environment]::GetFolderPath('Startup'); $lnk = Join-Path $startup 'Keep Kali Alive.lnk'; $sc = $s.CreateShortcut($lnk); $sc.TargetPath = 'powershell.exe'; $sc.Arguments = '-WindowStyle Hidden -NoProfile -ExecutionPolicy Bypass -File \"%PROJECT%\keep-kali-alive.ps1\"'; $sc.WorkingDirectory = '%PROJECT%'; $sc.Description = 'Keeps WSL Kali alive so the Kali AI agent is always ready'; $sc.WindowStyle = 7; $sc.Save(); Write-Host ('  created ' + $lnk);"
start "" /min powershell -WindowStyle Hidden -NoProfile -ExecutionPolicy Bypass -File "%PROJECT%\keep-kali-alive.ps1"
echo Kali holder started.
:no_kali

REM --- 6. Start the agent if it is not running, then open it ----------------
powershell -NoProfile -Command "try { $h = Invoke-RestMethod -Uri http://localhost:8000/api/health -TimeoutSec 3; if ($h.ok) { exit 0 } else { exit 1 } } catch { exit 1 }"
if not errorlevel 1 goto :already_running
echo Starting the agent...
start "" /min "%PROJECT%\start-agent.bat"
echo Waiting for it to come up...
powershell -NoProfile -Command "$t=0; while ($t -lt 30) { try { $h=Invoke-RestMethod -Uri http://localhost:8000/api/health -TimeoutSec 3; if ($h.ok) { Write-Host 'Agent is up at http://localhost:8000'; exit 0 } } catch { }; Start-Sleep 2; $t+=2 }; Write-Host 'Agent did not answer in 30 seconds - check the agent window.'"
goto :open_browser
:already_running
echo Agent is already running at http://localhost:8000
:open_browser
echo Opening http://localhost:8000 ...
start "" "http://localhost:8000"

echo.
echo Done. The agent is installed like a normal app:
echo   Desktop shortcut:  Personal AI Agent
echo   Start Menu:        Personal AI Agent under Programs
echo   Auto-start:        runs at logon via Startup folder
echo   Web UI:            http://localhost:8000
echo.
echo To uninstall: delete the shortcuts above, remove this folder, and
echo uninstall Ollama from Settings if you no longer want it.
pause
exit /b 0

:no_python
echo.
echo Python could not be installed automatically.
echo Download it from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH" during install), then re-run install.bat.
pause
exit /b 1

:no_git
echo.
echo Git could not be installed automatically.
echo Download it from https://git-scm.com/download/win
echo then re-run install.bat.
pause
exit /b 1

:setup_failed
echo.
echo setup.ps1 reported an error. Fix what it printed and re-run install.bat.
pause
exit /b 1
