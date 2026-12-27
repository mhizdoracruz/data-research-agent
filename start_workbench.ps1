$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$FrontendDir = Join-Path $RootDir "frontend"

if (-not (Test-Path $VenvPython)) {
    throw "Virtual environment Python not found at $VenvPython"
}

Write-Host "Starting FastAPI Research Backend on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$RootDir'; & '$VenvPython' -m uvicorn api.main:app --reload --port 8000"
)

Start-Sleep -Seconds 2

Write-Host "Starting Next.js Research Workbench on http://localhost:3000 ..." -ForegroundColor Green
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$FrontendDir'; npm run dev"
)

Write-Host "`nWorkbench URL: http://localhost:3000" -ForegroundColor Yellow
Write-Host "API Docs URL:  http://127.0.0.1:8000/docs" -ForegroundColor Yellow
