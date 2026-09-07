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

# Make non-AD_OPS secret references available to child processes without putting
# credentials in command lines. Existing process-level variables take precedence.
Get-Content -LiteralPath (Join-Path $projectRoot ".env") | ForEach-Object {
    if ($_ -match '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        $name = $Matches[1]
        $value = $Matches[2]
        if (-not [Environment]::GetEnvironmentVariable($name, "Process")) {
            [Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
}

function Wait-LocalListener {
    param(
        [int]$Port,
        [int]$TimeoutSeconds = 15
    )

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        $listener = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($null -ne $listener) {
            return $listener
        }

        # Some Windows installations do not surface newly-created listeners through
        # Get-NetTCPConnection, even though netstat and HTTP clients can see them.
        $netstatPattern = "^\s*TCP\s+\S+:$Port\s+\S+\s+LISTENING\s+(\d+)\s*$"
        $netstatListener = netstat -ano | Select-String -Pattern $netstatPattern |
            Select-Object -First 1
        if ($null -ne $netstatListener) {
            return [pscustomobject]@{
                OwningProcess = [int]$netstatListener.Matches[0].Groups[1].Value
            }
        }
        Start-Sleep -Milliseconds 200
    } while ((Get-Date) -lt $deadline)

    throw "Process did not start listening on http://127.0.0.1:$Port within $TimeoutSeconds seconds."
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
    $listener = Wait-LocalListener -Port $Port
    $listenerProcess = Get-Process -Id $listener.OwningProcess -ErrorAction Stop
    $record = "$($listenerProcess.Id)|$($listenerProcess.StartTime.ToUniversalTime().Ticks)"
    Set-Content -LiteralPath (Join-Path $runDirectory "$Name.pid") -Value $record
    Write-Host "Started $Name (PID $($listenerProcess.Id)); logs: $stderr"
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
