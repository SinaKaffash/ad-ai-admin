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
    $parts = (Get-Content -LiteralPath $_.FullName -Raw).Trim().Split("|")
    $processId = [int]$parts[0]
    $expectedStartTicks = [long]$parts[1]
    $process = Get-Process -Id $processId -ErrorAction SilentlyContinue

    if ($null -eq $process) {
        Remove-Item -LiteralPath $_.FullName
        return
    }

    if ($process.StartTime.ToUniversalTime().Ticks -ne $expectedStartTicks) {
        Write-Warning "Skipped PID $processId because it was reused by another process."
        Remove-Item -LiteralPath $_.FullName
        return
    }

    Stop-Process -Id $processId
    Remove-Item -LiteralPath $_.FullName
    Write-Host "Stopped $($_.BaseName) (PID $processId)."
}
