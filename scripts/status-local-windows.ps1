[CmdletBinding()]
param()

$ErrorActionPreference = "Continue"
$targets = @(
    @{ Name = "dashboard"; Port = 3000; Uri = "http://127.0.0.1:3000" },
    @{ Name = "api"; Port = 8000; Uri = "http://127.0.0.1:8000/health/ready" },
    @{ Name = "webhook"; Port = 8001; Uri = "http://127.0.0.1:8001/health/live" },
    @{ Name = "ollama"; Port = 11434; Uri = "http://127.0.0.1:11434/api/tags" }
)

$rows = foreach ($target in $targets) {
    $listening = $null -ne (
        netstat -ano | Select-String -Pattern "^\s*TCP\s+\S+:$($target.Port)\s+\S+\s+LISTENING\s+\d+\s*$" |
            Select-Object -First 1
    )
    $http = "not-running"
    if ($listening) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri $target.Uri -TimeoutSec 3
            $http = [string]$response.StatusCode
        }
        catch {
            $http = "failed"
        }
    }
    [pscustomobject]@{
        Component = $target.Name
        Port = $target.Port
        Listening = $listening
        HTTP = $http
    }
}

$rows | Format-Table -AutoSize

$projectRoot = Split-Path -Parent $PSScriptRoot
$runDirectory = Join-Path $projectRoot ".local\run"
if (Test-Path -LiteralPath $runDirectory) {
    Write-Host "Guarded process records:"
    Get-ChildItem -LiteralPath $runDirectory -Filter "*.pid" | Sort-Object Name |
        ForEach-Object {
            $rawRecord = Get-Content -LiteralPath $_.FullName -Raw
            $parts = if ($null -eq $rawRecord) { @() } else { $rawRecord.Trim().Split("|") }
            $recordState = "stale"
            if ($parts.Count -eq 2) {
                $recordedId = 0
                $recordedTicks = 0L
                if ([int]::TryParse($parts[0], [ref]$recordedId) -and
                    [long]::TryParse($parts[1], [ref]$recordedTicks)) {
                    $process = Get-Process -Id $recordedId -ErrorAction SilentlyContinue
                    try {
                        if ($null -ne $process -and
                            $process.StartTime.ToUniversalTime().Ticks -eq $recordedTicks) {
                            $recordState = "running (PID $recordedId)"
                        }
                    }
                    catch {
                        $recordState = "stale"
                    }
                }
            }
            Write-Host "  $($_.BaseName): $recordState"
        }
}
