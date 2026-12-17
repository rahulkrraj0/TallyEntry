from __future__ import annotations

import pdfplumber

from tallyentry_bank_engine import legacy_engine


class FakePage:
    width = 595
    height = 842

    def __init__(self, text: str):
        self._text = text

    def extract_text(self) -> str:
        return self._text

    def crop(self, _bbox):
        return self


class FakePdf:
    def __init__(self, pages: list[FakePage]):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def close(self):
        return None


PAGE_1 = """16-12-2026 13:57:52 UTTAR PRADESH GRAMIN BANK, GANESHPUR Page 1
REP31
Customer Account Ledger Report
Period : 01-11-2026 to 30-11-2026
Service OutLet : 6116 GANESHPUR
Account No : 75128619746 INR MS DURGA SAREE BHANDAR
Gl Sub Head Code : 13206 CURRENT ACCOUNT FROM OTHERS
Opening Balance : 31,650.87Cr
Peg Review date : 31-12-2099
-------------------------------------------------------------------------
Order by GL. Date.
03-11-2026 03-11-2026 BY CASH 4,40,000.00 4,71,650.87Cr NIU119970 GYU120361
03-11-2026 03-11-2026 STATEMENT CHG 118.00 4,71,532.87Cr AJ560889 GYU120361
03-11-2026 03-11-2026 Chrgs for NEFT Pymnt:BARBL26307115579 17.41 4,71,515.46Cr CDCI CDCI
03-11-2026 03-11-2026 NEFT-BARBL26307115579-Krishna fashion 1,00,018.00 3,71,497.46Cr CDCI CDCI
03-11-2026 03-11-2026 Chrgs for NEFT Pymnt:BARBL26307115805 17.41 3,71,480.05Cr CDCI CDCI
03-11-2026 03-11-2026 NEFT-BARBL26307115805-Krishna fashion 2,00,000.00 1,71,480.05Cr CDCI CDCI
12-11-2026 12-11-2026 Chrgs for NEFT Pymnt:BARBL26316278296 17.41 1,71,462.64Cr CDCI CDCI
12-11-2026 12-11-2026 NEFT-BARBL26316278296-khusi print 1,41,500.00 29,962.64Cr CDCI CDCI
16-11-2026 16-11-2026 BY CASH 5,00,000.00 5,29,962.64Cr NIU119970 GYU120361
16-11-2026 16-11-2026 Chg Cash handling for:26-10-2026 48.00 5,29,914.64Cr AJ560889 AJ560889
16-11-2026 16-11-2026 Chg Cash handling for:21-10-2026 24.00 5,29,890.64Cr AJ560889 AJ560889
17-11-2026 17-11-2026 Chrgs for NEFT Pymnt:BARBL26321362509 17.41 5,29,873.23Cr CDCI CDCI
17-11-2026 17-11-2026 NEFT-BARBL26321362509-shreebalaji 2,00,000.00 3,29,873.23Cr CDCI CDCI
17-11-2026 17-11-2026 Chrgs for NEFT Pymnt:BARBL26321362519 5.61 3,29,867.62Cr CDCI CDCI
17-11-2026 17-11-2026 NEFT-BARBL26321362519-shreebalaji 68,741.00 2,61,126.62Cr CDCI CDCI
18-11-2026 18-11-2026 Chrgs for NEFT Pymnt:BARBL26322363914 17.41 2,61,109.21Cr CDCI CDCI
18-11-2026 18-11-2026 NEFT-BARBL26322363914-Chamunda sarees 1,79,630.00 81,479.21Cr CDCI CDCI
18-11-2026 18-11-2026 BY CASH 2,00,000.00 2,81,479.21Cr NIU119970 AJ560889
18-11-2026 18-11-2026 Chrgs for NEFT Pymnt:BARBL26322384191 17.41 2,81,461.80Cr CDCI CDCI
18-11-2026 18-11-2026 NEFT-BARBL26322384191-P BABA AND SONS 1,50,000.00 1,31,461.80Cr CDCI CDCI
18-11-2026 18-11-2026 Chrgs for NEFT Pymnt:BARBL26322384242 17.41 1,31,444.39Cr CDCI CDCI
18-11-2026 18-11-2026 NEFT-BARBL26322384242-P BABA AND SONS 1,25,000.00 6,444.39Cr CDCI CDCI
23-11-2026 23-11-2026 BY CASH 8,50,000.00 8,56,444.39Cr NIU119970 AJ560889
24-11-2026 24-11-2026 Chrgs for NEFT Pymnt:BARBL26328084130 17.41 8,56,426.98Cr CDCI CDCI
24-11-2026 24-11-2026 NEFT-BARBL26328084130-ramdev saree 1,50,000.00 7,06,426.98Cr CDCI CDCI
24-11-2026 24-11-2026 Chrgs for NEFT Pymnt:BARBL26328084138 17.41 7,06,409.57Cr CDCI CDCI
24-11-2026 24-11-2026 NEFT-BARBL26328084138-ramdev saree 1,09,850.00 5,96,559.57Cr CDCI CDCI
24-11-2026 24-11-2026 Chrgs for NEFT Pymnt:BARBL26328084182 17.41 5,96,542.16Cr CDCI CDCI
24-11-2026 24-11-2026 NEFT-BARBL26328084182-Krishna fashion 1,93,913.00 4,02,629.16Cr CDCI CDCI
"""

