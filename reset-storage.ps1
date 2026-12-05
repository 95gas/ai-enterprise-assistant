[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = "High")]
param()

$ErrorActionPreference = "Stop"
$repositoryRoot = Split-Path -Parent $PSCommandPath
$dockerDirectory = Join-Path $repositoryRoot "docker"
$composeFile = Join-Path $dockerDirectory "docker-compose.yml"
$secretsFile = Join-Path $repositoryRoot "config\secrets.env"
$evaluationConfig = Join-Path $repositoryRoot "services\evaluation\config\evaluation.yaml"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker is required to reset the Compose-backed stores."
}

$composeArguments = @(
    "compose",
    "--project-directory", $dockerDirectory,
    "--file", $composeFile
)
if (Test-Path -LiteralPath $secretsFile -PathType Leaf) {
    $composeArguments += @("--env-file", $secretsFile)
}

$composeJson = & docker @composeArguments config --format json
if ($LASTEXITCODE -ne 0) {
    throw "Unable to resolve the Docker Compose configuration."
}
$composeConfig = ($composeJson -join [Environment]::NewLine) | ConvertFrom-Json
$projectName = $composeConfig.name
if ([string]::IsNullOrWhiteSpace($projectName)) {
    throw "Docker Compose did not provide a project name."
}

$logicalVolumes = @(
    "postgres_data",
    "neo4jdata",
    "s3data",
    "redisdata",
    "temporaldata",
    "eval_results"
)
$volumesToRemove = @()
foreach ($logicalName in $logicalVolumes) {
    $volumeProperty = $composeConfig.volumes.PSObject.Properties[$logicalName]
    if ($null -eq $volumeProperty) {
        throw "Expected Compose volume '$logicalName' was not found; no storage was reset."
    }

    $volumeDefinition = $volumeProperty.Value
    if ($volumeDefinition.external) {
        throw "Compose volume '$logicalName' is external; refusing to remove it."
    }

    $physicalName = $volumeDefinition.name
    if ([string]::IsNullOrWhiteSpace($physicalName)) {
        $physicalName = "${projectName}_${logicalName}"
    }
    $volumesToRemove += $physicalName
}

$evaluationLine = Get-Content -LiteralPath $evaluationConfig |
    Where-Object { $_ -match '^\s*json_dir\s*:' } |
    Select-Object -First 1
if (-not $evaluationLine) {
    throw "Could not find json_dir in '$evaluationConfig'; no storage was reset."
}
$evaluationRelativePath = (($evaluationLine -split ":", 2)[1] -split "#", 2)[0].Trim().Trim('"').Trim("'")
if ([string]::IsNullOrWhiteSpace($evaluationRelativePath)) {
    throw "The evaluation json_dir is empty; no storage was reset."
}

if ([IO.Path]::IsPathRooted($evaluationRelativePath)) {
    $evaluationDirectory = [IO.Path]::GetFullPath($evaluationRelativePath)
} else {
    $evaluationDirectory = [IO.Path]::GetFullPath(
        (Join-Path (Join-Path $repositoryRoot "services\evaluation") $evaluationRelativePath)
    )
}
$evaluationRoot = [IO.Path]::GetFullPath((Join-Path $repositoryRoot "services\evaluation")).TrimEnd("\", "/") +
    [IO.Path]::DirectorySeparatorChar
if (-not $evaluationDirectory.StartsWith($evaluationRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Evaluation results must be inside services/evaluation; refusing to delete '$evaluationDirectory'."
}

$evaluationFiles = @()
if (Test-Path -LiteralPath $evaluationDirectory -PathType Container) {
    $evaluationFiles = @(Get-ChildItem -LiteralPath $evaluationDirectory -Filter "*.json" -File)
}

Write-Host "Compose project: $projectName"
Write-Host "Storage volumes to remove: $($volumesToRemove -join ', ')"
Write-Host "Evaluation JSON files to remove: $($evaluationFiles.Count)"
Write-Warning "Stop any locally launched application services before continuing. This script stops the Compose stack."

if (-not $PSCmdlet.ShouldProcess(
    $projectName,
    "Stop Compose services and permanently delete the listed storage volumes and evaluation JSON files"
)) {
    return
}

& docker @composeArguments down --remove-orphans
if ($LASTEXITCODE -ne 0) {
    throw "Docker Compose could not stop the project; no volumes were removed."
}

$existingVolumes = @(& docker volume ls --format "{{.Name}}")
if ($LASTEXITCODE -ne 0) {
    throw "Unable to list Docker volumes."
}
foreach ($volumeName in $volumesToRemove) {
    if ($existingVolumes -contains $volumeName) {
        & docker volume rm $volumeName
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to remove Docker volume '$volumeName'."
        }
    } else {
        Write-Host "Already empty: $volumeName"
    }
}

foreach ($file in $evaluationFiles) {
    Remove-Item -LiteralPath $file.FullName
}

Write-Host "Storage reset complete. The next Compose startup will initialize empty stores."
Write-Host "Start the stack with: docker compose --file docker\docker-compose.yml --env-file config\secrets.env up -d"
