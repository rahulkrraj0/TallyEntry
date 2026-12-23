# TallyEntry setup guide

Two projects: `services/api` (FastAPI backend) and `apps/web` (Next.js frontend). Start the backend first.

## Host with Docker Compose

Needs Docker Desktop (Windows/macOS) or Docker Engine with the Compose plugin.

From the project root, copy `docker.env.example` to `.env`, replace the PostgreSQL password and JWT secret with strong random values, then start the services:

```powershell
Copy-Item docker.env.example .env
docker compose up --build -d
docker compose ps
```

Open http://localhost:3000 to use the app. The API is at http://localhost:8000 (health check: `/health`, docs: `/docs`). To inspect service logs or stop the stack:

```powershell
docker compose logs -f
docker compose down
```

The database and uploaded documents are stored in named Docker volumes and survive container restarts. `docker compose down -v` also deletes those volumes and their data; do not use it unless you intend to erase them.

The web container runs the Next.js standalone production server. The Compose file is a convenient single-machine deployment, not a complete internet-facing production setup. It enables the API's automatic table creation because the project does not yet have a complete migration workflow. Before exposing it publicly, put the web and API behind HTTPS, configure the public URLs, CORS, SMTP, and a shared cookie domain as described below, and arrange database backups. `NEXT_PUBLIC_API_URL` is baked into the web image at build time, so rebuild after changing it. Keep the API at one worker.

The web/API containers do not run the Tally Bridge. Install the Bridge on the Windows PC next to Tally. If that is the same PC as Docker, set its `CloudBaseUrl` to `http://localhost:8000`; if the Bridge is on another PC, use an HTTPS API URL reachable from that PC. The Bridge connects outbound to the API.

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
5. New signups must enter a mobile number and can enter an optional referral code. Open **Billing & Subscription** to view plan status, make a ₹1,100 UPI payment to `rahulkrraj0@axl`, submit the UTR/reference for manual verification, and view referral code and rewards. File uploads require an active, unexpired plan.

**Real manual billing and platform administration**
- The subscription QR prefills ₹1,100 to **rahulkrraj0@axl**. Owners submit the UPI UTR/reference after payment; administrators verify it manually before activation.
- Owners can save a payout UPI ID and contact number. The platform admin dashboard shows every referral user’s available ₹ balance, contact number and UPI ID.
- Configure `TALLYENTRY_PLATFORM_ADMIN_EMAILS` in the API environment as a JSON list of individual administrator emails, for example `["admin@example.com"]`. An administrator must sign up with that email, verify it, and sign in again before opening **Platform administration**. Two-step verification is optional.
- Admins can search users/organizations, enable or disable user accounts, grant 28 days, review any existing payment records, and track ₹100 referral rewards for approved renewals.
- Platform administration displays one organization tree with its users, and paginates the newest audit entries first at 25 per page. Deleting a non-owner account disables sign-in while retaining accounting and audit records; transfer organization ownership before deleting an owner.
- Users can edit their own name and mobile number under **Settings > My profile**.
- Existing organizations are marked `legacy` when first viewed and are not interrupted by the demo rollout. New organizations start pending until an administrator activates them.
- File uploads require an active, unexpired subscription, including for existing legacy organizations. Browsing and downloading existing files remain available.
- For a database that does not use development `AUTO_CREATE_TABLES`, apply `services/api/migrations/20261128_billing_referrals.sql`, `services/api/migrations/004_user_soft_delete.sql`, and `services/api/migrations/20261201_six_character_referral_codes.sql` before deploying this version. The referral-code migration replaces existing codes with unique six-character alphanumeric codes; existing referral relationships remain intact.

Checks: `pytest` in `services/api`; `npm run typecheck && npm run lint && npm test` in `apps/web`.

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

The browser sends API requests to the web app's same-origin `/api/v1` path. Next.js proxies those requests to `API_PROXY_TARGET` (or, for older configurations, `NEXT_PUBLIC_API_URL`). This keeps HttpOnly auth cookies on the web site's domain, even if the API uses a different hostname.

Backend: `TALLYENTRY_COOKIE_DOMAIN=.yourdomain.com` and `TALLYENTRY_COOKIE_SECURE=true`.
Frontend proxy target: `API_PROXY_TARGET=https://api.yourdomain.com` (or use the Compose default `http://api:8000` when both services share a Docker network).

The API response is returned through the web host, so the browser accepts its session cookie for the web domain. Keep the cookie HttpOnly, Secure, and SameSite=Lax; do not set the cookie domain to a different registrable domain.

### TallyEntry deployment domains

For `tallyentry.com`, `api.tallyentry.com`, and an externally managed database at
`db.tallyentry.com`, configure the root Docker Compose `.env` values as follows:

```env
API_PROXY_TARGET=https://api.tallyentry.com
NEXT_PUBLIC_SITE_URL=https://tallyentry.com
FRONTEND_URL=https://tallyentry.com
CORS_ORIGINS=["https://tallyentry.com"]
COOKIE_DOMAIN=.tallyentry.com
COOKIE_SECURE=true
```

Route `tallyentry.com` to the web service on port 3000 and `api.tallyentry.com` to the API
service on port 8000. The browser calls the API through the web service's same-origin proxy.
The Compose stack uses its internal `db:5432` database by default; `db.tallyentry.com` is only
needed if you deliberately configure an external PostgreSQL service. Do not point the API at
that hostname unless it is configured for PostgreSQL connections with the required credentials,
port, and TLS settings. The published Compose port 5433 is host-only and is not an HTTPS endpoint.

The Tally Connector page's **Download Bridge** button serves
`/bridge/TallyEntryBridge-Setup-1.0.17.exe`. Publish the built installer at
`apps/web/public/bridge/TallyEntryBridge-Setup-1.0.17.exe` before deploying, so the
button downloads the latest installer.

### Invoice OCR

The Invoice Scanner imports PDFs with embedded text directly through the text-PDF parser. PDFs with image-only pages and
invoice images are read automatically with PDF.js/Tesseract.js in the browser, then saved with the private document before
the invoice preview appears. The first OCR use downloads its scripts and English language data from their CDNs. Parsed voucher
dates, numbers, party details, ledger lines, and inventory fields can be edited directly in the final preview; edits are
revalidated and checked against Tally before posting. Review voucher values and totals against the original before posting.

### Custom import formats

On the Bank statements and invoice/Excel import screens, choose **Create custom format** to upload
a sample CSV, XLSX, or text-based PDF and link its columns or visible text labels to TallyEntry
fields. The sample is inspected in memory and is not retained. Saved mappings are private to the
selected company. Choose a matching saved format when importing later files with the same layout.

PDF templates match literal labels followed by values (for example, `Invoice No: INV-104`); PDF
table templates map the detected table headers. For a scanned PDF, automatic OCR runs before the
preview is created. Custom invoice PDF templates currently map one debit and one credit
ledger line. All mapped imports remain drafts, must pass the existing balance and voucher checks,
and still require review before posting to Tally.

Each custom format is counted once per source import after at least one voucher is confirmed
successful in Tally. After its 11th successful import, the format appears in the platform-admin
review queue at `GET /api/v1/admin/import-templates/reviews`. Verified platform administrators
can record an approval or rejection with `PATCH /api/v1/admin/import-templates/reviews/{template_id}`;
this flags the format for review but does not automatically change supported import behavior.
