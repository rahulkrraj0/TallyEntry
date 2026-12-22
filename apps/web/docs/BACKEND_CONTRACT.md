# TallyEntry Backend Contract (as inspected)

Source of truth: `services/api` (FastAPI). Base path `/api/v1`. This file lists only what the
backend actually exposes today. Everything else is in **Missing contracts** and is shown in the UI
as unavailable, never faked.

## Authentication

- The API reads a JWT from the HttpOnly cookie `tallyentry_token` (or `Authorization: Bearer`).
- Claims: `sub` (user id), `org` (organization id), `role`, `iat`, `exp` (15 min). A rotating refresh token lives in the HttpOnly cookie `tallyentry_refresh` (path `/api/v1/auth`, 30 days); the client calls `POST /auth/refresh` on a 401 and replays the request once.
- On every request the API re-reads the user, `is_active`, membership in `org` and the role from the database,
  and rejects tokens issued before the user's last password reset.
- The browser frontend uses the cookie (`credentials: "include"`), so no token is ever held in JS or
  `localStorage`. The cookie must be set `HttpOnly; Secure; SameSite` by whatever issues it.
- 401 = missing/invalid/expired token. 403 = admin role required.

### Auth endpoints (`/api/v1/auth`)

| Method | Path | Notes |
|---|---|---|
| POST | `/auth/register` | `{full_name, organization_name, email, password}` -> 201 session, sets cookie. 409 email exists. Creates the user as `owner` of a new organization. |
| POST | `/auth/login` | `{email, password, organization_id?}` -> session, sets cookie. 401 `Incorrect email or password` for every failure kind. |
| POST | `/auth/logout` | Clears the cookie. |
| GET | `/auth/me` | `{user, organization, organizations[]}`; 401 when not signed in. |
| POST | `/auth/switch-organization` | `{organization_id}` -> session scoped to that org (404 if not a member). |
| POST | `/auth/forgot-password` | `{email}` -> always 202 with the same message. Rate limited. |
| POST | `/auth/reset-password` | `{token, password}` -> 400 if invalid/expired/used. Signs out other sessions. |

| POST | `/auth/refresh` | Rotates the refresh cookie, sets new cookies. 401 invalid/expired/reused, 409 = another tab just rotated (retry). |
| POST | `/auth/verify-email` · `/auth/resend-verification` | Email verification (resend needs a session). Unverified users cannot register connectors or invite people. |
| POST | `/auth/mfa/verify` | Second login step: `{mfa_token, code \| recovery_code}`. `/auth/login` returns `{mfa_required: true, mfa_token}` instead of a session when 2FA is on. |
| POST | `/auth/mfa/setup` · `/mfa/enable` · `/mfa/disable` | TOTP enrolment (QR URI + secret), confirm with a code (returns 10 recovery codes once), disable needs password + code. |
| GET/POST | `/auth/invites/preview` · `/auth/accept-invite` · `/auth/accept-invite/existing` | Invitation acceptance (new account, or signed in as the invited email). |
| GET/PATCH/DELETE | `/organizations/members[/{user_id}]` | List (any member); change role (owner); remove (admin, owner for admins). |
| GET/POST/DELETE | `/organizations/invites[/{id}]` | Pending list, invite `{email, role}` (admin, verified; owner invites admins), revoke. |

Passwords: 10-128 chars with upper, lower and a digit. 429 after repeated attempts (login 8 per 15 min per IP+email).
Not built yet: ownership transfer, regenerating recovery codes, listing/revoking individual devices.

## Endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/connectors` | `[{id, name, online, last_seen_at, revoked}]` |
| POST | `/connectors` | Admin. Body `{name}`. 201 `{...connector, device_token}`. Token is returned once. |
| POST | `/connectors/{id}/pairing-code` | Verified admin. Issues a one-time code to re-pair an existing Bridge connector. |
| POST | `/connectors/{id}/revoke` | Admin. Drops a live socket. |
| POST | `/connectors/{id}/companies/discover` | Returns `CompanyResponse[]`. 503 offline, 504 no response, 422 connector error, 502 bad shape. |
| GET | `/companies` | `[{id, connector_id, tally_guid, name, tally_version, financial_year_start, financial_year_end, last_discovered_at}]` |
| GET | `/companies/{id}/ledgers` | Passes through the connector payload (shape defined by the .NET connector, not typed by the API). |
| GET | `/companies/{id}/ledgers/{ledger_id}` | Same, single ledger. |
| POST | `/companies/{id}/ledgers` | Body `{name, parent_group, opening_balance (decimal string), narration?}` -> `MutationResult` |
| PATCH | `/companies/{id}/ledgers/{ledger_id}` | Partial body, same fields; empty body -> 400 |
| DELETE | `/companies/{id}/ledgers/{ledger_id}` | `MutationResult`; Tally decides if deletion is allowed |
| GET | `/jobs` | Latest 50 jobs for the organization |
| GET | `/jobs/{id}` | One job |
| GET | `/audit-logs?limit=&offset=` | Owner/admin only. Successful authenticated changes and document downloads since audit logging was enabled; no request bodies are stored. |
| GET | `/health` (no prefix) | `{status: "ok"}` |

### Error shapes

- Normal errors: FastAPI `{ "detail": string }`. Validation (422 on request bodies): `detail` is an array of `{loc, msg, type}`.
- Ledger mutations return a `MutationResult` body `{job_id, status, result, error}` with:
  - `200` status `SUCCEEDED`
  - `422` status `FAILED` (error text from Tally/connector; **not** a `{detail}` body)
  - `202` status `UNCERTAIN` (may have been applied in Tally; never retry blindly, reconcile first)
- Company-scoped routes return 404 for companies of other organizations, 409 for a revoked/unassigned
  connector, 503 when the connector is offline.

### Job object

`{id, company_id, connector_id, action, status, result_payload, error, created_at, finished_at}`
Status: `QUEUED | SENT | SUCCEEDED | FAILED | UNCERTAIN`.

## WebSocket

- `/ws/connectors` is for the **Windows connector device only** (device bearer token). Browsers must not use it.
- **The backend has no browser WebSocket.** No job-progress, connector-status, discovery or notification events
  exist for the web app. Until one is added, the frontend polls (`refetchInterval`) connectors and jobs.
  `lib/websocket/backoff.ts` is ready for when a contract exists.

## Accounting data endpoints

The accounting workspace uses the selected company and reads current data through its assigned Tally connector.

## GST demo XML preview

The GST Demo XML page supports the illustrative `TallyEntryGSTDemo` format in `GST-DEMO-VOUCHERS.xml`. It can validate and canonicalize an XML document containing multiple sales/purchase vouchers, including item HSN/GST defaults with voucher-level overrides, intra-state CGST+SGST, interstate IGST, ledger balances, and invoice totals.

| Endpoint | Contract |
|---|---|
| `POST /companies/{id}/gst/xml/validate` | JSON `{ "xml": "<...>" }`; returns validated voucher details and sales/purchase taxable totals, GST totals by component, and invoice total. |
| `POST /companies/{id}/gst/xml/export` | Same JSON request; returns canonical illustrative XML as an attachment. |

This is a TallyEntry-only preview format, not a TallyPrime XML import/export contract. It does not post vouchers to Tally, persist GST item defaults, or generate filing-ready returns. Native Tally XML, persistent item/party GST master settings, and reports based on live Tally voucher data require the user's exported TallyPrime 7.2 samples.
Voucher lists open a detail view with create and cancel actions. Editing is temporarily disabled: the PATCH endpoint rejects requests with HTTP 409, and the Bridge also blocks queued update jobs without contacting Tally, until voucher alteration is verified against TallyPrime.

| Screen area | API paths |
|---|---|
| Vouchers | `GET /companies/{id}/vouchers` and `GET /companies/{id}/{sales,purchases,payments,receipts,contras,journals,credit-notes,debit-notes}` |
| Reports | `GET /companies/{id}/reports/{daybook,ledger,trial-balance,profit-loss,balance-sheet,cash-book,bank-book,receivables,payables,sales-register,purchase-register,stock}` |
| Inventory | `GET /companies/{id}/inventory/{stock-summary,valuation,stock-movements,godowns}` |
| Masters | `GET /companies/{id}/{groups,stock-groups,stock-items,units,godowns,cost-centres,cost-categories,voucher-types}` |

Voucher lists, daybook/registers, and paged catalog/inventory queries accept `limit` and `offset`. Period reports accept `from` and `to`; as-at reports accept `as_on`. Their defaults and response models are defined by the FastAPI routers under `services/api/app/domains`.

