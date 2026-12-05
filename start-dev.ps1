param(
    [string[]]$Services = @(
        "server",
        "chat-service",
        "auth-service",
        "rag-service",
        "md-maker",
        "md-ingestor",
        "temporal-worker",
        "evaluation",
        "client"
    ),
    [ValidateSet(
        "server",
        "gateway-service",
        "chat-service",
        "auth-service",
        "rag-service",
        "md-maker",
        "md-ingestor",
        "temporal-worker",
        "evaluation",
        "client"
    )]
    [string]$Service,
    [ValidateSet("cpu", "cuda")]
    [string]$Device = "cpu",
    [string]$Theme = "askme"
)

$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSCommandPath
$composeFile = Join-Path $repositoryRoot "docker\docker-compose.yml"
$secretsFile = Join-Path $repositoryRoot "config\secrets.env"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker is required. Install Docker Desktop/Engine and Compose v2."
}
if (-not (Test-Path -LiteralPath $secretsFile -PathType Leaf)) {
    throw "Missing '$secretsFile'. Copy config/secrets.env.example to config/secrets.env and configure it first."
}

if ($PSBoundParameters.ContainsKey("Service")) {
    $Services = @($Service)
}

$composeServices = foreach ($item in $Services) {
    if ($item -eq "gateway-service") { "server" } else { $item }
}
$validComposeServices = @(
    "server",
    "chat-service",
    "auth-service",
    "rag-service",
    "md-maker",
    "md-ingestor",
    "temporal-worker",
    "evaluation",
    "client"
)
foreach ($item in $composeServices) {
    if ($item -notin $validComposeServices) {
        throw "Unknown service '$item'. Valid services: $($validComposeServices -join ', ')."
    }
}

$env:THEME = $Theme
$env:DEVICE = $Device
$arguments = @(
    "compose",
    "--file", $composeFile,
    "--env-file", $secretsFile,
    "up", "-d", "--build"
) + $composeServices

Write-Host "Starting Compose services: $($composeServices -join ', ')"
Write-Host "Theme: $Theme | Device: $Device"
& docker @arguments
if ($LASTEXITCODE -ne 0) {
    throw "Docker Compose failed to start the selected services."
}

Write-Host "Services are starting. Inspect them with: docker compose --file docker\docker-compose.yml --env-file config\secrets.env ps"
Write-Host "The local filesystem agent is started separately; see docs/local_filesystem.md."
