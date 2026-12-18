# TallyEntry Demo Excel & CSV Files

This folder contains ready-to-upload demo spreadsheets for every Excel/CSV format supported by TallyEntry, built directly from the app's official templates and supported GST/custom formats.

## 1. `app_templates/` (Official App Templates from `apps/web/public/templates/`)

Upload voucher templates in **Documents**, and bank statement templates in **Bank Statements**:

- `journal.xlsx` — Journal (2 demo vouchers)
- `sales-itemized.xlsx` — Sales with stock items (2 demo vouchers, 4 items)
- `sales-non-itemized.xlsx` — Sales without items (2 demo vouchers)
- `purchase-itemized.xlsx` — Purchase with stock items (2 demo vouchers, 4 items)
- `purchase-non-itemized.xlsx` — Purchase without items (2 demo vouchers)
- `credit-note-itemized.xlsx` — Credit Note with stock items (2 demo vouchers, 4 items)
- `credit-note-non-itemized.xlsx` — Credit Note without items (2 demo vouchers)
- `debit-note-itemized.xlsx` — Debit Note with stock items (2 demo vouchers, 4 items)
- `debit-note-non-itemized.xlsx` — Debit Note without items (2 demo vouchers)
- `bank-statement-withdrawals-deposits-demo.xlsx` — App's Withdrawals & Deposits template populated with 5 demo transactions
- `bank-statement-amount-dr-cr-demo.xlsx` — App's Amount + Dr/Cr template populated with 5 demo transactions

## 2. `gst/` (GST Return Formats with Demo Data)

Upload in **Documents** (as Invoice):

- `gst_cafe_2a_purchase_demo.xlsx` — GSTR-2A Purchase export (29 demo Purchase vouchers)
- `gst_portal_2a_b2b_demo.xlsx` — Official GST Portal GSTR-2A template (`B2B` sheet populated with 3 Purchase invoices)
- `gst_r1_sales_demo.csv` — GSTR-1 Sales CSV format (2 demo Sales invoices)

## 3. `custom_and_standard/` (Standard & AI Custom Template Demo Files)

- `standard_vouchers_demo.xlsx` & `standard_vouchers_demo.csv` — Standard columnar format (`Date, Voucher Type, Voucher No, Ledger, Debit, Credit, Narration`) containing mixed Journal, Payment, and Receipt vouchers (works automatically without custom template).
- `custom_invoice_demo.xlsx` & `custom_invoice_demo.csv` — Custom column headers (`Posting Day`, `Bill Ref`, `Account Name`, `Money Out`, `Money In`, `Details`). Upload in **Documents**, click **Create format with AI** (or paste the JSON below), select **Entry Type** (`Journal`), and preview/import:

```json
{
  "name": "Custom Posting Export",
  "mapping": {
    "date": "Posting Day",
    "number": "Bill Ref",
    "ledger": "Account Name",
    "debit": "Money Out",
    "credit": "Money In",
    "narration": "Details"
  }
}
```

- `custom_bank_statement_demo.xlsx` — Custom bank columns (`Posted On`, `Particulars`, `Debit Amt`, `Credit Amt`, `Running Bal`). Upload in **Bank Statements** and map:

```json
{
  "name": "Custom Bank Export",
  "mapping": {
    "date": "Posted On",
    "narration": "Particulars",
    "debit": "Debit Amt",
    "credit": "Credit Amt",
    "balance": "Running Bal"
  }
}
```