Purchase voucher forms keep your voucher number separate from the seller's invoice reference. The API carries `voucher_number` and `supplier_reference` separately through the Bridge; Tally auto-numbering may be used for your number, while the seller reference is written to Tally's `REFERENCE` field.

Voucher edits are temporarily disabled at both the API and Bridge until the TallyPrime Alter request has been verified; PATCH requests are rejected without being sent to Tally. Voucher creation and cancellation remain available.

## Document center

All document paths are company-scoped and require the company to belong to the signed-in organization.

| Method | Path | Purpose |
|---|---|---|
| GET | `/companies/{id}/documents` | Search and page stored documents; optional `kind` filter. For Excel-kind files, `extension=csv|xlsx` filters by file extension. |
| POST | `/companies/{id}/documents` | Upload a PDF, invoice file, XML, XLSX or CSV |
| GET | `/companies/{id}/documents/{document_id}` | Get document metadata |
| DELETE | `/companies/{id}/documents/{document_id}` | Delete a stored file |
| GET | `/companies/{id}/documents/{document_id}/download` | Download the file as an attachment |
| GET | `/companies/{id}/documents/{document_id}/import/preview` | Preview parsed XML/Excel/CSV and text-based PDF invoice drafts; optional Tally name validation |
| POST | `/companies/{id}/documents/{document_id}/import/preview` | Apply reviewed edits and optional `ledger_mappings`, `voucher_type_mappings`, `stock_item_mappings`, and `unit_mappings` (source master → existing target master), then recheck in Tally |
| POST | `/companies/{id}/documents/{document_id}/import/post` | Apply the same optional master mappings and post valid imported vouchers to Tally |
| POST | `/companies/{id}/exports` | Generate a CSV report export |
| GET | `/companies/{id}/exports` | Export history |

Text-based PDF tax invoices can be previewed as Sales or Purchase drafts, including itemized goods, service invoices, GST, discounts, and round-off. Scanned/image-only PDFs are not OCR-scanned. The selected Tally company GSTIN determines invoice direction when it matches exactly one invoice party; otherwise choose Sales or Purchase in the preview. Audit history starts when the audit table is created; it does not backfill earlier actions. It records successful authenticated writes and document downloads, not request bodies, failed requests, or sign-ins.

Uploaded Document Center files (PDFs, invoice images, XML, XLSX, and CSV) and their metadata are automatically deleted after 24 hours. Cleanup runs periodically; a file being actively posted is left for the next cleanup pass. Generated CSV exports are retained. Bank-statement uploads are temporary and deleted after extraction.

The Document Center recognizes the uploaded Vouchrit Excel templates for Journal, Sales, Purchase, Credit Note, and Debit Note vouchers, including itemized and non-itemized layouts. Multi-row invoices are grouped by voucher number, date, and party. Itemized stock rows require matching stock items in Tally. Default Sales/Purchase/return and tax ledgers are selected from exact common ledger names in the company; if no candidate exists, preview marks the voucher invalid rather than guessing. Users can map missing ledger names or default ledger candidates to existing Tally ledgers during preview; mappings are revalidated against Tally during preview and posting. Purchase invoice numbers are sent as supplier references while Tally auto-numbers the purchase voucher. GST amounts are posted to the matching tax ledgers; GSTIN, place of supply, original invoice details, HSN/GST rates, and additional stock descriptions are shown for review but do not modify Tally party or stock-item master settings.

The two uploaded Vouchrit bank-statement Excel layouts (Date/Narration/Withdrawals/Deposits/Balance and Date/Narration/Amount/Debit-Credit/Balance) are accepted through Bank Statements, separately from voucher imports.

The Excel Import page provides one shared upload control and a **Template** menu for all supported voucher workbooks. The Sales, Purchase, Journal, Credit Note, and Debit Note transaction pages also provide upload controls and a **Template** menu limited to the matching voucher type. When a Tally check finds a missing ledger, voucher type, stock item, or unit, the import preview offers to map it to an existing master of the same type; ledgers, stock items, and units can also be created in Tally. Mappings are checked against Tally during preview and posting. Ledger group and stock-item group/unit details can be reviewed before creating a master. Files are served from the web app's `/templates/` static directory.

## Missing contracts (frontend shows these as unavailable)

