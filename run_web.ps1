$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

$pythonCommand = Get-Command python -ErrorAction SilentlyContinue
$pythonExe = $null
$pythonArgs = @()

if ($pythonCommand) {
    $pythonExe = $pythonCommand.Source
}

if (-not $pythonExe) {
    $pythonCommand = Get-Command py -ErrorAction SilentlyContinue
    if ($pythonCommand) {
        $pythonExe = $pythonCommand.Source
        $pythonArgs = @("-3")
    }
}

if (-not $pythonExe) {
    $bundledPython = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    if (Test-Path $bundledPython) {
        $pythonExe = $bundledPython
    }
}

if (-not $pythonExe) {
    Write-Host "Python was not found. Install Python 3.10+ from https://www.python.org/downloads/ and enable Add python.exe to PATH."
    exit 1
}

$venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $venvPython)) {
    Write-Host "Creating local Python environment..."
    & $pythonExe @pythonArgs -m venv .venv
}

Write-Host "Installing project dependencies..."
& $venvPython -m pip install -r requirements.txt

Write-Host "Starting StockAgent at http://localhost:5000"
& $venvPython app.py
