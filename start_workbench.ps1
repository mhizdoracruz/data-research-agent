$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

$BackendUrl = 'http://127.0.0.1:8000'
$FrontendUrl = 'http://127.0.0.1:3000'
$ApiLog = Join-Path $env:TEMP 'statyra-api.log'
$ApiErr = Join-Path $env:TEMP 'statyra-api.err.log'

$startedBackend = $null
$startedFrontend = $null

function Test-BackendHealthy {
  try {
    $res = Invoke-WebRequest -Uri "$BackendUrl/health" -UseBasicParsing -TimeoutSec 2
    return ($res.StatusCode -ge 200 -and $res.StatusCode -lt 300)
  } catch {
    return $false
  }
}

try {
  if (-not (Test-BackendHealthy)) {
    $pythonExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path $pythonExe)) {
      $pythonExe = 'python'
    }

    $startedBackend = Start-Process `
      -FilePath $pythonExe `
      -ArgumentList '-m', 'uvicorn', 'api.main:app', '--host', '127.0.0.1', '--port', '8000' `
      -WorkingDirectory $RepoRoot `
      -WindowStyle Hidden `
      -RedirectStandardOutput $ApiLog `
      -RedirectStandardError $ApiErr `
      -PassThru

    $ready = $false
    for ($i = 0; $i -lt 40; $i++) {
      if (Test-BackendHealthy) {
        $ready = $true
        break
      }
      Start-Sleep -Milliseconds 500
    }

    if (-not $ready) {
      Write-Warning 'Unable to start the research service. Recent error details:'
      if (Test-Path $ApiErr) {
        Get-Content $ApiErr -Tail 25
      }
      throw 'Backend health check timed out.'
    }
  }

  $startedFrontend = Start-Process `
    -FilePath 'npm.cmd' `
    -ArgumentList '--prefix', 'frontend', 'run', 'dev', '--', '--hostname', '127.0.0.1', '--port', '3000' `
    -WorkingDirectory $RepoRoot `
    -WindowStyle Hidden `
    -PassThru

  Start-Sleep -Seconds 3
  Start-Process $FrontendUrl | Out-Null

  Write-Host 'Statyra Research Agent is running. Close this window or press Ctrl+C to stop.'
  Wait-Process -Id $startedFrontend.Id
} finally {
  if ($startedFrontend -and -not $startedFrontend.HasExited) {
    Stop-Process -Id $startedFrontend.Id -Force -ErrorAction SilentlyContinue
  }
  if ($startedBackend -and -not $startedBackend.HasExited) {
    Stop-Process -Id $startedBackend.Id -Force -ErrorAction SilentlyContinue
  }
}