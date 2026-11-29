# TallyEntry Bank Statement Processing Engine

This package extracts transactions from bank statement PDFs and image files using the bank-specific parsers supplied in `bank_to_tally.py`. It is a refactor of the extraction/export core, not a rewrite of the parsing algorithms.

## What is included

- The original bank parser/configuration logic, with the Tkinter desktop UI removed (`tallyentry_bank_engine/legacy_engine.py`).
- A service boundary that validates file type/size, performs bank detection, normalizes extracted values, and returns JSON-friendly transaction records (`service.py`).
- Decimal conversion at the application boundary; amounts are serialized as decimal strings.
- Original Excel export layout exposed as `export_result_to_excel()`.
- Bank list helper via `supported_banks()`.

## Supported bank configurations

The package exposes the exact bank keys/labels present in the source file. Query them at runtime using `supported_banks()`; do not assume every bank layout has equal parser coverage. Some banks use dedicated parsers, while others use generic PDF text/OCR fallback.

Punjab National Bank (`PNB`) text-based PDFs are auto-detected by the bank name or IFSC prefix. The positional parser handles PNB's separate debit/credit columns and newest-first transaction order, normalizing Dr-side cash-credit balances to the import ledger convention while preserving the statement's reported balances. Scanned PNB statements still use the generic OCR fallback and should be reviewed carefully.

## Local setup

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

OCR/runtime dependencies:
- Tesseract is required only for its OCR fallback path; install the OS binary separately.
- Poppler is required by `pdf2image` for PDF rasterization; install the OS package/binaries separately and configure PATH where needed.
- EasyOCR downloads/loads its model on first use; plan for the model cache and startup time in production.

## Use from FastAPI

```python
from tallyentry_bank_engine import process_statement

result = process_statement(
    saved_upload_path,
    bank_key=None,  # auto-detect PDF; pass a supported key for images/ambiguous statements
    progress_callback=lambda message: logger.info("bank import: %s", message),
)
payload = result.to_dict()
```

Call this service from your existing background-job mechanism, not directly inside a long-running HTTP request. Store the upload under a generated server-side name; never trust a client-supplied path. Enforce tenant ownership and authorization in your API layer. Delete temporary files according to your retention policy.

## Integration boundary for TallyEntry

This package intentionally does **not** add or invent database models, API routes, job persistence, auth, ledger lookup, or connector messages. Wire it into the existing TallyEntry import/job architecture after reviewing the current backend source. The extraction result is a draft only. Require user review, ledger mapping, duplicate checks, and balance validation before any posting workflow.

No direct Tally voucher posting is implemented here. It must be added only after the existing C# connector's voucher protocol and backend job contract are inspected and tested.

## Security and accounting cautions

- Bank statements contain sensitive financial data. Use private storage, strict tenant isolation, access controls, encryption at rest/in transit, audit logs, and a documented deletion/retention policy.
- Do not log statement contents, account numbers, passwords, OCR text, or transaction narrations unnecessarily.
- PDF password support is passed to the parser; do not persist passwords.
- OCR and bank layouts can produce errors. `confidence_status` is a workflow hint, not a statistical confidence score. Every row must be reviewed before posting.
- The retained legacy parser uses floating point internally. The service converts its results to `Decimal`-quantized strings at the boundary, but a future hardening pass should convert arithmetic inside the parser itself to `Decimal` and add bank-specific fixture tests.
- Verify ownership and licensing/provenance of the original script before commercial redistribution.

## Testing status

The package can be syntax/import checked in an environment with the dependencies installed. No sample bank statements were supplied with this task, so extraction accuracy for each bank has not been validated here. Add anonymized fixtures for each supported bank and scanned/digital PDF variants before production rollout.
