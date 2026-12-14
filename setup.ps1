# UAV Camera Mine Drone - one-shot installer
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

# Let this user run .ps1 wrappers such as pm2.ps1 in normal PowerShell windows.
# Without this, "pm2 ..." fails with "running scripts is disabled on this system".
try {
    $pol = Get-ExecutionPolicy -Scope CurrentUser
    if ($pol -eq 'Undefined' -or $pol -eq 'Restricted' -or $pol -eq 'AllSigned') {
        Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned -Force
        Write-Ok "PowerShell script policy set to RemoteSigned for this user (lets pm2 run)"
    }
} catch {
    Write-Warn "Could not change the PowerShell script policy: $_"
    Write-Host "    If 'pm2' later says scripts are disabled, use 'pm2.cmd' instead of 'pm2'."
}

Ensure-Cmd 'git'    'Git.Git'                 'https://git-scm.com/downloads'
Ensure-Cmd 'node'   'OpenJS.NodeJS.LTS'       'https://nodejs.org/'
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Err "npm not found even though Node is installed - close this window, open a new PowerShell, and re-run setup.ps1."
    exit 1
}
Write-Ok "node $(node --version)"
Write-Ok "git $(git --version)"

# Python: the project needs 3.11 or 3.12. A newer Python (3.13+) cannot install
# the pinned packages (numpy<2), so never build the venv with one.
function Get-PyVersion($exe, $extraArgs) {
    try {
        $out = & $exe @extraArgs -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0) { return ("$out").Trim() }
    } catch {}
    return $null
}
function Find-GoodPython {
    # 1) py launcher with an explicit version  2) plain 'python' if it is 3.11/3.12
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in '3.11', '3.12') {
            if ((Get-PyVersion 'py' @("-$v")) -eq $v) { return @{ Exe = 'py'; Args = @("-$v"); Ver = $v } }
        }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        $v = Get-PyVersion 'python' @()
        if ($v -eq '3.11' -or $v -eq '3.12') { return @{ Exe = 'python'; Args = @(); Ver = $v } }
    }
    return $null
}

$py = Find-GoodPython
if (-not $py) {
    Write-Host "    Python 3.11 not found (a different version may be installed - that is fine, 3.11 is added alongside it)."
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Err "winget is not available. Install Python 3.11 from https://www.python.org/downloads/ and re-run .\setup.ps1"
        exit 1
    }
    winget install --id Python.Python.3.11 --exact --silent --accept-package-agreements --accept-source-agreements | Out-Host
    Refresh-Path
    $py = Find-GoodPython
    if (-not $py) {
        Write-Err "Python 3.11 was installed but is not visible yet."
        Write-Host "    Close this PowerShell window, open a new one, cd back here, and re-run .\setup.ps1"
        exit 1
    }
}
Write-Ok "Python $($py.Ver) ($($py.Exe) $($py.Args -join ' '))"

# --------------------------------------------------------------------------
Write-Step "2/7 Creating Python virtualenv (.venv311)"
$venvPy = Join-Path $repo '.venv311\Scripts\python.exe'
if (Test-Path '.venv311') {
    $have = if (Test-Path $venvPy) { Get-PyVersion $venvPy @() } else { $null }
    if ($have -ne '3.11' -and $have -ne '3.12') {
        Write-Warn ".venv311 was built with Python '$have' (needs 3.11/3.12) - rebuilding it"
        Remove-Item -Recurse -Force '.venv311'
    }
}
if (-not (Test-Path '.venv311')) {
    & $py.Exe @($py.Args) -m venv .venv311
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) {
        Write-Err "Creating the virtualenv failed. See the error above."
        exit 1
    }
    Write-Ok ".venv311 created with Python $($py.Ver)"
} else {
    Write-Ok ".venv311 already exists (Python $(Get-PyVersion $venvPy @()))"
}

