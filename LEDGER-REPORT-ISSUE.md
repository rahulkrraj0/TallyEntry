# Ledger report and Tally freeze

## What users see

Opening a ledger report can leave the page waiting for data. Some requests return `Tally did not answer in time`; during these attempts, TallyPrime has stopped responding and Windows has recorded Application Hang events.

## Evidence and likely cause

- The API log recorded a ledger report for `MR G` spanning 2026-04-01 through 2026-11-20. That is an approximately eight-month request; the API returned HTTP 422.
- The Bridge reads voucher details from Tally as a collection, then applies paging locally. Paging therefore does not limit the initial work Tally must do.
- Ledger reports use the same voucher-list flow as All Vouchers. The Bridge filters the returned voucher details by ledger rather than applying a ledger-specific TDL filter inside Tally.
- A request timeout means Tally did not return a response in time; it does not identify whether the filter, collection size, or Tally itself caused the delay.

## Voucher-flow behavior now in the application

- Ledger Report uses the same `/vouchers` list flow as All Vouchers.
- Ledger Report uses the same date defaults, pagination, search/filter parameters, voucher detail dialog, edit flow, and cancel flow.
- The date range is validated in the web form, and requests use the normal All Vouchers retry behavior.
- The Bridge serializes HTTP calls to each Tally endpoint.

## Remaining limitation

The Bridge filters by ledger and paginates only after reading the voucher collection from Tally. A very busy period may still require a large export and may be slow or freeze Tally.

## Validation and status

- API report tests and the web test suite passed after the safeguards were added.
- The API and web Docker containers were healthy after deployment.
- Ledger reports now use the standard voucher-list path, not the ledger-statement snapshot path.
- No live ledger request was made as part of the final deployment verification. Live Tally responsiveness and successful data retrieval are not confirmed.

## Recommended next diagnostic step

Use a test company or a backed-up company with a small date range and collect the exact Bridge/Tally response and elapsed time. For large books, implement server-side Tally paging or a Tally-native ledger report instead of exporting the full voucher collection.
