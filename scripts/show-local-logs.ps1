[CmdletBinding()]
param(
    [ValidateSet("all", "api", "webhook", "worker", "telegram-poller", "frontend", "ollama")]
    [string]$Name = "all",
    [ValidateRange(1, 1000)]
    [int]$Tail = 50,
    [switch]$NoFollow
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$logDirectory = Join-Path $projectRoot ".local\logs"

if (-not (Test-Path -LiteralPath $logDirectory)) {
    throw "No local logs exist yet. Run .\scripts\start-local-windows.ps1 first."
}

$pattern = if ($Name -eq "all") { "*.log" } else { "$Name.*.log" }
$files = @(Get-ChildItem -LiteralPath $logDirectory -Filter $pattern | Sort-Object Name)
if ($files.Count -eq 0) {
    throw "No log files matched '$Name'."
}

Write-Host "Reading $($files.Count) log file(s). Press Ctrl+C to stop following."
if ($NoFollow) {
    Get-Content -LiteralPath $files.FullName -Tail $Tail
}
else {
    # Get-Content -Wait blocks on the first file. Poll all open readers in one
    # process so quiet files cannot hide output from other components.
    $readers = @{}
    try {
        while ($true) {
            foreach ($file in Get-ChildItem -LiteralPath $logDirectory -Filter $pattern) {
                if (-not $readers.ContainsKey($file.FullName)) {
                    $stream = [IO.File]::Open($file.FullName, [IO.FileMode]::Open,
                        [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
                    $reader = [IO.StreamReader]::new($stream, [Text.Encoding]::UTF8, $true)
                    $readers[$file.FullName] = $reader
                    # Retain only the requested tail while establishing the cursor.
                    $recent = [Collections.Generic.Queue[string]]::new()
                    while ($null -ne ($line = $reader.ReadLine())) {
                        $recent.Enqueue($line)
                        if ($recent.Count -gt $Tail) { [void]$recent.Dequeue() }
                    }
                    foreach ($line in $recent) { Write-Output "[$($file.Name)] $line" }
                }
                $reader = $readers[$file.FullName]
                if ($reader.BaseStream.Length -lt $reader.BaseStream.Position) {
                    $reader.DiscardBufferedData()
                    [void]$reader.BaseStream.Seek(0, [IO.SeekOrigin]::Begin)
                }
                while ($null -ne ($line = $reader.ReadLine())) {
                    Write-Output "[$($file.Name)] $line"
                }
            }
            Start-Sleep -Milliseconds 250
        }
    }
    finally {
        foreach ($reader in $readers.Values) { $reader.Dispose() }
    }
}
