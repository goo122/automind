# Rebuild the development services with the project's .env, then test the registered profile.
param([switch]$EnableDemoProject)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$composeArgs = @('compose', '--env-file', (Join-Path $root '.env'),
    '-f', (Join-Path $root 'deploy/compose.dev.yml'))
$previousKey = [Environment]::GetEnvironmentVariable('DEEPSEEK_API_KEY', 'Process')
try {
    # Compose gives the parent environment priority over --env-file.
    Remove-Item Env:DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
    & docker @composeArgs up -d --build --wait backend worker
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & docker @composeArgs exec -T backend automind model probe --profile deepseek-chat
    if ($LASTEXITCODE -ne 0 -or -not $EnableDemoProject) { exit $LASTEXITCODE }
    & docker @composeArgs exec -T backend python -m app.cli.deepseek_demo
    exit $LASTEXITCODE
} finally {
    if ($null -ne $previousKey) { $env:DEEPSEEK_API_KEY = $previousKey }
}
