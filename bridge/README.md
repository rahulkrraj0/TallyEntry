# TallyEntry Bridge (core + smoke tests)

BCL-only .NET 8 library implementing the Bridge features that TallyConnector does not provide.
Run: `dotnet run --project tests/TallyEntry.Bridge.SmokeTests`  (162 checks, exit code 0 = all pass)

## Implemented (src/TallyEntry.Bridge.Core)
| File | Feature |
|---|---|
| Security.cs | Host allowlist + operation policy (DeleteVoucher denied), encrypted device credentials |
| Transport.cs | HTTP client: allowlist before socket, timeouts, response size cap, fresh connection per request (no hidden POST retry), failure classification (not-delivered vs maybe-delivered) |
| Xml.cs | Safe XML building/parsing (DOCTYPE prohibited; invalid numeric character references from Tally are removed), LINEERROR + counts + STATUS + IGNORED checks, import counts accepted under IMPORTRESULT or a bare RESPONSE root, company and ledger lists use explicit inline TDL collections, collection fields read from attributes or child elements, product/version parsing, capability registry |
| Adapters.cs | ITallyProtocolAdapter, ERP9 + Prime XML adapters, version-detecting factory, strict "HTTP 200 != success" acceptance |
| Jobs.cs | Idempotency, state machine incl. UNCERTAIN/ManualReview, fsync'd atomic job store, crash recovery, reconciliation (never resends; verifies voucher type+number client-side, ManualReview if it cannot), background sweep with settle delay + exponential backoff, unexpected errors after a send => Uncertain (never Failed), per-key and per-endpoint serialization |
| Agent.cs | Pairing, heartbeat, job protocol events; durable event outbox (at-least-once; cloud must dedupe by job id + event); one bad job never stops the batch; Uncertain jobs resolved on later ticks; cloud can name a company only, never a host/port |

## NOT verified / NOT included
- Nothing was run against real TallyPrime or ERP 9. `tools/TallyEntry.Bridge.MockTally` models the blueprint's XML,
  so request shapes (export collections, voucher identification, GUID cancel) are illustrative and must be replaced
  with fixtures exported from real test companies.
- TallyConnector (NuGet) was not restored (no NuGet access in the build sandbox). Intended seam: implement
  ITallyProtocolAdapter on top of its TallyPrimeService (Setup(url, port), GetLedgersAsync, ...) as an alternative
  to TallyXmlAdapter, then re-run the same smoke suite against it. Check its LICENSE and ERP 9 support first.
- WiX installer and tray icon are not included. `TallyEntryBridge-Setup.exe` is a Windows Forms
  setup/manager that installs the Bridge service, edits cloud/Tally settings, and shows endpoint status.
  (the Windows service host is: see "Host and Windows service" below).
- Inventory vouchers with stock-item accounting allocations are implemented. GST-registration details and the Prime 7 native JSON adapter are not implemented. Party-ledger flags,
  bill allocations (new reference) and tax-as-ledger-lines are supported; voucher import is covered by the MockTally smoke suite but remains unverified against a live Tally company.

