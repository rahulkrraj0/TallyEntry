param(
  [Parameter(Mandatory = $true)]
  [string]$BackupPath,
  [string]$DatabaseName = ("tallyentry_restore_{0:yyyyMMdd_HHmmss}" -f (Get-Date))
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Push-Location $root
$containerPath = "/tmp/tallyentry-restore-$([guid]::NewGuid().ToString('N')).dump"

try {
  if ($env:OS -ne "Windows_NT") {
    throw "Run this restore script on Windows as a server administrator."
  }
  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
  $principal = [Security.Principal.WindowsPrincipal]::new($identity)
  if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Database restore is restricted to Windows server administrators. Reopen PowerShell with Run as administrator."
  }

  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker is required. Install Docker Desktop and start the Compose database service."
  }
  if (-not [System.IO.Path]::IsPathRooted($BackupPath)) {
    $BackupPath = Join-Path $root $BackupPath
  }
  $BackupPath = (Resolve-Path -LiteralPath $BackupPath).Path
  if (-not [System.IO.File]::Exists($BackupPath)) {
    throw "Backup file not found: $BackupPath"
  }
  if ($DatabaseName -notmatch '^[a-zA-Z][a-zA-Z0-9_]{0,62}$') {
    throw "DatabaseName must start with a letter and contain only letters, numbers, and underscores (maximum 63 characters)."
  }

  $ready = & docker compose exec -T db pg_isready -U tallyentry -d postgres 2>&1
  if ($LASTEXITCODE -ne 0) {
    throw "The Compose database is not ready. Start it with 'docker compose up -d db'. $ready"
  }
  $databaseUser = (& docker compose exec -T db printenv POSTGRES_USER).Trim()
  if ($LASTEXITCODE -ne 0 -or -not $databaseUser) {
    throw "Could not read the configured database user from the Compose db container."
  }

  & docker compose cp $BackupPath "db:$containerPath"
  if ($LASTEXITCODE -ne 0) {
    throw "Could not copy the backup into the database container."
  }

  $archiveEntries = & docker compose exec -T db pg_restore --list $containerPath
  if ($LASTEXITCODE -ne 0) {
    throw "The file is not a readable PostgreSQL custom-format backup."
  }
  if ($archiveEntries -match '\bTABLE\s+DATA\s+\S+\s+documents\b') {
    throw "Refusing to restore: this archive contains document records. Use a backup created by scripts/database/backup.ps1."
  }

  $existsOutput = & docker compose exec -T db psql -U $databaseUser -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$DatabaseName'"
  if ($LASTEXITCODE -ne 0) {
    throw "Could not check whether the target database already exists."
  }
  $exists = ($existsOutput | Out-String).Trim()
  if ($exists -eq "1") {
    throw "Refusing to overwrite existing database '$DatabaseName'. Choose a new database name."
  }

  & docker compose exec -T db psql -U $databaseUser -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE `"$DatabaseName`";"
  if ($LASTEXITCODE -ne 0) {
    throw "Could not create the new restore database '$DatabaseName'."
  }

  & docker compose exec -T db pg_restore -U $databaseUser --dbname=$DatabaseName --no-owner --no-acl --exit-on-error $containerPath
  if ($LASTEXITCODE -ne 0) {
    throw "Restore failed. The partially restored database '$DatabaseName' was left in place for inspection; the active database was not changed."
  }

  Write-Host "Restore completed in new database: $DatabaseName"
  Write-Host "No document records or uploaded document files were restored."
  Write-Host "The active database is unchanged. To switch the Compose app, set POSTGRES_DB=$DatabaseName in the root .env, then run 'docker compose up -d api web'."
}
finally {
  try {
    if (Get-Command docker -ErrorAction SilentlyContinue) {
      & docker compose exec -T db rm -f -- $containerPath 2>$null | Out-Null
      if ($LASTEXITCODE -ne 0) {
        Write-Warning "Could not remove the temporary restore file from the database container."
      }
    }
  }
  finally {
    Pop-Location
  }
}
