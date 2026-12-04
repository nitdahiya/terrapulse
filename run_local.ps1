# Start TerraPulse locally on Windows
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location "$Root\backend"
Write-Host "Starting TerraPulse at http://127.0.0.1:8000 ..." -ForegroundColor Green
& "$Root\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
