from __future__ import annotations

import pdfplumber

from tallyentry_bank_engine import legacy_engine


class FakePage:
    width = 612
    height = 792

    def __init__(
        self,
        words: list[dict[str, object]],
        header_text: str = "",
        full_text: str | None = None,
    ):
        self.words = words
        self.header_text = header_text
        self.full_text = full_text if full_text is not None else header_text

    def extract_words(self) -> list[dict[str, object]]:
        return self.words

    def crop(self, _bbox: tuple[float, float, float, float]) -> "FakePage":
        return FakePage(self.words, header_text=self.header_text)

    def extract_text(self) -> str:
        return self.full_text


class FakePdf:
    def __init__(self, pages: list[FakePage]):
        self.pages = pages

    def __enter__(self) -> "FakePdf":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def close(self) -> None:
        return None


def word(text: str, x0: float, x1: float, top: float) -> dict[str, object]:
    return {"text": text, "x0": x0, "x1": x1, "top": top}


def test_sbi_parser_uses_statement_columns_and_explicit_opening_balance(
    monkeypatch,
) -> None:
    words = [
        word("Date", 37, 52, 10),
        word("Narration", 188, 218, 10),
        word("Ref/Cheque", 313, 351, 10),
        word("Branch", 379, 399, 10),
        word("Debit", 444, 460, 10),
        word("Credit", 497, 518, 10),
        word("Balance", 548, 573, 10),
        word("Opening", 43, 69, 100),
        word("Balance", 72, 99, 100),
        word("1,000.00", 145, 180, 100),
        word("01-Jun-26", 41, 82, 140),
        word("UPI/DR/TEST", 101, 180, 144),
        word("12345", 313, 338, 144),
        word("100.00", 430, 474, 144),
        word("900.00", 539, 581, 144),
    ]
    monkeypatch.setattr(
        pdfplumber, "open", lambda *_args, **_kwargs: FakePdf([FakePage(words)])
    )

    transactions, opening_balance = legacy_engine._extract_sbi("statement.pdf")

    assert opening_balance == 1000.0
    assert transactions == [
        {
            "Date": "01-06-2026",
            "Narration": "UPI/DR/TEST",
            "Chq_Ref": "12345",
            "Withdrawal": 100.0,
            "Deposit": 0.0,
            "Closing_Balance": 900.0,
        }
    ]


def test_bank_detection_uses_header_not_transaction_text(monkeypatch) -> None:
    page = FakePage(
        [],
        header_text="State Bank of India",
        full_text="State Bank of India\nAXIS BANK transfer narration",
    )
    monkeypatch.setattr(
        pdfplumber, "open", lambda *_args, **_kwargs: FakePdf([page])
    )

    assert legacy_engine.detect_bank_from_pdf("statement.pdf") == "SBI"


def test_extract_bank_account_number_requires_a_label_and_full_digits(monkeypatch) -> None:
    page = FakePage([], full_text="Account Number: 123456789012\nIFSC: SBIN0001234")
    monkeypatch.setattr(pdfplumber, "open", lambda *_args, **_kwargs: FakePdf([page]))
    assert legacy_engine.extract_bank_account_number("statement.pdf") == "123456789012"

    masked = FakePage([], full_text="Account No: XXXX XXXX 9012")
    monkeypatch.setattr(pdfplumber, "open", lambda *_args, **_kwargs: FakePdf([masked]))
    from PIL import Image

    monkeypatch.setattr(legacy_engine, "convert_from_path", lambda *_args, **_kwargs: [Image.new("RGB", (10, 10))])

    class EmptyReader:
        def readtext(self, _image):
            return []

    monkeypatch.setattr(legacy_engine, "get_ocr_reader", lambda: EmptyReader())
    assert legacy_engine.extract_bank_account_number("statement.pdf") is None
