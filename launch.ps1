$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Host "The virtual environment is missing. Run .\install.ps1 first." -ForegroundColor Yellow
    exit 1
}
if (-not (Test-Path (Join-Path $ProjectRoot ".env"))) {
    Write-Host ".env is missing. Run .\install.ps1 first." -ForegroundColor Yellow
    exit 1
}

Write-Host "Starting Independent AI with the listener and HTTPS settings from .env"
Write-Host "Press Ctrl+C to stop. Do not forward this port from your router or expose it to the public internet."
& $Python (Join-Path $ProjectRoot "run_server.py")
