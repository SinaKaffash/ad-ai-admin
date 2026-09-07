[CmdletBinding()]
param(
    [switch]$IncludeWebhook
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$runDirectory = Join-Path $projectRoot ".local\run"
$logDirectory = Join-Path $projectRoot ".local\logs"
$venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
$python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { "python" }

if (-not (Test-Path -LiteralPath (Join-Path $projectRoot ".env"))) {
    throw "Missing .env. Copy .env.windows.example to .env and set its secrets first."
}

New-Item -ItemType Directory -Force -Path $runDirectory, $logDirectory | Out-Null

function Test-LocalPort {
    param([int]$Port)
    return $null -ne (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}

function Start-LocalProcess {
    param(
        [string]$Name,
        [string]$FilePath,
        [string[]]$ArgumentList,
        [string]$WorkingDirectory,
        [int]$Port
    )

    if (Test-LocalPort -Port $Port) {
        Write-Host "$Name already has a listener on http://127.0.0.1:$Port"
        return
    }

    $stdout = Join-Path $logDirectory "$Name.stdout.log"
    $stderr = Join-Path $logDirectory "$Name.stderr.log"
    $process = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList `
        -WorkingDirectory $WorkingDirectory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    $record = "$($process.Id)|$($process.StartTime.ToUniversalTime().Ticks)"
    Set-Content -LiteralPath (Join-Path $runDirectory "$Name.pid") -Value $record
    Write-Host "Started $Name (PID $($process.Id)); logs: $stderr"
}

Start-LocalProcess -Name "api" -FilePath $python `
    -ArgumentList @("-m", "ad_ops.entrypoints.windows_server", "api", "--host", "127.0.0.1", "--port", "8000") `
    -WorkingDirectory $projectRoot -Port 8000

if ($IncludeWebhook) {
    Start-LocalProcess -Name "webhook" -FilePath $python `
        -ArgumentList @("-m", "ad_ops.entrypoints.windows_server", "webhook", "--host", "127.0.0.1", "--port", "8001") `
        -WorkingDirectory $projectRoot -Port 8001
}

Start-LocalProcess -Name "frontend" -FilePath "npm.cmd" `
    -ArgumentList @("run", "dev", "--", "--hostname", "127.0.0.1", "--port", "3000") `
    -WorkingDirectory (Join-Path $projectRoot "frontend") -Port 3000

Write-Host "Dashboard: http://127.0.0.1:3000"
Write-Host "API docs:  http://127.0.0.1:8000/docs"
Write-Host "Use .\scripts\stop-local-windows.ps1 to stop processes started by this script."
