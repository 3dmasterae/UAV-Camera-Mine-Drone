# UAV Camera Mine Drone — one-shot installer
# Run from the repo root:
#     powershell -ExecutionPolicy Bypass -File .\setup.ps1
#
# What it does (safe to re-run):
#   1. Checks Python / Node / pm2 are installed
#   2. Creates .venv311 and installs server/requirements.txt
#   3. Copies server/.env.example -> server/.env   (only if missing)
#   4. Copies firmware/include/secrets.example.h -> secrets.h   (only if missing)
#   5. Installs pm2 globally if missing
#   6. Starts the server under pm2
#   7. Prints the next steps for the firmware + .env edits

$ErrorActionPreference = 'Stop'
$repo = $PSScriptRoot
Set-Location $repo

function Write-Step($msg)  { Write-Host ""; Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)    { Write-Host "    [OK] $msg"    -ForegroundColor Green }
function Write-Warn($msg)  { Write-Host "    [WARN] $msg"  -ForegroundColor Yellow }
function Write-Err($msg)   { Write-Host "    [ERR] $msg"   -ForegroundColor Red }

function Refresh-Path {
    # Pull the latest Machine + User PATH into this session so commands
    # that winget just installed become visible without a reboot.
    $m = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$m;$u"
}

function Ensure-Cmd {
    param(
        [string]$Cmd,              # command name to check (e.g. 'python')
        [string]$WingetId,         # winget package id to install
        [string]$Fallback          # manual-install URL if winget not usable
    )
    if (Get-Command $Cmd -ErrorAction SilentlyContinue) { return $true }

    Write-Host "    $Cmd not found."
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "    Installing $WingetId via winget (this may take a few minutes)..."
        try {
            winget install --id $WingetId --exact --silent --accept-package-agreements --accept-source-agreements | Out-Host
        } catch {
            Write-Err "winget install $WingetId failed: $_"
            Write-Host "    Install manually: $Fallback"
            exit 1
        }
        Refresh-Path
        if (Get-Command $Cmd -ErrorAction SilentlyContinue) {
            Write-Ok "$Cmd installed"
            return $true
        }
        Write-Err "winget reported success but $Cmd still not on PATH."
        Write-Host "    Close this PowerShell window, open a new one, cd back here, and re-run .\setup.ps1"
        exit 1
    }
    Write-Err "$Cmd not installed and winget is not available on this system."
    Write-Host "    Install manually: $Fallback"
    Write-Host "    Then re-run .\setup.ps1"
    exit 1
}

# --------------------------------------------------------------------------
Write-Step "1/7 Checking prerequisites (auto-installing anything missing via winget)"

Ensure-Cmd 'git'    'Git.Git'                 'https://git-scm.com/downloads'
Ensure-Cmd 'python' 'Python.Python.3.12'      'https://www.python.org/downloads/'
Ensure-Cmd 'node'   'OpenJS.NodeJS.LTS'       'https://nodejs.org/'
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Err "npm not found even though Node is installed — close this window, open a new PowerShell, and re-run setup.ps1."
    exit 1
}

$pyver = (python --version 2>&1).ToString()
if ($pyver -notmatch '3\.(11|12)\.') {
    Write-Warn "Python is $pyver — this project is tested on 3.11 / 3.12. Continuing anyway."
} else {
    Write-Ok $pyver
}
Write-Ok "node $(node --version)"
Write-Ok "git $(git --version)"

# --------------------------------------------------------------------------
Write-Step "2/7 Creating Python virtualenv (.venv311)"
if (-not (Test-Path '.venv311')) {
    python -m venv .venv311
    Write-Ok ".venv311 created"
} else {
    Write-Ok ".venv311 already exists"
}

$venvPy = Join-Path $repo '.venv311\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    Write-Err "Expected $venvPy but it is missing. Delete .venv311 and re-run."
    exit 1
}

# --------------------------------------------------------------------------
Write-Step "3/7 Installing Python dependencies"
& $venvPy -m pip install --upgrade pip | Out-Host
& $venvPy -m pip install -r server\requirements.txt | Out-Host
Write-Ok "server/requirements.txt installed"

# --------------------------------------------------------------------------
Write-Step "4/7 Setting up server/.env"
$envPath = 'server\.env'
$envExample = 'server\.env.example'
if (-not (Test-Path $envPath)) {
    Copy-Item $envExample $envPath
    Write-Ok "server/.env created from .env.example — EDIT IT before starting the server"
    Write-Host "    Set at minimum: HTTP_AUTH_PASSWORD, SIMULATION_MODE=false (if using hardware)"
    $editEnv = $true
} else {
    Write-Ok "server/.env already exists — kept as-is"
    $editEnv = $false
}

# --------------------------------------------------------------------------
Write-Step "5/7 Setting up firmware/include/secrets.h"
$secretsPath = 'firmware\include\secrets.h'
$secretsExample = 'firmware\include\secrets.example.h'
if (-not (Test-Path $secretsPath)) {
    Copy-Item $secretsExample $secretsPath
    Write-Ok "firmware/include/secrets.h created — EDIT with your WiFi SSID + password"
    $editSecrets = $true
} else {
    Write-Ok "firmware/include/secrets.h already exists — kept as-is"
    $editSecrets = $false
}

# --------------------------------------------------------------------------
Write-Step "6/7 Installing / verifying pm2"
if (-not (Get-Command pm2 -ErrorAction SilentlyContinue)) {
    Write-Host "    Installing pm2 globally (may require admin)..."
    npm install -g pm2 | Out-Host
}
if (Get-Command pm2 -ErrorAction SilentlyContinue) {
    Write-Ok "pm2 $(pm2 --version)"
} else {
    Write-Err "pm2 install failed. Run 'npm install -g pm2' manually (may need admin)."
    exit 1
}

# --------------------------------------------------------------------------
Write-Step "7/7 Starting the server under pm2"
if ($editEnv) {
    Write-Warn "Skipping auto-start because server/.env still has example values."
    Write-Host "    Edit server/.env, then run: pm2 start ecosystem.config.js"
} else {
    $existing = pm2 list 2>$null | Select-String 'uav-camera-mine-drone'
    if ($existing) {
        pm2 restart uav-camera-mine-drone | Out-Host
        Write-Ok "Restarted existing pm2 process"
    } else {
        pm2 start ecosystem.config.js | Out-Host
        Write-Ok "Started new pm2 process"
    }
    Write-Host ""
    Write-Host "    Dashboard: http://127.0.0.1:5001"
    Write-Host "    Logs:      pm2 logs uav-camera-mine-drone"
}

# --------------------------------------------------------------------------
Write-Host ""
Write-Host "==================================================================" -ForegroundColor Cyan
Write-Host " Setup complete." -ForegroundColor Cyan
Write-Host "==================================================================" -ForegroundColor Cyan

if ($editEnv -or $editSecrets) {
    Write-Host ""
    Write-Host "NEXT STEPS:" -ForegroundColor Yellow
    if ($editEnv) {
        Write-Host "  1. Edit server\.env (set HTTP_AUTH_PASSWORD at minimum)"
        Write-Host "     Then:    pm2 start ecosystem.config.js"
    }
    if ($editSecrets) {
        Write-Host "  2. Edit firmware\include\secrets.h (WiFi SSID + password)"
        Write-Host "     Then open each firmware\(node1|node2|cam)\*.ino in Arduino IDE and upload."
    }
    Write-Host ""
    Write-Host "  Full guide:  SETUP.md"
}
