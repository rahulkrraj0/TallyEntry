# Integration guide: API + TallyEntry Bridge + bank statement engine + web

```
 Browser ──(cookies, HTTPS)──► TallyEntry API (FastAPI) ◄──(outbound WSS, device token)── TallyEntry Bridge ──(HTTP, localhost)──► Tally
   web app                      │  jobs, companies, ledgers,                               (Windows service)                        (mock in tests)
   features/bank-imports        │  bank imports, pairing                                   job state machine, idempotency,
                                │                                                          reconciliation, local allow-lists
                                └── tallyentry_bank_engine (optional, in-process thread): PDF/image → draft rows
```

Nothing connects *into* the customer's PC. The Bridge dials out and keeps one WebSocket open; the API pushes work down it.

## 1. What had to be built (the three pieces did not fit as delivered)

| Seam | Before | Now |
|---|---|---|
| Transport | API pushes commands over WS; Bridge only had a placeholder `ICloudTransport` | `WebSocketCloudTransport` (Bridge, `CloudTransport.cs`): pushed jobs are queued for the agent's existing poll loop, so the job state machine, idempotency and reconciliation are reused unchanged |
| Message format | API envelope was an "identity" guess | `ConnectorAdapter` (API, `websocket/dispatcher.py`) speaks the Bridge's real format (section 3). It is the only place that knows it |
| Pairing | Admin copied a device token | Bridge exchanges a one-time pairing code for its token (`POST /connectors/pair`). The old token is still returned for existing clients |
| Uncertain outcomes | API: "reconcile later" (not built); Bridge: reconciles and emits events nobody handled | API applies Bridge `job.event`s by job id, monotonically and idempotently (section 4) |
| Bank statements | Engine extracted rows and posted nothing; API had no import domain | `domains/bank_imports` + web screen: upload → review → validate → post vouchers through the Bridge (section 5) |
| Ledger CRUD | API offered edit/delete, but Bridge only created ledgers | Bridge now reads groups, names, parents and opening balances, and sends create/alter/delete master imports; Tally remains the authority on whether a group or deletion is valid |

Bug fixed on the way: the endpoint normalised every Bridge message and then `execute_connector_command` normalised the result **again**. Harmless with an identity adapter, fatal with a real one.

## 2. Connecting a Bridge (runbook)

1. Web app → **Tally connector → Register connector** (admin, verified email). Copy the **pairing code** (`ABCD-EFGH-JKLM`, valid 15 min, single use). To re-pair a reinstalled PC: `POST /connectors/{id}/pairing-code`.
2. On the Tally PC, in the Bridge's `appsettings.json`:
   ```json
   "TallyEntryBridge": {
     "CloudBaseUrl": "https://api.yourdomain.com",
     "PairingCode": "ABCD-EFGH-JKLM",
     "ApprovedEndpoints": [{ "Host": "127.0.0.1", "Port": 9000 }],
     "Companies": [{ "CompanyGuid": "<GUID>", "CompanyName": "Demo Co", "Host": "127.0.0.1", "Port": 9000 }]
   }
   ```
   `CloudBaseUrl` must be `https` (plain `http` only for localhost). The Bridge stores its token encrypted (DPAPI on Windows) and then ignores `PairingCode`.
3. Start the service. The connector shows **online** in the web app.
4. **Companies → Discover from Tally.** With `AutoDiscoverCompanies` enabled (the default), discovery checks every endpoint explicitly listed in `ApprovedEndpoints` and returns companies currently open on those Tally instances. It does not scan the network or guess ports. Add one `{ "Host": "...", "Port": 9000 }` entry for each Tally instance you want to connect; optional `Product` is only a fallback hint. The Bridge heartbeat reports companies loaded across those approved endpoints.

During pairing and every authenticated Bridge registration, the Bridge sends one-way network-adapter fingerprints for trial eligibility. This also lets already-paired installations register after upgrading the Bridge, without pairing again. The API stores keyed hashes, never returns these identifiers to the web app, and starts the five-day trial only if the device has not already started one for another organization. Deploy the updated API and Bridge together; existing deployments must also apply the trial-device migration. This is an abuse deterrent, not strong hardware attestation; adapter changes or spoofing can bypass it.

   Example for two Tally instances:
   ```json
   "ApprovedEndpoints": [
     { "Host": "127.0.0.1", "Port": 9000, "Product": "TallyPrime 6.0" },
     { "Host": "192.168.1.25", "Port": 9000, "Product": "TallyPrime 6.0" }
   ],
   "AutoDiscoverCompanies": true,
   "Companies": []
   ```
   Use the actual host and port configured for each Tally instance; the Bridge PC must be able to reach them, and each host/port must be locally approved. To find GUIDs from the current heartbeat, read `device_info.active_companies` on `GET /connectors`.