PAGE_2 = """25-11-2026 25-11-2026 Chrgs for NEFT Pymnt:BARBL26329085275 17.41 4,02,611.75Cr CDCI CDCI
25-11-2026 25-11-2026 NEFT-BARBL26329085275-Dev priya Fashion 1,50,000.00 2,52,611.75Cr CDCI CDCI
25-11-2026 25-11-2026 Chrgs for NEFT Pymnt:BARBL26329107989 17.41 2,52,594.34Cr CDCI CDCI
25-11-2026 25-11-2026 NEFT-BARBL26329107989-chamunda saree 1,87,800.00 64,794.34Cr CDCI CDCI
30-11-2026 30-11-2026 BY CASH 6,00,000.00 6,64,794.34Cr GYU120361 AJ560889
-------------------------------------------------------------------------
Order by GL. Date.
Date Limits(S.L.+TODs) Draw Power Int Rate
01-11-2026 0.00 0.00 0.0000
Page Total Credit : 0
Page Total Debit : 0
Closing Balance : 6,64,794.34
Total Credit : 25,90,000.00
Total Debit : 19,56,856.53
"""


def test_upgb_detection_account_and_balance_chain(monkeypatch) -> None:
    pages = [FakePage(PAGE_1), FakePage(PAGE_2)]
    monkeypatch.setattr(pdfplumber, "open", lambda *_args, **_kwargs: FakePdf(pages))
    monkeypatch.setattr(
        legacy_engine,
        "_detect_file_type",
        lambda *_args, **_kwargs: {"extension": ".pdf", "is_pdf": True, "is_image": False, "is_scanned": False},
    )

    assert legacy_engine.detect_bank_from_pdf("upgb.pdf") == "UPGB"
    assert legacy_engine.extract_bank_account_number("upgb.pdf") == "75128619746"

    txns, opening_balance = legacy_engine.extract_transactions("upgb.pdf", legacy_engine.BANK_CONFIGS["UPGB"])
    assert opening_balance == 31650.87
    assert len(txns) == 34
    assert round(sum(t["Deposit"] for t in txns), 2) == 2590000.00
    assert round(sum(t["Withdrawal"] for t in txns), 2) == 1956856.53
    assert txns[0] == {
        "Date": "03-11-2026",
        "Narration": "BY CASH",
        "Chq_Ref": "",
        "Withdrawal": 0.0,
        "Deposit": 440000.0,
        "Closing_Balance": 471650.87,
    }
    assert txns[-1] == {
        "Date": "30-11-2026",
        "Narration": "BY CASH",
        "Chq_Ref": "",
        "Withdrawal": 0.0,
        "Deposit": 600000.0,
        "Closing_Balance": 664794.34,
    }
