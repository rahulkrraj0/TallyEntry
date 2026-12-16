from __future__ import annotations

import pdfplumber

from tallyentry_bank_engine import legacy_engine


class FakePage:
    def __init__(self, words):
        self.words = words

    def extract_words(self):
        return self.words


class FakePdf:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None


def word(text, x0, x1, top):
    return {"text": text, "x0": x0, "x1": x1, "top": top}


def test_canara_epassbook_uses_headers_for_wide_date_and_amount_columns(monkeypatch):
    words = [
        word("Date", 43.6, 68.9, 20),
        word("Particulars", 167.1, 223.8, 20),
        word("Deposits", 320.6, 367.2, 20),
        word("Withdrawals", 413.3, 478.6, 20),
        word("Balance", 517.1, 560.4, 20),
        word("Opening", 280, 330, 40),
        word("Balance", 354.2, 397.6, 40),
        word("3,29,915.70", 514, 589, 40),
        word("01-11-2026", 26.6, 87.9, 100),
        word("UPI credit", 110, 220, 100),
        word("2,000.00", 344, 400, 100),
        word("3,31,915.70", 514, 589, 100),
        word("02-11-2026", 26.6, 87.9, 160),
        word("Cheque payment", 110, 220, 160),
        word("5,000.00", 430, 487, 160),
        word("3,26,915.70", 514, 589, 160),
    ]
    monkeypatch.setattr(
        pdfplumber, "open", lambda *_args, **_kwargs: FakePdf([FakePage(words)])
    )
    monkeypatch.setattr(
        legacy_engine,
        "_detect_file_type",
        lambda *_args, **_kwargs: {
            "extension": ".pdf",
            "is_pdf": True,
            "is_image": False,
            "is_scanned": False,
        },
    )

    transactions, opening_balance = legacy_engine.extract_transactions(
        "statement.pdf", legacy_engine.BANK_CONFIGS["CANARA"]
    )

    assert opening_balance == 329915.70
    assert [(txn["Deposit"], txn["Withdrawal"], txn["Closing_Balance"])
            for txn in transactions] == [
        (2000, 0.0, 331915.70),
        (0.0, 5000, 326915.70),
    ]
