# TallyEntry API — Code Map

## Layout

```
services/api/
├── app/
│   ├── main.py                     App factory: CORS, /api/v1 router, /ws router, /health, dev table creation
│   │
│   ├── core/
│   │   ├── config.py               Settings (env prefix TALLYENTRY_): DB, JWT, CORS, WS limits, command timeout
│   │   ├── database.py             Async engine, SessionLocal, Base, get_session, create_all (dev only)
│   │   ├── security.py             Device-token generate/hash/compare; browser JWT -> CurrentUser
│   │   └── dependencies.py         get_current_user, require_admin, get_company_context (authorization gate)
│   │
│   ├── websocket/                  Everything about talking to the .NET connector
│   │   ├── protocol.py             Message type/action constants, Envelope model, job status literals
│   │   ├── manager.py              In-memory connector registry; send_command/resolve; ConnectorOffline, CommandUncertain
│   │   ├── dispatcher.py           ConnectorAdapter = THE Bridge wire format (to_connector/from_connector/validate), build_command, execute_connector_command
│   │   └── endpoint.py             /ws/connectors: auth, heartbeat timeout, size + rate limits, message routing
│   │
│   ├── domains/
│   │   ├── auth/                   models (User, Organization, OrganizationMember, PasswordResetToken) · passwords (scrypt) · totp · mfa_crypto · sessions (refresh rotation) · roles · schemas · service · router · email · ratelimit
│   │   ├── organizations/          router: members and invitations
│   │   ├── connectors/             models (Connector, pairing columns) · schemas · repository · service (verify token, create, pair) · router (+ /pair, /pairing-code)
│   │   ├── bank_imports/           models · schemas · engine (optional engine wrapper) · service (extract, review, validate, post) · router
│   │   ├── companies/              models (TallyCompany) · schemas · service (discover + upsert, list) · router
│   │   ├── masters/
│   │   │   ├── router.py           Aggregates master routers (ledgers only for now)
│   │   │   └── ledgers/            schemas · service (LedgerService) · router (CRUD)
│   │   └── jobs/                   models (SyncJob) · schemas · service (create/dispatch/run_command_job, apply_connector_event, recover_after_restart) · router
│   │
│   └── api/v1/router.py            Mounts connector, company, masters, job routers
│
├── tests/test_manager.py           Manager + envelope tests (pure asyncio, no FastAPI needed)
├── tests/test_security_features.py TOTP (RFC 6238 vectors), recovery codes, token separation, invite roles
├── tests/test_auth.py              Password hashing, validation, reset tokens, rate limiter
├── migrations/                     Empty; Alembic not set up yet
├── requirements.txt · Dockerfile · README.md · CODEMAP.md
```

## Request flows

**Connector connects**
`endpoint.connector_websocket` → `connectors.service.verify_connector_token` (hash lookup, revoked check) →
`manager.connect` → receive loop → `adapter.from_connector` → `Envelope` validation →
`process_connector_message` (register / heartbeat / accepted / completed / failed).

**Company discovery** — `POST /api/v1/connectors/{id}/companies/discover`
`companies.router` (org ownership check) → `companies.service.discover_companies` →
`execute_connector_command("company.discover")` → upsert `tally_companies` by `(organization_id, tally_guid)`.

**Ledger read** — `GET /api/v1/companies/{id}/ledgers[/{ledger_id}]`
`get_company_context` → `LedgerService` → `execute_connector_command` → payload returned as-is.

**Ledger create / update / delete**
`get_company_context` → `LedgerService._mutate` → `jobs.service.run_command_job`:
persist `QUEUED` → `SENT` → `execute_connector_command` → `SUCCEEDED | FAILED | UNCERTAIN`.
HTTP: 200 success, 422 failed, 202 uncertain.

## Invariants to keep

- `UNCERTAIN`, never `FAILED`, after a timeout/disconnect once a command may have been sent (`CommandUncertain`).
  `FAILED` only for a connector-reported failure or when nothing was sent (`ConnectorOffline`).
