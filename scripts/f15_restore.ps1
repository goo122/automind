# Run only in the isolated F15 stack. The source DB is never downgraded.
. "$PSScriptRoot/f15_env.ps1"
$container='automind-f15-postgres-1'
$db='f15_restore_'+[guid]::NewGuid().ToString('N')
$dump="/tmp/$db.dump"
function Invoke-F15Postgres {
    $result = docker exec $container @args
    if ($LASTEXITCODE) { throw 'PostgreSQL drill failed' }
    return $result
}
function Get-F15Inventory([string]$Database) {
    $sql=@'
SELECT version_num FROM alembic_version;
SELECT count(*),md5(string_agg(md5(row_to_json(t)::text),'' ORDER BY id))
  FROM public.analytics_vehicle_inventory t;
SELECT count(*),md5(string_agg(md5(row_to_json(t)::text),'' ORDER BY id))
  FROM public.analytics_auction_deals t;
SELECT count(*),md5(string_agg(md5(row_to_json(t)::text),'' ORDER BY id))
  FROM public.analytics_warranty_claims t;
SELECT count(*),md5(string_agg(id::text,'' ORDER BY id)) FROM public.document_chunks;
SELECT count(*) FROM public.business_reports;
SELECT count(*) FROM public.enterprise_events;
SELECT count(*) FROM public.crm_outbox;
'@
    Invoke-F15Postgres psql -U automind_migrator -d $Database -At -v ON_ERROR_STOP=1 -c $sql
}
$source=Get-F15Inventory automind
if ($source[0] -ne '0024_enterprise' -or $source.Count -ne 8) {throw 'Unexpected baseline'}
$timer=[Diagnostics.Stopwatch]::StartNew()
Invoke-F15Postgres pg_dump -U automind_migrator -Fc -f $dump automind
$backup=$timer.Elapsed.TotalSeconds
$timer.Restart()
Invoke-F15Postgres createdb -U automind_migrator $db
$original=$env:MIGRATOR_DATABASE_URL
try {
    Invoke-F15Postgres pg_restore -U automind_migrator --exit-on-error -d $db $dump
    $restored=Get-F15Inventory $db
    if (Compare-Object $source $restored -SyncWindow 0) {throw 'Restored data mismatch'}
    $restore=$timer.Elapsed.TotalSeconds
    $env:MIGRATOR_DATABASE_URL=$original.Replace(':35432/automind',":35432/$db")
    if (!$env:MIGRATOR_DATABASE_URL.EndsWith("/$db")) {throw 'Refusing non-drill target'}
    & $py -m alembic -c backend/alembic.ini downgrade 0023_p0_security
    if ($LASTEXITCODE) {throw 'Rollback failed'}
    $rollback=Invoke-F15Postgres psql -U automind_migrator -d $db -At -c 'SELECT version_num FROM alembic_version'
    if ($rollback -ne '0023_p0_security') {throw 'Rollback revision mismatch'}
    & $py -m alembic -c backend/alembic.ini upgrade head
    if ($LASTEXITCODE) {throw 'Re-upgrade failed'}
    $upgraded=Get-F15Inventory $db
    if (Compare-Object $source $upgraded -SyncWindow 0) {throw 'Post-upgrade mismatch'}
    [ordered]@{
        recorded_at=(Get-Date).ToUniversalTime().ToString('o')
        backup_seconds=[math]::Round($backup,2)
        restore_and_verify_seconds=[math]::Round($restore,2)
        restored=$restored
        rollback=$rollback
        reupgraded=$upgraded
        scope='Isolated PostgreSQL only. F14 event and outbox tables empty. No object storage or PITR.'
    } | ConvertTo-Json | Set-Content "$out/restore.json" -Encoding utf8
} finally {
    $env:MIGRATOR_DATABASE_URL=$original
    if ($db -match '^f15_restore_[0-9a-f]{32}$') {
        Invoke-F15Postgres dropdb -U automind_migrator $db
        Invoke-F15Postgres unlink $dump
    }
}

