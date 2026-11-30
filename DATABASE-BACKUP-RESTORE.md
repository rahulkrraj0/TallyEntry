# PostgreSQL Backup and Restore

This guide covers exporting and restoring the TallyEntry PostgreSQL database using the Docker Compose setup.

## Manage backups in Platform Administration

Sign in with a verified platform administrator account and open **Platform Administration**. The **Database backup and restore** card lets you:

- Create and download a backup archive. The API streams the backup to the browser and does not keep a persistent archive on the server.
- Upload a TallyEntry backup archive and restore it into a new, separately named database.

Both operations are authorized on the API using the platform-admin allowlist; hiding the card in the web app is not the security boundary. The restore archive limit is 512 MB. The database role configured for the API must have permission to create databases (`CREATEDB`) for restore.

After restore, the page displays the new database name. The active database is not switched automatically. To use the restored data, an operator must set `POSTGRES_DB` in the server's root `.env` to that name and restart the API and web services. This keeps the current database available for rollback.

## What is included

- Database tables and data, but no rows from `public.documents`. The empty table schema is retained so the restored app continues to work.
- The PostgreSQL custom-format archive is saved under `database-backups/`, which is ignored by Git.
- Uploaded files and generated exports are not included. They are stored separately in the `tallyentry-documents` Docker volume, which these scripts never copy.

Backups still contain other application data. Store them securely and share them only with trusted administrators.

## PowerShell maintenance scripts

The host-side scripts are an alternative for administrators using Docker Compose on Windows. Open PowerShell with **Run as administrator**; both scripts enforce elevation. Start Docker Desktop and the Compose database, then run these from the TallyEntry project root.

Start the database if needed:

```powershell
docker compose up -d db
```

### Create a backup (export)

Run:

```powershell
.\scripts\database\backup.ps1
```

The script creates a timestamped `.dump` archive in `database-backups\`. To choose a path:

```powershell
.\scripts\database\backup.ps1 -BackupPath .\database-backups\my-backup.dump
```

It refuses to overwrite an existing file. On success, it prints the backup path and SHA-256 checksum.

### Restore a backup (import)

Restore into a **new database**; the script will not overwrite an existing database or change the currently active one:

```powershell
.\scripts\database\restore.ps1 -BackupPath .\database-backups\my-backup.dump
```

To select the name of the new database:

```powershell
.\scripts\database\restore.ps1 `
  -BackupPath .\database-backups\my-backup.dump `
  -DatabaseName tallyentry_restore_20261130
```

The script rejects archives that contain rows from the `documents` table. An empty table schema may be present so the restored application remains compatible. If restoration fails after the new database has been created, that partial database is left in place for an administrator to inspect; the active database remains unchanged.

### Switch the app to restored data

After a successful restore, set `POSTGRES_DB` in the project-root `.env` to the printed database name. For example:

```dotenv
POSTGRES_DB=tallyentry_restore_20261130
```

Then recreate the API and web containers so the API reconnects to that database:

```powershell
docker compose up -d api web
```

The previous database is left unchanged. To switch back, restore the previous `POSTGRES_DB` value in `.env` and run the same Compose command again.

> **Important:** Restored data has no Document Center file records or files. Switching the database does not move, delete, or restore files from the separate document volume.

## Script locations

- Export: `scripts\database\backup.ps1`
- Import: `scripts\database\restore.ps1`
- Database service configuration: `docker-compose.yml`
