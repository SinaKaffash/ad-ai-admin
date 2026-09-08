[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$runDirectory = Join-Path $projectRoot ".local\run"

if (-not (Test-Path -LiteralPath $runDirectory)) {
    Write-Host "No local process records found."
    exit 0
}

Get-ChildItem -LiteralPath $runDirectory -Filter "*.pid" | ForEach-Object {
    $rawRecord = Get-Content -LiteralPath $_.FullName -Raw
    $parts = if ($null -eq $rawRecord) { @() } else { $rawRecord.Trim().Split("|") }
    $processId = 0
    $expectedStartTicks = 0L
    if ($parts.Count -ne 2 -or
        -not [int]::TryParse($parts[0], [ref]$processId) -or
        -not [long]::TryParse($parts[1], [ref]$expectedStartTicks)) {
        Write-Warning "Removed malformed process record $($_.Name)."
        Remove-Item -LiteralPath $_.FullName
        return
    }
    $process = Get-Process -Id $processId -ErrorAction SilentlyContinue

    if ($null -eq $process) {
        Remove-Item -LiteralPath $_.FullName
        return
    }

    try {
        $actualStartTicks = $process.StartTime.ToUniversalTime().Ticks
    }
    catch {
        Write-Warning "Skipped PID $processId because its start time is inaccessible."
        Remove-Item -LiteralPath $_.FullName
        return
    }

    if ($actualStartTicks -ne $expectedStartTicks) {
        Write-Warning "Skipped PID $processId because it was reused by another process."
        Remove-Item -LiteralPath $_.FullName
        return
    }

    Stop-Process -Id $processId
    Remove-Item -LiteralPath $_.FullName
    Write-Host "Stopped $($_.BaseName) (PID $processId)."
}
