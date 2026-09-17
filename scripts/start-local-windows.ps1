[CmdletBinding()]
param(
    [switch]$IncludeWebhook,
    [switch]$SkipWorker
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
    if ($null -ne (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)) {
        return $true
    }
    return $null -ne (netstat -ano | Select-String -Pattern "^\s*TCP\s+\S+:$Port\s+\S+\s+LISTENING\s+\d+\s*$" | Select-Object -First 1)
}

function Test-OllamaReady {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 3
        return $response.StatusCode -eq 200
    }
    catch {
        return $false
    }
}

# Make secret references available to child processes without putting credentials
# in command lines. The local .env is the source of truth for AD_OPS_* settings:
# otherwise a stale value inherited from PowerShell can override a recently edited
# .env file, while Pydantic still reports the inherited model in worker traces.
# Non-AD_OPS secrets retain process-environment precedence so they can be supplied
# by a secure shell or secret manager rather than committed to .env.
Get-Content -LiteralPath (Join-Path $projectRoot ".env") | ForEach-Object {
    if ($_ -match '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        $name = $Matches[1]
        $value = $Matches[2]
        if ($name.StartsWith("AD_OPS_", [System.StringComparison]::OrdinalIgnoreCase) -or
            -not [Environment]::GetEnvironmentVariable($name, "Process")) {
            [Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
}

function Wait-LocalListener {
    param(
        [int]$Port,
        [System.Diagnostics.Process]$Process,
        [string]$ErrorLog,
        [int]$TimeoutSeconds = 30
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
        if ($null -ne $Process -and $Process.HasExited) {
            throw "Process exited before opening port $Port. See $ErrorLog"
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

    # No listener means any prior record for this port-bound process is stale.
    $pidFile = Join-Path $runDirectory "$Name.pid"
    Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue

    $stdout = Join-Path $logDirectory "$Name.stdout.log"
    $stderr = Join-Path $logDirectory "$Name.stderr.log"
    $process = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList `
        -WorkingDirectory $WorkingDirectory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    $listener = Wait-LocalListener -Port $Port -Process $process -ErrorLog $stderr
        if ($Name -eq "ollama" -and $listener.OwningProcess -ne $process.Id) {
            # A separately managed Ollama instance won the startup race. Do not
            # write its PID to our run directory or let the stop script kill it.
            if (-not $process.HasExited) {
                Stop-Process -Id $process.Id -ErrorAction SilentlyContinue
            }
            if (Test-OllamaReady) {
                Write-Host "Ollama became available at http://127.0.0.1:$Port; reusing it."
                return
            }
            throw "Ollama port $Port was claimed by another process that is not healthy."
        }
        $listenerProcess = Get-Process -Id $listener.OwningProcess -ErrorAction Stop
    $record = "$($listenerProcess.Id)|$($listenerProcess.StartTime.ToUniversalTime().Ticks)"
    Set-Content -LiteralPath $pidFile -Value $record
    Write-Host "Started $Name (PID $($listenerProcess.Id)); logs: $stderr"
}

# Apply additive, versioned schema changes before any API, webhook, or worker
# process can read the database.  This prevents a newly deployed worker from
# repeatedly consuming Telegram work against an older schema.
Write-Host "Applying database migrations..."
& $python -m alembic -c (Join-Path $projectRoot "backend\alembic.ini") upgrade head
if ($LASTEXITCODE -ne 0) {
    throw "Database migration failed; local processes were not started."
}

function Start-LocalBackgroundProcess {
    param(
        [string]$Name,
        [string]$FilePath,
        [string[]]$ArgumentList,
        [string]$WorkingDirectory
    )

    $pidFile = Join-Path $runDirectory "$Name.pid"
    if (Test-Path -LiteralPath $pidFile) {
        $rawRecord = Get-Content -LiteralPath $pidFile -Raw
        $parts = if ($null -eq $rawRecord) { @() } else { $rawRecord.Trim().Split("|") }
        if ($parts.Count -eq 2) {
            $recordedId = 0
            $recordedTicks = 0L
            if ([int]::TryParse($parts[0], [ref]$recordedId) -and
                [long]::TryParse($parts[1], [ref]$recordedTicks)) {
                $existing = Get-Process -Id $recordedId -ErrorAction SilentlyContinue
                try {
                    if ($null -ne $existing -and
                        $null -ne $existing.StartTime -and
                        $existing.StartTime.ToUniversalTime().Ticks -eq $recordedTicks) {
                        Write-Host "$Name is already running (PID $($existing.Id))"
                        return
                    }
                }
                catch {
                    # A stale PID may now belong to a protected Windows service whose
                    # start time is inaccessible. It is not a process launched by us.
                }
            }
        }
        Remove-Item -LiteralPath $pidFile
    }

    $stdout = Join-Path $logDirectory "$Name.stdout.log"
    $stderr = Join-Path $logDirectory "$Name.stderr.log"
    $process = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList `
        -WorkingDirectory $WorkingDirectory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    Start-Sleep -Milliseconds 750
    if ($process.HasExited) {
        throw "$Name exited during startup. See $stderr"
    }
    $record = "$($process.Id)|$($process.StartTime.ToUniversalTime().Ticks)"
    Set-Content -LiteralPath $pidFile -Value $record
    Write-Host "Started $Name (PID $($process.Id)); logs: $stderr"
}

if (Test-LocalPort -Port 11434) {
    if (-not (Test-OllamaReady)) {
        throw "Port 11434 is occupied, but the listener is not a healthy Ollama server."
    }
    Write-Host "Ollama is already healthy at http://127.0.0.1:11434; reusing it."
}
else {
    try {
        Start-LocalProcess -Name "ollama" -FilePath "ollama.exe" `
            -ArgumentList @("serve") -WorkingDirectory $projectRoot -Port 11434
    }
    catch {
        if (Test-OllamaReady) {
            Write-Host "Ollama became available at http://127.0.0.1:11434; reusing it."
        }
        else {
            throw
        }
    }
}

Start-LocalProcess -Name "api" -FilePath $python `
    -ArgumentList @("-m", "ad_ops.entrypoints.windows_server", "api", "--host", "127.0.0.1", "--port", "8000") `
    -WorkingDirectory $projectRoot -Port 8000

$pollingEnabled = -not [string]::IsNullOrWhiteSpace($env:AD_OPS_TELEGRAM_POLLING_ACCOUNT_ID)
$startWebhook = $IncludeWebhook -or $pollingEnabled

if ($startWebhook) {
    Start-LocalProcess -Name "webhook" -FilePath $python `
        -ArgumentList @("-m", "ad_ops.entrypoints.windows_server", "webhook", "--host", "127.0.0.1", "--port", "8001") `
        -WorkingDirectory $projectRoot -Port 8001
}

if (-not $SkipWorker) {
    Start-LocalBackgroundProcess -Name "worker" -FilePath $python `
        -ArgumentList @("-m", "ad_ops.entrypoints.local_worker") `
        -WorkingDirectory $projectRoot
}

if ($pollingEnabled) {
    Start-LocalBackgroundProcess -Name "telegram-poller" -FilePath $python `
        -ArgumentList @("-m", "ad_ops.entrypoints.telegram_poller") `
        -WorkingDirectory $projectRoot
}

Start-LocalProcess -Name "frontend" -FilePath "npm.cmd" `
    -ArgumentList @("run", "dev", "--", "--hostname", "127.0.0.1", "--port", "3000") `
    -WorkingDirectory (Join-Path $projectRoot "frontend") -Port 3000

Write-Host "Dashboard: http://127.0.0.1:3000"
Write-Host "API docs:  http://127.0.0.1:8000/docs"
if ($startWebhook) { Write-Host "Webhook:   http://127.0.0.1:8001/docs" }
Write-Host "Use .\scripts\stop-local-windows.ps1 to stop processes started by this script."
