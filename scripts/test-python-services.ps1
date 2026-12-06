param(
    [string[]] $Service = @()
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$servicesRoot = Join-Path $repoRoot "services"

if ($Service.Count -eq 0) {
    $Service = Get-ChildItem $servicesRoot -Directory |
        Where-Object { Test-Path (Join-Path $_.FullName "pyproject.toml") } |
        ForEach-Object { $_.Name }
}

foreach ($name in $Service) {
    $project = Join-Path $servicesRoot $name
    if (-not (Test-Path (Join-Path $project "pyproject.toml"))) {
        throw "No Python project found for service '$name'."
    }

    Write-Host "=== ${name}: syncing isolated environment ==="
    uv sync --project $project --locked --group dev
    if ($LASTEXITCODE -ne 0) { throw "uv sync failed for $name." }

    Write-Host "=== ${name}: checking imported packages ==="
    uv run --project $project --locked python (Join-Path $PSScriptRoot "check_service_dependencies.py") $name
    if ($LASTEXITCODE -ne 0) { throw "Dependency check failed for $name." }

    $tests = Join-Path $project "tests"
    if (Test-Path $tests) {
        Write-Host "=== ${name}: running pytest ==="
        $previousPythonPath = $env:PYTHONPATH
        $env:PYTHONPATH = "$(Join-Path $project 'src');$(Join-Path $repoRoot 'packages/common');$repoRoot"
        Push-Location $project
        try {
            uv run --project $project --locked python -m pytest tests -p no:cacheprovider
            if ($LASTEXITCODE -ne 0) { throw "Tests failed for $name." }
        } finally {
            Pop-Location
            $env:PYTHONPATH = $previousPythonPath
        }
    } else {
        Write-Host "=== ${name}: no service-local tests yet ==="
    }
}
