param(
  [string]$BackupPath
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Push-Location $root
$containerPath = "/tmp/tallyentry-backup-$([guid]::NewGuid().ToString('N')).dump"

try {
  if ($env:OS -ne "Windows_NT") {
    throw "Run this backup script on Windows as a server administrator."
  }
  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
  $principal = [Security.Principal.WindowsPrincipal]::new($identity)
  if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Database backup is restricted to Windows server administrators. Reopen PowerShell with Run as administrator."
  }

  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker is required. Install Docker Desktop and start the Compose database service."
  }

  $ready = & docker compose exec -T db pg_isready -U tallyentry -d postgres 2>&1
  if ($LASTEXITCODE -ne 0) {
    throw "The Compose database is not ready. Start it with 'docker compose up -d db'. $ready"
  }

  $databaseName = (& docker compose exec -T db printenv POSTGRES_DB).Trim()
  if ($LASTEXITCODE -ne 0 -or -not $databaseName) {
    throw "Could not read the configured database name from the Compose db container."
  }
  $databaseUser = (& docker compose exec -T db printenv POSTGRES_USER).Trim()
  if ($LASTEXITCODE -ne 0 -or -not $databaseUser) {
    throw "Could not read the configured database user from the Compose db container."
  }

  if (-not $BackupPath) {
    $BackupPath = Join-Path $root ("database-backups\TallyEntry-{0:yyyyMMdd-HHmmss}.dump" -f (Get-Date))
  } elseif (-not [System.IO.Path]::IsPathRooted($BackupPath)) {
    $BackupPath = Join-Path $root $BackupPath
  }
  $BackupPath = [System.IO.Path]::GetFullPath($BackupPath)
  $backupDirectory = Split-Path -Parent $BackupPath
  if (-not (Test-Path -LiteralPath $backupDirectory)) {
    New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null
  }
  if (Test-Path -LiteralPath $BackupPath) {
    throw "Refusing to overwrite an existing backup: $BackupPath"
  }

  & docker compose exec -T db pg_dump -U $databaseUser -d $databaseName --format=custom --no-owner --no-acl --exclude-table-data=public.documents --file=$containerPath
  if ($LASTEXITCODE -ne 0) {
    throw "pg_dump failed; no backup was created."
  }

  $archiveEntries = & docker compose exec -T db pg_restore --list $containerPath
  if ($LASTEXITCODE -ne 0) {
    throw "Could not verify the generated PostgreSQL backup."
  }
  if ($archiveEntries -match '\bTABLE\s+DATA\s+\S+\s+documents\b') {
    throw "Backup verification failed: the archive unexpectedly contains document records."
  }

  & docker compose cp "db:$containerPath" $BackupPath
  if ($LASTEXITCODE -ne 0) {
    throw "Could not copy the backup out of the database container."
  }

  Write-Host "Database backup created: $BackupPath"
  Write-Host "Excluded: document records and all document files (the document volume is not copied)."
  Write-Host "SHA-256: $((Get-FileHash -LiteralPath $BackupPath -Algorithm SHA256).Hash)"
}
finally {
  try {
    if (Get-Command docker -ErrorAction SilentlyContinue) {
      & docker compose exec -T db rm -f -- $containerPath 2>$null | Out-Null
      if ($LASTEXITCODE -ne 0) {
        Write-Warning "Could not remove the temporary backup file from the database container."
      }
    }
  }
  finally {
    Pop-Location
  }
}
