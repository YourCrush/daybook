<#
.SYNOPSIS
  Sets up Daybook: installs uv if needed, creates the app's private Python
  environment, downloads the speech model, and adds a desktop shortcut.

.DESCRIPTION
  Everything stays inside this folder (.venv) and your user profile:
  no admin rights, no system Python, no system CUDA, no WSL or Docker changes.
  Safe to run again at any time; it only fills in what's missing.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1
#>
param(
    [switch]$NoShortcut,     # skip creating the desktop shortcut
    [switch]$SkipModel,      # skip downloading the speech model now (it downloads on first use)
    [ValidateSet("cohere-transcribe-2", "cohere-transcribe-2-nano")]
    [string]$Model = "cohere-transcribe-2",
    # Don't use Claude: download this language model and write summaries, to-dos and
    # answers on this computer. You can also choose this later in Settings.
    [ValidateSet("gemma-4-e4b", "gemma-4-12b", "gemma-4-26b")]
    [string]$LocalAI
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

function Write-Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

# 1. uv (manages Python and the app's packages)
Write-Step "Checking for uv"
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
    $wingetUv = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\astral-sh.uv_*\uv.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($wingetUv) { $uv = $wingetUv.FullName }
}
if (-not $uv) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "Installing uv with winget..."
        winget install --id astral-sh.uv -e --accept-source-agreements --accept-package-agreements
        $wingetUv = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\astral-sh.uv_*\uv.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($wingetUv) { $uv = $wingetUv.FullName }
    }
    if (-not $uv) {
        throw "Couldn't install uv automatically. Install it from https://docs.astral.sh/uv/ and run this script again."
    }
}
Write-Host "Using $uv"

# 2. Python environment (.venv in this folder; PyTorch with its own CUDA libraries)
Write-Step "Installing Daybook's Python packages (the first run downloads about 3 GB)"
& $uv sync --frozen
if ($LASTEXITCODE -ne 0) { throw "uv sync failed." }

$python = Join-Path $root ".venv\Scripts\python.exe"
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"

Write-Step "Checking the GPU"
& $python -c "import torch; print('GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none found (transcription will be slow on the CPU)')"

# 3. Speech model
if (-not $SkipModel) {
    Write-Step "Downloading the speech and search models"
    & $python -m daybook.app --download-model $Model
    if ($LASTEXITCODE -ne 0) { throw "Model download failed. You can run this script again to retry." }
}

# 4. Optional: a language model to use instead of Claude
if ($LocalAI) {
    Write-Step "Downloading the local language model"
    & $python -m daybook.app --local-ai $LocalAI
    if ($LASTEXITCODE -ne 0) { throw "The local model didn't download. Run this script again to pick up where it stopped." }
}

# 5. Desktop shortcut
if (-not $NoShortcut) {
    Write-Step "Creating the desktop shortcut"
    $desktop = [Environment]::GetFolderPath("Desktop")
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut((Join-Path $desktop "Daybook.lnk"))
    $link.TargetPath = $pythonw
    $link.Arguments = "-m daybook.app"
    $link.WorkingDirectory = $root
    $link.Description = "Daybook voice journal"
    $icon = Join-Path $root "src\daybook\web\daybook.ico"
    if (Test-Path $icon) { $link.IconLocation = $icon }
    $link.Save()
    Write-Host "Added Daybook to your desktop."
}

Write-Host "`nDaybook is ready." -ForegroundColor Green
Write-Host "Open it from the desktop shortcut, or run:  .\.venv\Scripts\python.exe -m daybook.app"
Write-Host "Your journal is kept in $env:USERPROFILE\Daybook"