## Host and Windows service
| Project | Purpose |
|---|---|
| src/TallyEntry.Bridge.Host | `BridgeWorker` (the service loop), `BridgeSettings` (+ validation), `AddTallyEntryBridge(...)` DI wiring. Built and tested in the smoke suite. |
| src/TallyEntry.Bridge.Service | Windows Forms setup/manager and Windows service host with the real WebSocket cloud transport. **Not in the .sln** (it needs the `Microsoft.Extensions.Hosting.WindowsServices` NuGet package). Publish the Windows 10 build with `dotnet publish src/TallyEntry.Bridge.Service -c Release -f net8.0-windows -r win-x64 --self-contained -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true`. For the legacy Windows 8.1 installer, use `-f net6.0-windows`; .NET 6 is out of support. |
| installer/*.ps1 | Draft install/uninstall (service + crash-restart policy + data-folder ACLs). **Untested** (no Windows machine available). |

Worker behaviour: on start, interrupted jobs are recovered (Processing -> Uncertain, never resent); if not paired it waits for
`TallyEntryBridge:PairingCode` (read live, config file or env var `TallyEntryBridge__PairingCode`); then each tick it sends a heartbeat when due
and polls/processes jobs. Cloud failures back off 2x per failure up to `MaxBackoffSeconds` (+/-20% jitter) and never stop the service; invalid
configuration refuses to start and lists every problem; a damaged job store stops the service rather than risk duplicate postings. Shutdown
cancels in-flight work: a job interrupted mid-send is recovered as Uncertain and reconciled on the next start.
Configuration is local only: approved Tally host/ports and company assignments cannot be changed by the cloud.

Verified by running the service entry point (with a stub for `AddWindowsService`): unpaired wait, placeholder-transport error, invalid-config
refusal and clean stop. Not verified: running it as a real Windows service.

## Changes since the first review
Fixed and covered by tests (section 11 of the smoke suite): RESPONSE-root import replies no longer mistaken for errors; attribute-or-child-element
collection parsing; reconcile no longer trusts server-side filtering; redelivery of a job stuck in Accepted; unexpected exceptions after a send;
fsync'd job store and concurrency-safe snapshots; durable event outbox; background reconcile sweep with settle delay (30 s) and backoff.

## Second review round (all covered by smoke-suite section 13)
- **Reconcile proof:** a "not found" is trusted only if the lookup has been seen to return identifiable vouchers (same day, or earlier for that
  company); otherwise the job goes to ManualReview `NOT_FOUND_UNPROVEN`. Cost: after a restart, the first not-found for a quiet company needs a human.
- **Lookup request:** date-bounded inline TDL collection that FETCHes identity fields; the invented SVREFERENCE/SVGUID/SVVOUCHERTYPE filters are gone
  and all matching (number/reference/guid) is done client-side. The TDL shape itself is UNVERIFIED.
- **Voucher alteration:** creates now carry a stable REMOTEID; updates read and reuse the voucher's original REMOTEID and Tally VCHKEY. Vouchers without both identifiers are refused before import. If Tally reports a create instead of an alter, the job is held for manual review and further updates for that voucher are blocked; no deletion is attempted.
- **Numbering:** `VoucherSpec.AutoNumber` omits VOUCHERNUMBER so Tally numbers the voucher; reconciliation then matches on REFERENCE only.
- **Vouchers:** party-ledger flag, PARTYLEDGERNAME, optional bill allocation (new reference) on the party line.
- **Voucher import envelope:** vouchers are sent as `Import` / `Data` with ID `Vouchers`, matching the Bridge's working master-import protocol; both manual voucher creation and bank-import posting use this shared path.
- **Encoding:** replies auto-detected (UTF-8/UTF-16, BOM or not); optional UTF-16 requests (`TallyUtf16Requests`). Which one real ERP 9 needs is untested.
- **Product hint:** `ApprovedEndpoints[].Product` is used only when the endpoint does not report its product.
- **DPAPI:** `DpapiProtector` (machine scope, crypt32 P/Invoke) is selected on Windows; compiled but never executed.

## Still unverified against real Tally
All XML shapes (import replies, collection field layout, the TDL lookup, voucher tags such as REFERENCE / PARTYLEDGERNAME / BILLALLOCATIONS.LIST),
real ERP 9 encoding behaviour, and DPAPI on Windows. Capture real request/response pairs from test companies and replace the mock fixtures.


## Cloud connection (added)

The real cloud transport is `WebSocketCloudTransport` (`src/TallyEntry.Bridge.Core/CloudTransport.cs`), registered by
`AddTallyEntryCloudTransport()` and used by the Windows service. Set `TallyEntryBridge:CloudBaseUrl` (https; http only for localhost)
and `PairingCode` (one-time, from the web app). The Bridge dials **out** over a WebSocket; the cloud pushes jobs and read-only queries
(`companies`, `ledgers`, `ledger`). Jobs are queued for the existing poll loop, so idempotency, the state machine and reconciliation
are unchanged; the worker wakes as soon as a job arrives. Queries are answered immediately, only for companies that are open in Tally
**and** assigned in local config. A job may carry `company_name`; if it differs from the assignment the Bridge refuses it (`COMPANY_NAME_MISMATCH`).
Wire format and runbook: the API repo's `INTEGRATION.md`.

For a Windows PC installation walkthrough, see [NEW-PC-SETUP.md](NEW-PC-SETUP.md). The default service
configuration targets `https://api.tallyentry.com`; the published API hostname must route to the API service.

`tools/TallyEntry.Bridge.E2EHost` runs a mock Tally plus the real Bridge for the API's end-to-end tests (not shipped).
Offline restore in a sandbox without NuGet access: `dotnet restore <project> --configfile <empty-feed nuget.config>`.
Smoke tests: 107 checks (93 original + 14 for the cloud wire format, queries, company-name guard and pairing).
