[CmdletBinding()]
param([switch]$Force)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$target = Join-Path $projectRoot '.env'

if ((Test-Path -LiteralPath $target) -and -not $Force) {
    throw '.env already exists. Use -Force only when intentional credential rotation is safe.'
}

function New-Secret([int]$Bytes = 32) {
    $buffer = [byte[]]::new($Bytes)
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($buffer) } finally { $generator.Dispose() }
    return [Convert]::ToBase64String($buffer).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

$lines = @(
    'RABBITMQ_ADMIN_USER=molitva-admin'
    "RABBITMQ_ADMIN_PASSWORD=$(New-Secret)"
    "RABBITMQ_ERLANG_COOKIE=$(New-Secret -Bytes 48)"
    "RABBITMQ_IDENTITY_PASSWORD=$(New-Secret)"
    "RABBITMQ_CONTENT_PASSWORD=$(New-Secret)"
    "RABBITMQ_COMMUNITY_PASSWORD=$(New-Secret)"
    "RABBITMQ_PRAYER_PASSWORD=$(New-Secret)"
    "RABBITMQ_TRANSCRIBER_PASSWORD=$(New-Secret)"
    "RABBITMQ_NOTIFICATIONS_PASSWORD=$(New-Secret)"
    "RABBITMQ_MONITORING_PASSWORD=$(New-Secret)"
    'RABBITMQ_AMQP_BIND_ADDRESS=127.0.0.1'
    'RABBITMQ_MANAGEMENT_BIND_ADDRESS=127.0.0.1'
    'RABBITMQ_MEMORY_LIMIT=1g'
    'RABBITMQ_CPU_LIMIT=1.0'
    'MOLITVA_NETWORK_NAME=molitva-backend'
    'DOCKER_LOG_MAX_SIZE=10m'
    'DOCKER_LOG_MAX_FILE=5'
)

[IO.File]::WriteAllLines($target, $lines, [Text.UTF8Encoding]::new($false))
Write-Host "Created $target with random development-only credentials."