Pairing replaces the device token: the previous token stops working and a live socket under it is closed. Rate limits: 10 attempts / 5 min per IP, 60 / min overall.

## 3. Wire format (JSON text frames, snake_case)

API → Bridge
```jsonc
{"type":"job","correlation_id":"…","job":{
   "id":"<SyncJob uuid>","idempotency_key":"<same uuid>","operation":"create_ledger|update_ledger|delete_ledger|create_voucher|cancel_voucher",
   "company_guid":"…","company_name":"…",
   "ledger":{"name":"…","parent":"…"},
   "voucher":{"voucher_type":"Payment","date":"2026-04-01","reference":"TE1A2B3C4D-00001","narration":"…","auto_number":true,
              "lines":[{"ledger":"Office Rent","amount":"200.00","is_debit":true},{"ledger":"HDFC Bank","amount":"200.00","is_debit":false}]}}}
{"type":"query","correlation_id":"…","query":"companies"|"ledgers"|"ledger","company_guid":"…","name":"…"}
```
Bridge → API
```jsonc
{"type":"register","agent_version":"…","device_name":"…"}
{"type":"heartbeat", …HeartbeatPayload…}
{"type":"job.event","event":"job.accepted|job.completed|job.failed|job.uncertain","job_id":"…","correlation_id":"…|absent","status":"…","error_code":"…","error_message":"…","voucher_id":"…","reconciled":true}
{"type":"query.result","correlation_id":"…","query":"ledgers","ok":true,"ledgers":[{"name":"…","parent":"…"}]}   // or ok:false + error_code/error_message
```
Amounts are decimal **strings**. The Bridge parses every cloud message field by field: unknown operations, bad dates, empty or >200-line vouchers, non-decimal amounts are rejected without executing anything. A host/port in a message is never read (endpoints come only from local config).

A ledger is identified by its **name** (the Bridge has no ledger ids), so `GET /ledgers/{name}`; names containing `/` cannot be addressed.

## 4. Job lifecycle and "did it post?"

`QUEUED → SENT → (ACCEPTED) → SUCCEEDED | FAILED | UNCERTAIN`

* The job row is committed as `SENT` **before** the command leaves, and its id is the Bridge's idempotency key. Delivering the same job twice can never post twice.
* **No reply / disconnect / Bridge says uncertain → `UNCERTAIN`, never `FAILED`.** The Bridge never resends to Tally; it looks the voucher up by its reference and reports the *proven* outcome later as a `job.event`. The API applies it: `SUCCEEDED` (found), `FAILED` (proven absent), or stays `UNCERTAIN` with the reason (`manualreview`).
* Transitions are single conditional `UPDATE`s. `SUCCEEDED`/`FAILED` are final: duplicate, late or contradictory events are ignored. An event for a job that belongs to a different connector is ignored.
* API restart: `QUEUED` → `FAILED` (never sent); `SENT`/`ACCEPTED` → `UNCERTAIN`.
* Proven end to end by `tests/test_e2e_real_bridge.py::test_lost_reply_after_tally_applied_is_posted_exactly_once` (Tally applies the voucher, the connection drops before the reply → exactly one voucher, job `SUCCEEDED`, `reconciled: true`).

## 5. Bank statement import

`POST /companies/{id}/bank-imports` (multipart) → poll → review → `POST …/post`.

