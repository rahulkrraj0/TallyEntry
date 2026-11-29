"""Thin, replaceable wrapper around the bank statement engine (the `tallyentry_bank_engine` package).

The engine is an OPTIONAL install (it pulls in pdfplumber, pandas and optionally OCR/torch). The API imports it
lazily, so the rest of the backend runs without it and the bank-import endpoints answer 503 until it is installed.
Everything the API needs from the engine goes through the three functions below, so tests (and a future
out-of-process worker) can swap them in one place.
"""

import importlib
import importlib.util
from typing import Any

SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}


class BankEngineUnavailable(Exception):
    pass


def is_available() -> bool:
    return importlib.util.find_spec("tallyentry_bank_engine") is not None


def _module():
    try:
        return importlib.import_module("tallyentry_bank_engine")
    except ImportError as exc:
        raise BankEngineUnavailable(
            "The bank statement engine is not installed (pip install -r requirements-engine.txt)."
        ) from exc


def supported_banks() -> list[dict[str, str]]:
    return _module().supported_banks()


def process_statement(path: str, bank_key: str | None, pdf_password: str | None) -> dict[str, Any]:
    """Blocking and CPU/IO heavy: call from a worker thread. Returns the engine's JSON-friendly result dict."""
    return _module().process_statement(path, bank_key=bank_key, pdf_password=pdf_password).to_dict()