| Area | What is missing |
|---|---|
| Auth | ownership transfer, session/device list, SSO |
| Dashboard | Combined accounting figures and charts on the dashboard |
| Vouchers | Print and PDF screens |
| Inventory | Batches, expiry and closing stock by godown |
| Documents | OCR/invoice field extraction, archive and retention controls |
| Sync | Sync now, retry, reconcile uncertain jobs, conflicts, logs; job pagination/filtering |
| Connectors | Test connection, logs, connection history, errors, last successful operation, Tally version, connected company |
| Admin | Organization settings (users/permissions and audit events are available) |
| Ledgers | Server-side search/sort/pagination; typed ledger field schema (GST, bank, mailing, credit limit); a documented list/get payload shape (the UI accepts an array or `{ledgers|items|data: [...]}` with `tally_id|id|guid`, `name`, `parent_group|parent`, `opening_balance`); ledger ids containing `/` cannot be addressed in the URL |
| Company | Active-company selection is client-side; `PATCH /companies/{id}` can update the TallyEntry display label and locally stored GSTIN/state/registration type. GST settings do not update Tally masters |

Do not add frontend calls for anything in this table until the backend ships the endpoint.


## Bank statements (added with the Bridge integration)

Screen: `/documents/bank-statements` (`features/bank-imports`). Full rules and the wire protocol: `services/api/INTEGRATION.md`.

| Endpoint | Purpose |
|---|---|
| `GET /bank-imports/banks` | Supported banks for PDF/image extraction. `503` = optional extraction engine not installed |
| `POST /companies/{id}/bank-imports` (multipart: `file`, optional `bank_key`, `pdf_password`) | Upload PDF/image, CSV, or Excel (`.xlsx`). CSV/Excel use common date, description, debit/credit or amount/type, and optional balance columns and do not require the optional extraction engine. `202`; poll the import. `409` same file already imported, `415` wrong type, `413` too large |
| `GET /companies/{id}/bank-imports[/{import_id}]` | List / detail (rows, `balance_check`, per-row `issues` and `posting` state). Poll every ~2 s while `PROCESSING` or any row is `QUEUED/SENT/ACCEPTED` |
| `PATCH …/{import_id}` `{bank_ledger_name, bank_account_number}` | Choose the bank ledger and review/correct the extracted account number |
| `POST …/{import_id}/create-bank-ledger` | Create or select a `Bank Accounts` ledger using the reviewed account number. User-triggered; uncertain jobs must be checked in Tally before retrying |
| `GET …/ledger-rules` · `POST …/{import_id}/ledger-rules` · `DELETE …/ledger-rules/{rule_id}` | Manage company-scoped narration phrase rules. A matching rule assigns its ledger across unassigned rows and future uploads without approving them |
| `PATCH …/{import_id}/transactions/{id}` · `POST …/transactions/bulk` | Edit date/narration/ledger, approve/skip. Editing withdraws approval; posted rows are frozen |
| `POST …/{import_id}/post` `{acknowledge_balance_issues}` | `202` + job ids and `skipped_duplicates`; previously posted rows from overlapping statements are marked skipped while other eligible rows are queued. Other validation failures return `422` with `problems: [{seq, code, message}]` |
| `DELETE …/{import_id}` | `409` if any voucher was posted or may have been |

Money fields are decimal strings. A row's `posting.status` is `NOT_POSTED | QUEUED | SENT | ACCEPTED | SUCCEEDED | FAILED | UNCERTAIN`; **never offer "post again" for `UNCERTAIN`** (the Bridge reconciles and the status updates by itself).
Pending rows may include `suggested_ledger_name` and `suggestion_match_count` based on similar narrations from previously approved transactions in the same company, or a match from available Tally ledger names using shared alphabetic 3-, 4-, or 5-character sequences and six-digit numeric sequences in the narration. A unique narration match is selected on the pending row for review; ambiguous or unavailable matches are left for the user. Saved narration rules are company-scoped in the API, reload in the browser next time, and assign matching rows without approving or posting them. Suspense is only a fallback, not a rule target.

Connectors: `POST /connectors` now also returns `pairing_code` + `pairing_expires_at` (for the Bridge) next to `device_token`; `GET /connectors` adds `paired` and `device_info` (latest heartbeat, includes company GUIDs). Ledger narration is not supported by the Bridge.