* The engine's output is a **draft**. Every row needs an explicit **Approve**, a counter-ledger, and the import needs a bank ledger.
* Checks before anything is sent (all returned together as `problems` with HTTP 422): row validity (date, one-sided amount, ledger ≠ bank ledger); **balance chain** (opening + credits − debits must reproduce the statement's running balance on every row; override with `acknowledge_balance_issues`); every ledger must exist in Tally (read live; Tally's own spelling is used). Transactions already posted from an **overlapping statement** are automatically marked skipped; the remaining eligible rows are still queued. Identical rows *within* one statement are not confused thanks to an occurrence counter.
* Debit (money out) → **Payment**: Dr counter-ledger, Cr bank. Credit → **Receipt**: Dr bank, Cr counter-ledger. Reference `TE<import>-<row>` is unique per row and is what the Bridge reconciles on.
* Vouchers go **one at a time in statement order**. If one ends `UNCERTAIN` the batch **halts**; the unsent rest become `FAILED` ("nothing was sent") and can be posted again once the uncertain one is settled. An `UNCERTAIN` row is never re-sent.
* Editing a row withdraws its approval. Posted/in-flight rows are frozen; an import with posted vouchers cannot be deleted (audit trail).
* The uploaded file is deleted as soon as extraction ends; the PDF password is memory-only and never stored or logged; error messages never contain statement text. Other organizations get `404`.
* Engine is optional (`requirements-engine.txt`); without it the endpoints return 503.

## 6. Tests

```bash
# API (SQLite by default). Needs: pip install -r requirements.txt
pytest
TALLYENTRY_TEST_DATABASE_URL=postgresql+asyncpg://user:pw@localhost/db pytest        # same suite on PostgreSQL

# end to end with the REAL Bridge against a mock Tally (needs .NET 8)
cd <bridge repo> && dotnet build tools/TallyEntry.Bridge.E2EHost
TALLYENTRY_BRIDGE_DIR=<bridge repo> pytest tests/test_e2e_real_bridge.py

# Bridge smoke tests (107 checks)         dotnet run --project tests/TallyEntry.Bridge.SmokeTests
# Web                                      npm run typecheck && npm run lint && npm test
```
Last results: API 78 passed on SQLite and on PostgreSQL 16 (including 6 end-to-end tests); Bridge 107/107; web typecheck + lint clean, 47/47 unit tests.

## 7. Upgrading an existing database

`create_all` creates the new `bank_imports` / `bank_import_transactions` tables but never alters existing ones. Add the new connector columns (or recreate the dev database):
```sql
ALTER TABLE connectors ADD COLUMN pairing_code_hash VARCHAR(64);
ALTER TABLE connectors ADD COLUMN pairing_expires_at TIMESTAMPTZ;
ALTER TABLE connectors ADD COLUMN paired_at TIMESTAMPTZ;
ALTER TABLE connectors ADD COLUMN device_id VARCHAR(64);
CREATE INDEX ix_connectors_pairing_code_hash ON connectors (pairing_code_hash);
```
When `TALLYENTRY_AUTO_CREATE_TABLES` is disabled, also apply `services/api/migrations/20261130_trial_devices.sql`. Set a stable `TRIAL_DEVICE_HASH_SECRET` in `.env` to keep device matching consistent across deployments. (There are no Alembic migrations in the project yet.)

## 8. Not supported, and known gaps (read before going live)

* Ledger create, read, update and delete are supported. Group selection is fetched from the open Tally company; Tally may reject deleting a ledger that is in use. Uncertain writes are reconciled from Tally before retrying. Narration on ledgers is not supported.
* **Bank engine accuracy is unproven on real statements.** It was exercised here with stubs and a non-statement PDF. The balance-chain check is the safety net, but run real statements from each bank you support before relying on it. Extraction runs in a thread inside the API process; OCR is heavy, so move it to a separate worker before real load.
* **An `UNCERTAIN` job the Bridge never received** (e.g. its local store was wiped, or it crashed before persisting the job) stays `UNCERTAIN`: nothing will ever report on it. Redelivery with the same idempotency key is the right fix but is only safe while the Bridge's store is intact, so it is deliberately not automatic. There is no manual "resolve" screen yet.
* API still runs **one process** (in-memory connection registry); the pairing and login rate limiters are per process.
* Query results are capped at about 1 MB (a company with tens of thousands of ledgers gets `RESULT_TOO_LARGE`; paging is not implemented).
* **Not verified here:** the Windows service project (`TallyEntry.Bridge.Service`) was edited but could not be compiled offline (its `Microsoft.Extensions.Hosting.WindowsServices` package is unavailable); Core, Host and the E2E host, which use the same registration code, are built and tested. DPAPI protection on real Windows (pre-existing gap). The web **production build** could not run offline (Google Fonts fetch); typecheck, lint and unit tests pass.
