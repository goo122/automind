# Dot-source in a dedicated PowerShell process from the repository root.
$ErrorActionPreference = 'Stop'
if (!(Test-Path -LiteralPath './deploy/compose.dev.yml')) { throw 'Run from the repository root' }
foreach ($line in Get-Content -LiteralPath './.env.example' -Encoding utf8) {
    if ($line -match '^([A-Z0-9_]+)=(.*)$') {
        [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim().Trim('"'), 'Process')
    }
}
$env:POSTGRES_HOST_PORT='35432'
$env:S3_API_HOST_PORT='35900'
$env:S3_CONSOLE_HOST_PORT='35901'
$env:BACKEND_HOST_PORT='35800'
$env:FRONTEND_HOST_PORT='35880'
$env:E2E_BASE_URL='http://127.0.0.1:35880'
$env:S3_ENDPOINT_URL='http://127.0.0.1:35900'
$env:MODEL_PROVIDER='fake'
$env:PYTHONUTF8='1'
$env:DR_LEDGER_PATH=(Join-Path $env:TEMP 'automind-f15-ledger.jsonl')
foreach ($key in 'MIGRATOR_DATABASE_URL','DATABASE_URL','WORKER_DATABASE_URL','ANALYTICS_DATABASE_URL') {
    $url = [Environment]::GetEnvironmentVariable($key)
    if (!$url.EndsWith('@localhost:5432/automind')) { throw "Unexpected database target for $key" }
    [Environment]::SetEnvironmentVariable($key,$url.Replace('@localhost:5432/', '@127.0.0.1:35432/'), 'Process')
}
function Invoke-F15Compose {
    docker compose -p automind-f15 --env-file .env.example -f deploy/compose.dev.yml -f deploy/compose.f15.yml @args
    if ($LASTEXITCODE) { throw 'F15 compose failed' }
}
$py='backend/.venv/Scripts/python.exe'
$out='docs/pilot/artifacts/f15-opt2'
New-Item -ItemType Directory -Force -Path $out | Out-Null

