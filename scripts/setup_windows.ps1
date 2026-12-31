<#
.SYNOPSIS
    Windows 11 environment bootstrap script for J.A.R.V.I.S.
.DESCRIPTION
    Automates:
    - NVIDIA GPU / CUDA baseline check (nvidia-smi) & CUDA_VISIBLE_DEVICES validation
    - Python .venv creation (prefers Python 3.11 via uv/py if present, else Python 3.11+)
    - Backend pip dependency + CUDA 12 DLL installation inside .venv
    - CUDA DLL discovery check (cublas64_12.dll, cudnn_ops64_9.dll)
    - Node.js/npm/npx, FFmpeg, Rust/Cargo, MSVC Build Tools, WebView2, and Antigravity CLI verification
    - Allowlisted workspace folder provisioning
    - Final preflight verification via scripts/doctor.py
#>

[CmdletBinding()]
param(
    [switch]$SkipFolderCreation
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

Write-Host "=== J.A.R.V.I.S. Windows 11 Bootstrap ===" -ForegroundColor Cyan
Write-Host "Repository root: $RepoRoot"

# 1. GPU / NVIDIA driver & CUDA_VISIBLE_DEVICES check
Write-Host "`n[1/6] Checking NVIDIA GPU & CUDA compatibility..." -ForegroundColor Yellow
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    nvidia-smi --query-gpu=name,driver_version,memory.total,memory.free --format=csv,noheader
} else {
    Write-Warning "nvidia-smi not found on PATH. GPU acceleration for faster-whisper may be unavailable."
}

$UserCudaVis = [Environment]::GetEnvironmentVariable("CUDA_VISIBLE_DEVICES", "User")
$ProcCudaVis = $env:CUDA_VISIBLE_DEVICES
foreach ($pair in @(
    @{ Scope = "Process"; Value = $ProcCudaVis },
    @{ Scope = "User"; Value = $UserCudaVis }
)) {
    if ($null -ne $pair.Value -and $pair.Value.Trim() -notin @("", "0")) {
        Write-Warning "$($pair.Scope) env CUDA_VISIBLE_DEVICES='$($pair.Value)' masks GPU 0 on single-GPU laptops and breaks faster-whisper/ctranslate2 CUDA. Clear it or set it to 0."
    }
}

# 2. Virtual environment (.venv) creation
Write-Host "`n[2/6] Preparing Python virtual environment (.venv)..." -ForegroundColor Yellow
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        Write-Host "Creating .venv via uv (Python 3.11)..."
        uv venv .venv --python 3.11
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $pyList = & py -0p 2>$null
        $ErrorActionPreference = $prevEap
        $py311 = $pyList | Select-String "3\.11"
        if ($py311) {
            Write-Host "Creating .venv via py -3.11..."
            py -3.11 -m venv .venv
        } else {
            Write-Host "Creating .venv via py -3..."
            py -3 -m venv .venv
        }
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        Write-Host "Creating .venv via default python..."
        python -m venv .venv
    } else {
        throw "No Python interpreter (uv, py, or python) found on PATH."
    }
} else {
    Write-Host ".venv already exists at $VenvPython"
}

& $VenvPython --version

# 3. Install Python dependencies + CUDA 12 DLL wheels inside .venv
Write-Host "`n[3/6] Installing Python dependencies & CUDA 12 DLLs into .venv..." -ForegroundColor Yellow
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r (Join-Path $RepoRoot "backend\requirements.txt") nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
$PthFile = Join-Path $RepoRoot ".venv\Lib\site-packages\jarvis_workspace.pth"
Set-Content -Path $PthFile -Value $RepoRoot -Encoding ASCII

