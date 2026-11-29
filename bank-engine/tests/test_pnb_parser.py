from __future__ import annotations

import pdfplumber

from tallyentry_bank_engine import legacy_engine


class FakePage:
    width = 1272
    height = 1315

    def __init__(self, words=None, text=""):
        self.words = words or []
        self.text = text

    def extract_words(self):
        return self.words

    def extract_text(self):
        return self.text

    def crop(self, _bbox):
        return self


class FakePdf:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def close(self):
        return None


def word(text, x0, x1, top):
    return {"text": text, "x0": x0, "x1": x1, "top": top}


def pnb_transaction(txn_no, date, narration, amount, balance, top, amount_x, balance_side="Dr."):
    return [
        word(narration, 260, 440, top - 8),
        word(f"{balance:,.2f}", 1063, 1145, top - 8),
        word(txn_no, 64, 137, top),
        word(date, 165, 236, top),
        word("-", 673, 678, top),
        word(f"{amount:,.2f}", amount_x, amount_x + 62, top),
        word(balance_side, 1126, 1145, top + 8),
    ]


def test_pnb_detection_uses_ifsc_in_extended_first_page_header(monkeypatch):
    page = FakePage(text="Punjab National Bank\nIFSC Code: PUNB0826300")
    monkeypatch.setattr(pdfplumber, "open", lambda *_args, **_kwargs: FakePdf([page]))

    assert legacy_engine.detect_bank_from_pdf("statement.pdf") == "PNB"


def test_pnb_parser_preserves_columns_order_and_reported_balances(monkeypatch):
    words = []
    # PNB prints the newest transaction first.
    words.extend(pnb_transaction("T002", "02-04-2026", "UPI/CR latest", 60, 940, 100, 983))
    words.extend(pnb_transaction("T001", "01-04-2026", "UPI/CR earlier", 40, 1000, 140, 883))
    page = FakePage(words=words)
    monkeypatch.setattr(pdfplumber, "open", lambda *_args, **_kwargs: FakePdf([page]))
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
        "statement.pdf", legacy_engine.BANK_CONFIGS["PNB"]
    )

    assert opening_balance == 960
    assert transactions == [
        {
            "Date": "01-04-2026",
            "Narration": "UPI/CR earlier",
            "Chq_Ref": "",
            "Withdrawal": 0.0,
            "Deposit": 40,
            "Closing_Balance": 1000,
        },
        {
            "Date": "02-04-2026",
            "Narration": "UPI/CR latest",
            "Chq_Ref": "",
            "Withdrawal": 60,
            "Deposit": 0.0,
            "Closing_Balance": 940,
        },
    ]


def test_pnb_credit_balance_keeps_standard_bank_movement_direction(monkeypatch):
    words = pnb_transaction(
        "T001", "01-04-2026", "NEFT debit", 40, 960, 100, 883, balance_side="Cr."
    )
    page = FakePage(words=words)
    monkeypatch.setattr(pdfplumber, "open", lambda *_args, **_kwargs: FakePdf([page]))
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
        "statement.pdf", legacy_engine.BANK_CONFIGS["PNB"]
    )

    assert opening_balance == 1000
    assert transactions[0]["Withdrawal"] == 40
    assert transactions[0]["Deposit"] == 0.0
    assert transactions[0]["Closing_Balance"] == 960