- The job row is committed before the command is sent.
- Responses resolve only on the connection that received the command (`manager.resolve` is per connector).
- Cross-organization access returns 404, not 403 (`get_company_context`, discovery, revoke).
- Every connector command carries `tally_company_guid` / `tally_company_name` so it cannot run on the wrong company.
- Amounts are `Decimal`, serialized with `model_dump(mode="json")` before going over the wire or into JSONB.

## Where to change things

| Change | Edit |
|---|---|
| Real .NET message names/shapes | `ConnectorAdapter` in `websocket/dispatcher.py` (only place) |
| New Tally master (group, stock item…) | New folder under `domains/masters/`, action constants in `protocol.py`, register in `masters/router.py` |
| Scale beyond one process | Replace internals of `websocket/manager.py`, keep `connect/disconnect/send_command/resolve` |
| Async mutations (202 + job id) | `jobs.service.run_command_job`: return after `SENT`, run the send in a worker/outbox |
| Session / cookie / password rules | `core/security.py`, `core/dependencies.py::get_current_user`, `domains/auth/` |
| WS limits, timeouts | `core/config.py` |
| New tables | Model in the owning domain, import it in `core/database.py::create_all`, add an Alembic migration |


## Read endpoints for every sidebar list (added)

All under `/api/v1/companies/{company_id}/...`. Reads use `get_company_context` (connector must be online); the Document Center uses
`get_company_access` (own database only) except where it reads/writes Tally.

| Domain folder | Endpoints | Notes |
|---|---|---|
| `domains/shared/` | (helpers) | `tally_values.py` parses Tally text (Dr = NEGATIVE); `group_tree.py` = group hierarchy / nature; `reads.py` = `fetch_masters`, `fetch_voucher_page`, `fetch_all_vouchers`, `connector_read`; `mutations.py` = job result mapping |
| `domains/masters/catalog/` | `groups`, `stock-groups`, `stock-items`, `units`, `godowns`, `cost-centres`, `cost-categories`, `voucher-types` (list + `GET /{name}`) | READ ONLY. No create/update/delete for these masters yet (needs new Bridge job operations). Ledgers keep their own CRUD domain |
| `domains/vouchers/` | `vouchers`, `vouchers/{guid}`, `sales`, `purchases`, `payments`, `receipts`, `contras`, `journals`, `credit-notes`, `debit-notes` (GET list; POST create), `vouchers/{guid}/cancel` | Typed lists include custom voucher types derived from the base type. Create = accounting (ledger) lines only |
| `domains/inventory/` | `inventory/stock-summary`, `valuation`, `stock-movements`, `godowns` | Positions are Tally's own closing figures; movements are flattened voucher stock lines |
| `domains/reports/` | `reports/daybook`, `ledger`, `trial-balance`, `profit-loss`, `balance-sheet`, `cash-book`, `bank-book`, `receivables`, `payables`, `sales-register`, `purchase-register`, `stock` | Computed here from ledger balances + group tree + vouchers; each statement carries a reconciliation flag |
| `domains/documents/` | `documents` (upload/list/get/download/delete), `documents/{id}/import/preview` + `/import/post` (Tally XML, .xlsx, .csv), `exports` (CSV of 11 reports + history) | Files kept on disk (`documents_dir`), table `documents` (created by `create_all`; no Alembic revisions exist in this repo yet) |

Wire: new Bridge queries `masters` and `vouchers` (see `ConnectorAdapter`), new actions `master.list` / `voucher.list` in `protocol.py`.
Bridge: `MasterKinds`, `VoucherDetail`, `BridgeQueries.ListMastersAsync / ListVouchersAsync`, `TallyXmlBuilder.Masters / VoucherDetails`. Ledger statements set `ledger_statement` so Tally exports only ledger-entry fields, not stock or bill-allocation details. Ledger reports default to the last seven days, return the ten latest transactions, and reject wider ranges before contacting Tally. Voucher reads are still exported as a full Tally collection before Bridge-side paging.
Tests: `tests/data_bridge.py` is a fake Bridge that answers reads from seeded data; `tests/test_reads_*.py`, `tests/test_documents.py`;
real-Bridge coverage is in `tests/test_e2e_real_bridge.py`. `bridge/tools/verify-real-tally/` checks the requests against a REAL Tally.
