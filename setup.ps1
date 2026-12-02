# Setup for the personal AI agent on Windows.
# Installs Ollama (if missing), pulls local models that fit this machine's
# RAM, creates a Python venv, installs dependencies, sets up autostart at
# logon and schedules the new-model watcher (every 6 hours). Safe to re-run.
# Run it from PowerShell in this folder:  .\setup.ps1

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir
Write-Host "Setting up the personal AI agent on Windows ($ProjectDir)"

# --- Ollama ---------------------------------------------------------------
$ollama = Get-Command ollama -ErrorAction SilentlyContinue
if ($ollama) {
    Write-Host "Ollama is already installed."
} else {
    Write-Host "Ollama not found, trying winget..."
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        winget install --id Ollama.Ollama -e --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE -ne 0) {
            Write-Host "winget install did not succeed. Download Ollama from https://ollama.com/download/windows"
            Write-Host "then re-run this script. Continuing with the rest of setup..."
        }
        # Refresh PATH so `ollama` works in this session.
        $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                    [System.Environment]::GetEnvironmentVariable("Path", "User")
    } else {
        Write-Host "winget is not available. Download Ollama from https://ollama.com/download/windows"
        Write-Host "then re-run this script. Continuing with the rest of setup..."
    }
}

# Make sure Ollama is serving before pulling models.
$ollamaUp = $false
try {
    Invoke-RestMethod -Uri "http://localhost:11434/api/tags" -TimeoutSec 3 -ErrorAction Stop | Out-Null
    $ollamaUp = $true
} catch {
    if (Get-Command ollama -ErrorAction SilentlyContinue) {
        Write-Host "Starting Ollama in the background..."
        Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden
        Start-Sleep -Seconds 5
        try {
            Invoke-RestMethod -Uri "http://localhost:11434/api/tags" -TimeoutSec 3 -ErrorAction Stop | Out-Null
            $ollamaUp = $true
        } catch { $ollamaUp = $false }
    }
}

# --- How much RAM? Pick models that fit. ----------------------------------
$totalGB = [math]::Floor((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
Write-Host "Detected RAM: $totalGB GB"
if ($totalGB -ge 16) {
    $models = @("llama3.2", "qwen2.5-coder:7b", "llava:7b")
} elseif ($totalGB -ge 8) {
    $models = @("llama3.2", "qwen2.5-coder:7b")
} else {
    $models = @("llama3.2:3b")
    Write-Host "Less than 8 GB RAM: only the small general model will be pulled."
}

if ($ollamaUp) {
    foreach ($model in $models) {
        Write-Host "Pulling $model (this can take a while)..."
        try { ollama pull $model } catch { Write-Host "Warning: could not pull $model - try again later with 'ollama pull $model'" }
    }
} else {
    Write-Host "Ollama is not running, skipping model downloads."
    Write-Host "Once Ollama works, pull models yourself, e.g.: ollama pull llama3.2"
}

# --- Python venv and dependencies ------------------------------------------
$python = Get-Command py -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command python -ErrorAction SilentlyContinue }
if (-not $python) {
    Write-Host "Python is not installed. Get it from https://www.python.org/downloads/windows/"
    Write-Host "(tick 'Add python.exe to PATH' during install), then re-run setup.ps1."
    exit 1
}
if (-not (Test-Path ".venv")) {
    if ($python.Name -eq "py.exe") { py -m venv .venv } else { python -m venv .venv }
}
.venv\Scripts\pip.exe install --quiet --upgrade pip
.venv\Scripts\pip.exe install -r requirements.txt

# Browser tool: Playwright + Chromium. If this fails, the rest still works -
# the browser tool just reports "browser not installed" until you run
# '.venv\Scripts\python.exe -m playwright install chromium' yourself.
try {
    .venv\Scripts\python.exe -m playwright install chromium
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Warning: Chromium install failed - run '.venv\Scripts\python.exe -m playwright install chromium' later. Everything else still works."
    }
} catch {
    Write-Host "Warning: Chromium install failed - the browser tool will be unavailable until you install it. Everything else still works."
}

# --- .env -------------------------------------------------------------------
if (-not (Test-Path ".env")) {
    Copy-Item .env.example .env
    Write-Host "Created .env from .env.example - add hosted API keys there if you use them."
}

New-Item -ItemType Directory -Force -Path logs, data, workspace | Out-Null

# --- Autostart at logon (Task Scheduler) ------------------------------------
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
try {
    $action = New-ScheduledTaskAction -Execute "$ProjectDir\start-agent.bat" -WorkingDirectory $ProjectDir
    $trigger = New-ScheduledTaskTrigger -AtLogOn
    Register-ScheduledTask -TaskName "Personal AI Agent" -Action $action -Trigger $trigger `
        -Settings $settings -User $env:USERNAME -RunLevel Limited -Force | Out-Null
    Write-Host "Autostart installed (Task Scheduler, at logon)."
} catch {
    Write-Host "Could not create the autostart task: $($_.Exception.Message)"
    Write-Host "Start the agent manually with start-agent.bat"
}

# --- New-model watcher, every 6 hours (Task Scheduler) ----------------------
try {
    $watcherAction = New-ScheduledTaskAction -Execute "$ProjectDir\.venv\Scripts\python.exe" `
        -Argument "backend\watcher.py" -WorkingDirectory $ProjectDir
    $watcherTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date) `
        -RepetitionInterval (New-TimeSpan -Hours 6) -RepetitionDuration (New-TimeSpan -Days 365)
    Register-ScheduledTask -TaskName "Personal AI Agent - Model Watcher" -Action $watcherAction `
        -Trigger $watcherTrigger -Settings $settings -User $env:USERNAME -RunLevel Limited -Force | Out-Null
    Write-Host "Watcher scheduled (Task Scheduler, every 6 hours)."
} catch {
    Write-Host "Could not create the watcher task: $($_.Exception.Message)"
}

Write-Host ""
Write-Host "Done. The agent is at http://localhost:8000"
try {
    $tsIp = (tailscale ip -n 1).Trim()
    if ($tsIp) { Write-Host "Tailscale IP: http://${tsIp}:8000" }
} catch { }
Write-Host "Start it manually with start-agent.bat, or sign out and back in for autostart."
