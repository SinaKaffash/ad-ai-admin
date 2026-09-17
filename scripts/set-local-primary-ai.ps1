[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateNotNullOrEmpty()]
    [string]$Model,

    [string]$ChatCompletionsUrl
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$envPath = Join-Path $projectRoot ".env"

if (-not (Test-Path -LiteralPath $envPath)) {
    throw "Missing .env. Copy .env.windows.example to .env and configure it first."
}

$normalizedModel = $Model.Trim()
if ($normalizedModel.Length -gt 160 -or $normalizedModel.IndexOfAny([char[]]"`r`n") -ge 0) {
    throw "Model must be a single-line provider model ID between 1 and 160 characters."
}

$normalizedUrl = $null
if ($PSBoundParameters.ContainsKey("ChatCompletionsUrl")) {
    $normalizedUrl = $ChatCompletionsUrl.Trim().TrimEnd("/")
    $parsedUrl = $null
    if (-not [Uri]::TryCreate($normalizedUrl, [UriKind]::Absolute, [ref]$parsedUrl) -or
        $parsedUrl.Scheme -notin @("http", "https") -or
        [string]::IsNullOrWhiteSpace($parsedUrl.Host)) {
        throw "ChatCompletionsUrl must be an absolute HTTP(S) URL."
    }
}

$lines = @(Get-Content -LiteralPath $envPath)

function Set-DotEnvValue {
    param(
        [string]$Name,
        [string]$Value
    )

    $pattern = "^{0}=" -f [regex]::Escape($Name)
    for ($index = 0; $index -lt $script:lines.Count; $index++) {
        if ($script:lines[$index] -match $pattern) {
            $script:lines[$index] = "$Name=$Value"
            return
        }
    }
    $script:lines += "$Name=$Value"
}

Set-DotEnvValue -Name "AD_OPS_AI_PROVIDER" -Value "openai_compatible"
Set-DotEnvValue -Name "AD_OPS_AI_PRIMARY_MODEL" -Value $normalizedModel
if ($null -ne $normalizedUrl) {
    Set-DotEnvValue -Name "AD_OPS_AI_PRIMARY_CHAT_COMPLETIONS_URL" -Value $normalizedUrl
}

# Keep a private backup and restore it on failure. Windows' File.Replace is not
# available for every local ACL/endpoint-security configuration, so use a
# portable guarded write instead of making model changes depend on it.
$changeId = [guid]::NewGuid().ToString("N")
$backupPath = "$envPath.$changeId.bak"
try {
    Copy-Item -LiteralPath $envPath -Destination $backupPath -ErrorAction Stop
    try {
        [System.IO.File]::WriteAllLines(
            $envPath,
            [string[]]$lines,
            [System.Text.UTF8Encoding]::new($false)
        )
    }
    catch {
        Copy-Item -LiteralPath $backupPath -Destination $envPath -Force -ErrorAction SilentlyContinue
        throw
    }
}
finally {
    if (Test-Path -LiteralPath $backupPath) {
        Remove-Item -LiteralPath $backupPath -Force
    }
}

Write-Host "Configured OpenAI-compatible primary model: $normalizedModel"
if ($null -ne $normalizedUrl) {
    Write-Host "Configured chat-completions URL: $normalizedUrl"
}
Write-Host "Restart the worker to apply the new setting: .\scripts\stop-local-windows.ps1; .\scripts\start-local-windows.ps1"
