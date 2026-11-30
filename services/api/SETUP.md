# TallyEntry setup guide

Two projects: `services/api` (FastAPI backend) and `apps/web` (Next.js frontend). Start the backend first.

## 1. Run it locally (about 10 minutes)

Needs: Python 3.12+, Node 20+, PostgreSQL 14+ (or Docker).

**Database**
```bash
cd services/api
docker compose -f docker-compose.dev.yml up -d      # or point TALLYENTRY_DATABASE_URL at your own Postgres
```

**Backend**
Windows (PowerShell), from the project root:
```powershell
Set-Location services/api
python -m venv .venv
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Linux/macOS, from the project root:
```bash
cd services/api
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```
Tables are created on startup because `TALLYENTRY_AUTO_CREATE_TABLES=true`. Check http://localhost:8000/health and http://localhost:8000/docs.

**Frontend**
In a second terminal, from the project root:
```powershell
Set-Location apps/web
Copy-Item .env.example .env.local
npm install
npm run dev
```

Linux/macOS:
```bash
cd apps/web
cp .env.example .env.local
npm install
npm run dev
```
Open http://localhost:3000.

**First use**
1. Open http://localhost:3000/register and create your account and organization.
2. Email is not configured in development, so the verification link is printed in the backend terminal
   (look for `SMTP not configured; ... link for you@example.com: http://localhost:3000/verify-email?token=...`). Open it.
3. Go to **Tally connector** > **Register connector**, copy the device token (shown once) into the connector on the Tally PC.
4. Go to **Companies** > **Discover from Tally**, choose a company, then open **Ledgers**.

Checks: `pytest` in `services/api`; `npm run typecheck && npm run lint && npm test` in `apps/web`.

## PostgreSQL backup and restore (without documents)

For the complete step-by-step guide, see [PostgreSQL Backup and Restore](../../DATABASE-BACKUP-RESTORE.md).

From the project root, with Docker Compose and the `db` service running:

```powershell
.\scripts\database\backup.ps1
.\scripts\database\restore.ps1 -BackupPath .\database-backups\tallyentry-YYYYMMDD-HHMMSS.dump
```

Verified platform administrators can create and restore archives from **Platform Administration**. The APIs independently enforce the platform-admin allowlist. The host-side scripts are an alternative for Windows server administrators and require PowerShell elevation. Backups are PostgreSQL custom-format archives saved under `database-backups/` (ignored by Git) when using scripts. The export excludes all rows from `public.documents` and does not copy the `tallyentry-documents` volume or any other files. It retains only the empty table schema so the restored app remains compatible. Document Center uploads and generated document exports are not included. Keep database backups private: they still contain the rest of the application data.

Restore creates a **new, separate database** and refuses archives containing rows from the `documents` table. It does not replace or modify the currently configured database. After a successful restore, set `POSTGRES_DB` in the root `.env` to the printed restored database name, then run `docker compose up -d api web` to point the app at that restored data. The old database remains available and unchanged, including its documents. To switch back, restore the previous `POSTGRES_DB` value and restart `api` and `web`.

The scripts use the PostgreSQL tools inside the Compose `db` container; no PostgreSQL client installation on Windows is needed. The API container also includes PostgreSQL 16 client tools for the admin endpoints. The API does not keep downloaded backup archives. Restore requires the API database role to have `CREATEDB` permission and always creates a separate database. Neither scripts nor admin endpoints print database passwords. The first database initialization still follows the existing Compose volume setup.

## 2. Email (SMTP)

Used for password reset, email verification and team invitations. Set in the backend `.env`:

| Variable | Example |
|---|---|
| `TALLYENTRY_SMTP_HOST` | `smtp.sendgrid.net`, `smtp.gmail.com`, `email-smtp.ap-south-1.amazonaws.com` |
| `TALLYENTRY_SMTP_PORT` | `587` (with `TALLYENTRY_SMTP_STARTTLS=true`) |
| `TALLYENTRY_SMTP_USER` / `TALLYENTRY_SMTP_PASSWORD` | credentials from your provider (an app password for Gmail) |
| `TALLYENTRY_SMTP_FROM` | `TallyEntry <no-reply@yourdomain.com>` (use an address on a domain you verified with the provider) |
| `TALLYENTRY_FRONTEND_URL` | `https://app.yourdomain.com` (links in emails point here) |

Restart the backend. Failed sends are logged and never shown to users. Without `SMTP_HOST`, links only appear in the server log.

## 3. Production checklist

- `TALLYENTRY_JWT_SECRET`: 32+ random characters. The API refuses to start otherwise (unless `AUTO_CREATE_TABLES` is on).
- `TALLYENTRY_MFA_ENCRYPTION_KEY`: a Fernet key (command in `.env.example`). Back it up: losing it locks out users who enrolled 2FA.
- `TALLYENTRY_AUTO_CREATE_TABLES=false` and manage the schema with Alembic migrations (not set up yet).
- HTTPS everywhere, `TALLYENTRY_COOKIE_SECURE=true`.
- `TALLYENTRY_CORS_ORIGINS=["https://app.yourdomain.com"]`.
- Run the API with **one worker** until connector routing moves to Redis; rate limits are also per process.

## 4. Cookie domain (web app and API on different subdomains)

Example: web at `app.yourdomain.com`, API at `api.yourdomain.com`.

Backend: `TALLYENTRY_COOKIE_DOMAIN=.yourdomain.com` and `TALLYENTRY_COOKIE_SECURE=true`.
Frontend: `NEXT_PUBLIC_API_URL=https://api.yourdomain.com`.

Why: the web app's route protection checks that the session cookie exists. A cookie set by `api.yourdomain.com`
without a shared domain is invisible to `app.yourdomain.com`, so every page would redirect to sign-in.
The cookies are HttpOnly and SameSite=Lax; same-site subdomains are allowed, unrelated domains are not.
If web and API are on different registrable domains, put them behind one domain (for example proxy `/api` through the web host).