# 4. CUDA DLL path verification inside .venv
Write-Host "`n[4/6] Verifying CUDA 12 Windows DLLs inside .venv..." -ForegroundColor Yellow
$SitePackages = Join-Path $RepoRoot ".venv\Lib\site-packages"
$CublasDll = Join-Path $SitePackages "nvidia\cublas\bin\cublas64_12.dll"
$CudnnDll = Join-Path $SitePackages "nvidia\cudnn\bin\cudnn_ops64_9.dll"
Write-Host "cublas64_12.dll  : $(Test-Path $CublasDll) ($CublasDll)"
Write-Host "cudnn_ops64_9.dll: $(Test-Path $CudnnDll) ($CudnnDll)"

# 5. Verify external runtimes (Node.js, FFmpeg, Rust/Cargo, MSVC, WebView2, Antigravity)
Write-Host "`n[5/6] Checking external runtimes (Node.js, FFmpeg, Rust/Cargo, MSVC, WebView2, Antigravity)..." -ForegroundColor Yellow
$ToolChecks = @(
    @{ Name = "node"; Hint = "Install Node.js LTS (winget install OpenJS.NodeJS.LTS)" },
    @{ Name = "npm"; Hint = "Installed with Node.js LTS" },
    @{ Name = "npx"; Hint = "Installed with Node.js LTS" },
    @{ Name = "ffmpeg"; Hint = "Install FFmpeg (winget install Gyan.FFmpeg)" },
    @{ Name = "rustc"; Hint = "Install Rustup (winget install Rustlang.Rustup) for Tauri v2" },
    @{ Name = "cargo"; Hint = "Installed with Rustup" },
    @{ Name = "antigravity.cmd"; Hint = "Verify D:\Antigravity\bin\antigravity.cmd on PATH or in .env" }
)
foreach ($tool in $ToolChecks) {
    $found = Get-Command $tool.Name -ErrorAction SilentlyContinue
    if ($found) {
        Write-Host ("[OK]   {0,-15} -> {1}" -f $tool.Name, $found.Source) -ForegroundColor Green
    } else {
        Write-Warning ("[MISS] {0,-15} -> {1}" -f $tool.Name, $tool.Hint)
    }
}

$VsWhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
$MsvcPath = ""
if (Test-Path $VsWhere) {
    $MsvcPath = (& $VsWhere -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath | Select-Object -First 1)
}
if ($MsvcPath) {
    Write-Host ("[OK]   {0,-15} -> {1}" -f "msvc", $MsvcPath) -ForegroundColor Green
} else {
    Write-Warning "[MISS] msvc            -> Install Visual Studio Build Tools (Desktop development with C++) for Tauri v2"
}

$Wv2Key = "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
$Wv2 = Get-ItemProperty -Path $Wv2Key -ErrorAction SilentlyContinue
if ($Wv2 -and $Wv2.pv) {
    Write-Host ("[OK]   {0,-15} -> WebView2 {1}" -f "webview2", $Wv2.pv) -ForegroundColor Green
} else {
    Write-Warning "[MISS] webview2        -> Install Microsoft Edge WebView2 Runtime for Tauri v2"
}

# 6. Provision allowlisted workspace folders
Write-Host "`n[6/6] Provisioning allowlisted workspace folders..." -ForegroundColor Yellow
$AllowlistedFolders = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "JarvisWorkspace"),
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Projects"),
    (Join-Path ([Environment]::GetFolderPath("MyDocuments")) "JarvisNotes")
)
if (-not $SkipFolderCreation) {
    foreach ($folder in $AllowlistedFolders) {
        if (-not (Test-Path $folder)) {
            New-Item -ItemType Directory -Path $folder -Force | Out-Null
            Write-Host "Created: $folder" -ForegroundColor Green
        } else {
            Write-Host "Exists : $folder"
        }
    }
} else {
    Write-Host "Skipped folder creation (-SkipFolderCreation)."
}

Write-Host "`nRunning scripts/doctor.py preflight check..." -ForegroundColor Cyan
& $VenvPython (Join-Path $RepoRoot "scripts\doctor.py")
$DoctorExit = $LASTEXITCODE
if ($DoctorExit -ne 0) {
    exit $DoctorExit
}