# --------------------------------------------------------------------------
Write-Step "3/7 Installing Python dependencies"
& $venvPy -m pip install --upgrade pip | Out-Host
& $venvPy -m pip install -r server\requirements.txt | Out-Host
if ($LASTEXITCODE -ne 0) {
    Write-Err "pip could not install server\requirements.txt - see the error above."
    Write-Host "    Fix the problem (often: no internet, or a proxy), then re-run .\setup.ps1"
    exit 1
}
$importsOk = $false
try {
    & $venvPy -c "import flask, requests, amqtt, paho.mqtt, cv2, numpy" 2>$null
    $importsOk = ($LASTEXITCODE -eq 0)
} catch { $importsOk = $false }
if (-not $importsOk) {
    Write-Err "Packages installed but the server's imports still fail. Run:"
    Write-Host "    .\.venv311\Scripts\python.exe -m pip install -r server\requirements.txt"
    Write-Host "    and send the error output."
    exit 1
}
Write-Ok "server/requirements.txt installed and verified"

# --------------------------------------------------------------------------
Write-Step "4/7 Setting up server/.env"
$envPath = 'server\.env'
$envExample = 'server\.env.example'
if (-not (Test-Path $envPath)) {
    Copy-Item $envExample $envPath
    Write-Ok "server/.env created with default settings"
} else {
    Write-Ok "server/.env already exists - kept as-is"
}

# --------------------------------------------------------------------------
Write-Step "5/7 Setting up firmware/include/secrets.h"
$secretsPath = 'firmware\include\secrets.h'
$secretsExample = 'firmware\include\secrets.example.h'
if (-not (Test-Path $secretsPath)) {
    Copy-Item $secretsExample $secretsPath
    Write-Ok "firmware/include/secrets.h created (put your WiFi in it before flashing the boards)"
} else {
    Write-Ok "firmware/include/secrets.h already exists - kept as-is"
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
$ErrorActionPreference = 'Continue'   # pm2 writes normal output to stderr
$existing = (pm2 jlist | Out-String) -match '"name":"uav-camera-mine-drone"'
if ($existing) {
    pm2 restart uav-camera-mine-drone | Out-Host
} else {
    pm2 start ecosystem.config.js | Out-Host
}
pm2 save | Out-Null

# Wait for the dashboard to answer (401 = up, it just wants the login)
$up = $false
for ($i = 0; $i -lt 30 -and -not $up; $i++) {
    Start-Sleep -Seconds 1
    try {
        Invoke-WebRequest -Uri 'http://127.0.0.1:5001/' -UseBasicParsing -TimeoutSec 2 | Out-Null
        $up = $true
    } catch {
        if ($_.Exception.Response) { $up = $true }
    }
}

Write-Host ""
Write-Host "==================================================================" -ForegroundColor Cyan
if ($up) {
    Write-Host " Setup complete - server is running." -ForegroundColor Cyan
} else {
    Write-Host " Setup finished, but the server is NOT answering on port 5001." -ForegroundColor Red
}
Write-Host "==================================================================" -ForegroundColor Cyan
Write-Host ""
if (-not $up) {
    Write-Host "  Last server log lines:" -ForegroundColor Yellow
    pm2 logs uav-camera-mine-drone --lines 25 --nostream | Out-Host
    Write-Host ""
    Write-Host "  Send the lines above if you need help. To see the error live, run:"
    Write-Host "    pm2 stop uav-camera-mine-drone"
    Write-Host "    .\.venv311\Scripts\python.exe server\app.py"
    exit 1
}
Write-Host "  Dashboard:  http://127.0.0.1:5001"
Write-Host "  Login:      admin / changeme   (change in server\.env, then pm2 restart uav-camera-mine-drone)"
Write-Host "  Logs:       pm2 logs uav-camera-mine-drone"
Write-Host ""
Write-Host "  To flash the ESP32 boards: put your WiFi name + password in"
Write-Host "  firmware\include\secrets.h, then upload node1, node2 and cam from Arduino IDE."
Write-Host "  Full guide: SETUP.md"
