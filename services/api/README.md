# TallyEntry API (FastAPI backend)

Backend that sits between the browser and the existing TallyEntry Tally connector (C#/.NET).
The connector is not modified; `app/websocket/dispatcher.py::ConnectorAdapter` is the single
place that translates between this backend's message contract and the connector's real format.

## Run

```bash
pip install -r requirements.txt
export TALLYENTRY_DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/tallyentry
export TALLYENTRY_JWT_SECRET=<secret shared with your login service>
export TALLYENTRY_FRONTEND_URL=http://localhost:3000
export TALLYENTRY_COOKIE_SECURE=false      # only if you serve over plain http (not localhost)
# Email for password reset (if unset, the reset link is printed in the server log: development only)
# TALLYENTRY_SMTP_HOST=... TALLYENTRY_SMTP_PORT=587 TALLYENTRY_SMTP_USER=... TALLYENTRY_SMTP_PASSWORD=...
export TALLYENTRY_AUTO_CREATE_TABLES=true   # dev only; use Alembic otherwise
uvicorn app.main:app --reload
pytest
```

## What is here

- `ws/connectors` WebSocket: bearer device token (SHA-256 hashed in DB), revocation check on
  connect, heartbeat timeout, max message size, per-second rate limit, schema validation, JSON logs.
- Connection manager: correlation-id matching. Timeout or disconnect after sending -> `CommandUncertain`
  -> job status `UNCERTAIN` (never `FAILED`). Offline connector -> nothing sent -> `FAILED`.
- Jobs: every ledger mutation is persisted (`QUEUED` -> `SENT` -> `SUCCEEDED|FAILED|UNCERTAIN`)
  before the command is sent.
- REST: connectors (list/create/revoke), companies (list, discover), ledgers (list/get/create/patch/delete), jobs.
- Authorization: `get_company_context` checks organization ownership (404 on mismatch), connector
  assignment/revocation, and online state. Browser auth expects a JWT with `sub`, `org`, optional `role`
  (Bearer header or `tallyentry_token` cookie).

## Auth
See `SETUP.md` for configuration. Also: rotating refresh tokens (15 min access JWT), TOTP two-factor with recovery codes (secrets Fernet-encrypted), email verification, organization members and invitations.

`/api/v1/auth/*`: register, login, logout, me, switch-organization, forgot-password, reset-password.
scrypt password hashes, HttpOnly session cookie, per-request DB re-validation of user and membership,
uniform login errors, rate limiting (in memory, per process), reset tokens stored hashed and single use.
The API refuses to start with the default JWT secret unless `AUTO_CREATE_TABLES` (dev) is on.
If the web app and API are on different subdomains set `TALLYENTRY_COOKIE_DOMAIN=.yourdomain.com`.

## Manual subscriptions and referrals

Organizations have a 28-day manual subscription at ₹1,100. The Subscription page provides a UPI QR for `rahulkrraj0@axl`; admins manually verify submitted UTR/references before activating a plan. File uploads require an active, unexpired plan, including for legacy organizations; browsing and downloading existing files remain available. Signup requires a mobile number and accepts an optional six-character alphanumeric referral code; referral payout UPI ID/contact number are maintained on the billing page. Referral codes are shown prominently on the Billing page. ₹100 is accrued for each approved renewal after the referred organization’s first activation. The admin overview groups each organization with its members, and the audit log is paginated newest-first at 25 records per page. Admin account removal is a soft delete that disables sign-in while preserving business records, and cannot delete an organization owner without an ownership transfer. Admin actions use individual accounts configured in `TALLYENTRY_PLATFORM_ADMIN_EMAILS`; listed accounts must verify email. MFA is optional. Apply `migrations/20261128_billing_referrals.sql`, `migrations/004_user_soft_delete.sql`, and `migrations/20261201_six_character_referral_codes.sql` when deploying with `TALLYENTRY_AUTO_CREATE_TABLES=false`.

## Bridge, pairing and bank statements

The API now talks to the TallyEntry Bridge (outbound WebSocket, real wire format), supports one-time pairing codes,
resolves `UNCERTAIN` jobs from the Bridge's reconciliation events, and imports bank statements into Tally vouchers.
**Read [INTEGRATION.md](INTEGRATION.md)** for the protocol, runbook, safety rules and the list of things that are not supported.

## Known gaps (not done yet)

1. **Connector message format**: adapter is identity-mapped until the real C# WebSocket messages are known.
2. **Single process only**: the connection registry is in memory. Run one worker until commands are routed through Redis.
3. **Mutations wait in-request** (up to `write_command_timeout_seconds`; reads use `command_timeout_seconds`). The production shape is 202 + job id with a worker/outbox.
4. No Alembic migrations, `sync_attempts`, `connector_events`, `audit_logs`, `master_cache`, `entity_mappings`,
   or reconciliation of `UNCERTAIN` jobs after reconnect.
5. Late responses for timed-out commands are logged and ignored; reconciliation should read Tally state instead.
