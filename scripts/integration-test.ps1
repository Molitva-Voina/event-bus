[CmdletBinding()]
param([switch]$KeepRunning)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$envFile = Join-Path $projectRoot '.env'
$stateDirectory = Join-Path $projectRoot 'tests\.state'
$projectName = 'molitva-event-bus-acceptance'

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker is required for the integration test.' }
if (-not (Test-Path -LiteralPath $envFile)) { & (Join-Path $PSScriptRoot 'new-dev-env.ps1') }
New-Item -ItemType Directory -Force $stateDirectory | Out-Null

$networkName = 'molitva-backend'
$networkLine = Get-Content -LiteralPath $envFile | Where-Object { $_ -like 'MOLITVA_NETWORK_NAME=*' } | Select-Object -First 1
if ($networkLine) { $networkName = $networkLine.Substring($networkLine.IndexOf('=') + 1) }
& docker network inspect $networkName *> $null
if ($LASTEXITCODE -ne 0) {
    & docker network create $networkName | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Cannot create Docker network $networkName" }
}

$compose = @(
    'compose', '-p', $projectName,
    '--project-directory', $projectRoot,
    '--env-file', $envFile,
    '-f', (Join-Path $projectRoot 'docker-compose.yml'),
    '-f', (Join-Path $projectRoot 'docker-compose.test.yml')
)

try {
    & docker @compose build integration-test
    if ($LASTEXITCODE -ne 0) { throw 'Integration client build failed' }
    & docker @compose up -d --wait --wait-timeout 180 rabbitmq
    if ($LASTEXITCODE -ne 0) { throw 'RabbitMQ did not start' }
    & docker @compose run --rm rabbitmq-bootstrap
    if ($LASTEXITCODE -ne 0) { throw 'User bootstrap failed' }
    & docker @compose run --rm integration-test prepare
    if ($LASTEXITCODE -ne 0) { throw 'Persistent publish phase failed' }

    & docker @compose restart rabbitmq
    if ($LASTEXITCODE -ne 0) { throw 'RabbitMQ restart failed' }
    & docker @compose up -d --wait --wait-timeout 180 rabbitmq
    if ($LASTEXITCODE -ne 0) { throw 'RabbitMQ did not become healthy after restart' }
    & docker @compose run --rm rabbitmq-bootstrap
    if ($LASTEXITCODE -ne 0) { throw 'Idempotent user bootstrap after restart failed' }
    & docker @compose run --rm integration-test verify
    if ($LASTEXITCODE -ne 0) { throw 'Verification phase failed' }

    Write-Host 'PASS: AMQP acceptance scenario completed.' -ForegroundColor Green
} finally {
    if (-not $KeepRunning) {
        & docker @compose down --volumes --remove-orphans
    }
}
