$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$secretsFile = Join-Path $repoRoot "server/config/secrets.env"
if (-not (Test-Path -LiteralPath $secretsFile)) {
    throw "Missing $secretsFile. Copy server/config/secrets.env.example and set FILESYSTEM_COMPANION_TOKEN first."
}

$tokenLine = Get-Content -LiteralPath $secretsFile |
    Where-Object { $_ -match '^\s*FILESYSTEM_COMPANION_TOKEN\s*=' } |
    Select-Object -First 1
$token = if ($tokenLine) { ($tokenLine -split "=", 2)[1].Trim().Trim('"').Trim("'") }
if (-not $token) {
    throw "Set FILESYSTEM_COMPANION_TOKEN in server/config/secrets.env before starting the local agent."
}

$env:FILESYSTEM_COMPANION_TOKEN = $token
if (-not $env:FILESYSTEM_ALLOWED_ORIGINS) {
    $env:FILESYSTEM_ALLOWED_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"
}

Push-Location $PSScriptRoot
try {
    npm start
} finally {
    Pop-Location
}
