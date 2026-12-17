"""
TallyEntry Bank Statement Extraction Engine
Bank-specific parsers retained from the supplied source
"""

import os
import re
from datetime import datetime
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from pdf2image import convert_from_path
import pandas as pd

APP_DIR = Path(__file__).parent

# Lazy-loaded OCR reader
_ocr_reader = None
_tesseract_checked = False
_tesseract_available = False


def get_ocr_reader():
    global _ocr_reader
    if _ocr_reader is None:
        import easyocr
        _ocr_reader = easyocr.Reader(["en"], gpu=False, verbose=False)
    return _ocr_reader


def _is_tesseract_available():
    """Check if Tesseract OCR is installed and configure pytesseract."""
    global _tesseract_checked, _tesseract_available
    if _tesseract_checked:
        return _tesseract_available
    _tesseract_checked = True
    try:
        import pytesseract
        # Common Windows install paths
        candidates = [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        ]
        import shutil
        if shutil.which("tesseract"):
            _tesseract_available = True
        else:
            for path in candidates:
                if Path(path).exists():
                    pytesseract.pytesseract.tesseract_cmd = path
                    _tesseract_available = True
                    break
        if _tesseract_available:
            # Verify it actually runs
            pytesseract.get_tesseract_version()
    except Exception:
        _tesseract_available = False
    return _tesseract_available


_MONTH_ABBR_RE = re.compile(
    r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)$",
    re.IGNORECASE,
)
_DAY_RE = re.compile(r"^\d{1,2}$")
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")


def _merge_split_dates(blocks, y_tol=15, x_gap=80):
    """Merge Tesseract-split `DD Mon YYYY` dates back into single blocks.

    Tesseract (psm 6) tokenises word-by-word, so a date like "19 Jan 2024"
    becomes three separate blocks, sometimes at slightly different y
    (ascenders on month abbrev push the top a pixel or two lower). The
    positional parser keys on the date column to anchor rows, so it needs
    the full date as one block.

    Strategy: bucket every block by `y // y_tol`, then within each bucket
    sort by x and scan left-to-right for (day, month, year) triplets whose
    horizontal gaps are small (<= x_gap). Replace matching triplets with
    one merged block.
    """
    if not blocks:
        return blocks

    # Bucket by y-band. Use a rolling band that also catches tokens 1-2 px
    # above/below the band boundary by checking neighbour buckets.
    band_size = y_tol
    bands = {}
    for idx, b in enumerate(blocks):
        key = b["y"] // band_size
        bands.setdefault(key, []).append(idx)

    used = [False] * len(blocks)
    merged_blocks = []

    # Scan each band (plus its immediate neighbour to catch edge cases)
    for key in sorted(bands):
        # Collect candidate indices from this band and the next (so a token
        # whose y sits right at the boundary still joins its siblings)
        cand_idx = list(bands.get(key, [])) + list(bands.get(key + 1, []))
        # Dedup while preserving order
        seen = set()
        cand_idx = [i for i in cand_idx if not (i in seen or seen.add(i))]
        # Keep only blocks whose y is within y_tol of the band's midpoint
        band_mid = key * band_size + band_size / 2
        cand_idx = [i for i in cand_idx if abs(blocks[i]["y"] - band_mid) <= y_tol]
        # Sort by x
        cand_idx.sort(key=lambda i: blocks[i]["x"])

        j = 0
        while j < len(cand_idx) - 2:
            i0, i1, i2 = cand_idx[j], cand_idx[j + 1], cand_idx[j + 2]
            if used[i0] or used[i1] or used[i2]:
                j += 1
                continue
            b0, b1, b2 = blocks[i0], blocks[i1], blocks[i2]
            if (
                _DAY_RE.match(b0["text"].strip())
                and _MONTH_ABBR_RE.match(b1["text"].strip())
                and _YEAR_RE.match(b2["text"].strip())
                and b1["x"] - b0["x1"] <= x_gap
                and b2["x"] - b1["x1"] <= x_gap
                and abs(b1["y"] - b0["y"]) <= y_tol
                and abs(b2["y"] - b0["y"]) <= y_tol
            ):
                merged_text = f"{b0['text'].strip()} {b1['text'].strip()} {b2['text'].strip()}"
                merged_blocks.append({
                    "x": b0["x"],
                    "x1": b2["x1"],
                    "x_center": (b0["x"] + b2["x1"]) / 2,
                    "y": b0["y"],
                    "text": merged_text,
                    "conf": min(
                        b0.get("conf", 0), b1.get("conf", 0), b2.get("conf", 0)
                    ),
                })
                used[i0] = used[i1] = used[i2] = True
                j += 3
            else:
                j += 1

    # Emit all unused original blocks + the merged triplets
    out = [b for i, b in enumerate(blocks) if not used[i]]
    out.extend(merged_blocks)
    return out


def _ocr_page_tesseract(image_path):
    """OCR a page image using Tesseract. Returns blocks in the same shape
    as _ocr_page (EasyOCR) so downstream code is unchanged."""
    _is_tesseract_available()  # ensure tesseract_cmd is configured
    import pytesseract
    from PIL import Image
    img = Image.open(str(image_path))
    data = pytesseract.image_to_data(
        img, output_type=pytesseract.Output.DICT, config="--psm 6"
    )
    blocks = []
    n = len(data["text"])
    for i in range(n):
        txt = data["text"][i]
        if not txt or not txt.strip():
            continue
        try:
            conf = float(data["conf"][i])
        except (ValueError, TypeError):
            conf = 0.0
        if conf < 0:  # Tesseract sometimes returns -1 for layout-only entries
            continue
        x = data["left"][i]
        y = data["top"][i]
        w = data["width"][i]
        h = data["height"][i]
        x1 = x + w
        blocks.append({
            "x": x, "x1": x1, "x_center": x + w / 2,
            "y": y, "text": txt, "conf": conf,
        })
    # Post-process: merge Tesseract-split `DD Mon YYYY` dates into single blocks
    # so the positional row parser can anchor on them.
    blocks = _merge_split_dates(blocks)
    return blocks


# ── Bank Configurations ──────────────────────────────────────────────────────

BANK_CONFIGS = {
    "HDFC": {
        "label": "HDFC Bank",
        "default_ledger": "HDFC Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}/\d{2}/\d{2}$"), "%d/%m/%y"),
        ],
        "col_boundaries": [
            ("Date",       100,  280),
            ("Narration",  280, 1130),
            ("Chq_Ref",   1130, 1435),
            ("Value_Dt",  1435, 1570),
            ("Withdrawal",1570, 1880),
            ("Deposit",   1880, 2200),
            ("Closing",   2200, 2800),
        ],
        "header_y_min": 900,
        "summary_keywords": {
            "STATEMENT SUMMARY", "Opening Balance", "Dr Count",
            "Cr Count", "Generated On", "HDFC BANK LIMITED",
        },
        "header_texts": {
            "Date", "Narration", "Value Dt", "Withdrawal",
            "Deposit", "Closing", "Chq", "Amt", "Balance", "RefNo", "MRefNo",
        },
    },
    "SBI": {
        "label": "State Bank of India",
        "default_ledger": "SBI Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}/\d{2}/\d{4}$"), "%d/%m/%Y"),
            (re.compile(r"^\d{2}-\d{2}-\d{4}$"), "%d-%m-%Y"),
            (re.compile(r"^\d{1,2}\s[A-Za-z]{3}\s\d{4}$"), "%d %b %Y"),
            (re.compile(r"^\d{1,2}-[A-Za-z]{3}-\d{2}$"), "%d-%b-%y"),
        ],
        # SBI columns at 300 DPI (A4): Txn Date | Value Date | Description |
        # Ref No./Cheque No. | Branch Code | Debit | Credit | Balance
        # NOTE: "computer generated" text appears at TOP of page 2, so must
        # NOT be used as summary keyword — it would cut off all page 2 entries.
        "col_boundaries": [
            ("Date",        40,  400),   # Txn Date (widened)
            ("Narration",  400, 1100),   # Description + Value Date spill + Ref No.
            ("Chq_Ref",   1100, 1440),   # Ref No./Cheque No.
            ("Branch",    1440, 1500),   # Branch Code (ignored)
            ("Withdrawal",1500, 1810),   # Debit (widened further)
            ("Deposit",   1810, 2060),   # Credit (adjusted)
            ("Closing",   2020, 2500),   # Balance
        ],
        "header_y_min": 150,            # Page 2 has very short header
        "summary_keywords": set(),      # SBI footer appears at top of page 2 — don't use
        "header_texts": {
            "Txn Date", "Value Date", "Description", "Ref No", "Cheque",
            "No", "Branch", "Code", "Debit", "Credit", "Balance", "Txn",
        },
    },
    "INDIAN": {
        "label": "Indian Bank",
        "default_ledger": "Indian Bank",
        "date_patterns": [
            (re.compile(r"^\d{1,2}\s[A-Za-z]{3}\s\d{4}$"), "%d %b %Y"),
        ],
        # Indian Bank scans have 5 columns (no separate cheque/ref column).
        # Boundaries widened to accommodate DD Mon YYYY dates (which span
        # x ~ 285-475 across 3 Tesseract word tokens).
        "col_boundaries": [
            ("Date",       200,  500),
            ("Narration",  500, 1050),
            ("Withdrawal",1050, 1400),
            ("Deposit",   1400, 1800),
            ("Closing",   1800, 2300),
        ],
        "header_y_min": 800,
        "summary_keywords": set(),
        "header_texts": {
            "Date", "Transaction", "Details", "Debits", "Credits", "Balance",
        },
    },
    "BANDHAN": {
        "label": "Bandhan Bank",
        "default_ledger": "Bandhan Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}-[A-Za-z]{3}-\d{4}$"), "%d-%b-%Y"),
        ],
        # Column boundaries at 300 DPI based on OCR analysis
        "col_boundaries": [
            ("Date",       100,  320),   # TRANS DATE
            ("Value_Dt",   320,  540),   # VALUE DATE
            ("Chq_Ref",   540,  800),   # CHEQUE / INSTRUMENT
            ("Narration",  800, 1350),   # DESCRIPTION
            ("Withdrawal",1350, 1750),   # DEBITS
            ("Deposit",   1750, 2050),   # CREDITS
            ("Closing",   2050, 2400),   # BALANCE
        ],
        "header_y_min": 100,
        "summary_keywords": {
            "Statement Summary", "END OF STATEMENT",
            "Each depositor", "Opening Balance",
            "Total Debit Amount", "Total Credit Amount",
            "Closing Balance",
        },
        "header_texts": {
            "TRANS", "VALUE", "CHEQUE", "INSTRUMENT", "DESCRIPTION",
            "DEBITS", "CREDITS", "BALANCE", "DATE",
        },
    },
    "IDFC": {
        "label": "IDFC First Bank",
        "default_ledger": "IDFC First Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}-[A-Za-z]{3}-\d{4}$"), "%d-%b-%Y"),
        ],
        "col_boundaries": [
            ("Date",       100,  280),
            ("Narration",  280, 1130),
            ("Chq_Ref",   1130, 1435),
            ("Value_Dt",  1435, 1570),
            ("Withdrawal",1570, 1880),
            ("Deposit",   1880, 2200),
            ("Closing",   2200, 2800),
        ],
        "header_y_min": 800,
        "summary_keywords": set(),
        "header_texts": {
            "Transaction", "Date", "Value", "Particulars",
            "Cheque", "No", "Debit", "Credit", "Balance",
        },
    },
    "FEDERAL": {
        "label": "Federal Bank",
        "default_ledger": "Federal Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}-\d{2}-\d{4}$"), "%d-%m-%Y"),
        ],
        # Column boundaries calibrated at 300 DPI from actual OCR layout:
        # Date header x=125-194, Value Date x=279-430, Particulars x=693-841,
        # Tran Type x=1107-1173, Tran Id x=1230-1329, Cheque Details x=1399-1511,
        # Withdrawals x=1562-1730, Deposits x=1820-1943, Balance x=2072-2187,
        # CrDr x=2272-2355.
        "col_boundaries": [
            ("Date",        80,  270),
            ("Value_Dt",   270,  500),
            ("Narration",  500, 1080),
            ("Chq_Ref",   1080, 1540),
            ("Withdrawal",1540, 1790),
            ("Deposit",   1790, 2020),
            ("Closing",   2020, 2450),  # Includes Cr/Dr marker (balance sign)
        ],
        # Page 2+ headers at y≈403-490, data starts at y≈475.
        # Page 1 has tall account-info block (y<1000) but it contains
        # no dd-mm-yyyy strings so it's filtered by the date-regex row gate.
        "header_y_min": 395,
        "summary_keywords": {
            "THE FEDERAL BANK LTD", "CHIRWAPATTY ROAD",
            "CIN:L65191", "PLC000368",
            "End of Statement", "STATEMENT SUMMARY",
            "GRAND TOTAL", "GRANDTOTAL", "Abbreviations Used",
            "END OF STATEMENT", "Disclaimer",
            # Single-word variants (Tesseract tokenises per word)
            "GRAND", "Abbreviations",
        },
        "header_texts": {
            "Date", "Value", "Particulars", "Tran", "Type",
            "Cheque", "Details", "Withdrawals", "Deposits",
            "Balance", "CrDr", "Cr/Dr", "Tran Id",
            "Value Date", "Withidrawals", "CrIDr",
        },
    },
    "BOB": {
        "label": "Bank of Baroda",
        "default_ledger": "Bank of Baroda",
        "date_patterns": [
            (re.compile(r"^\d{2}/\d{2}/\d{4}$"), "%d/%m/%Y"),
        ],
        "col_boundaries": [
            ("Date",       100,  280),
            ("Narration",  280, 1130),
            ("Chq_Ref",   1130, 1435),
            ("Withdrawal",1435, 1700),
            ("Deposit",   1700, 2000),
            ("Closing",   2000, 2500),
        ],
        "header_y_min": 800,
        "summary_keywords": set(),
        "header_texts": {
            "TRAN", "DATE", "VALUE", "NARRATION", "CHQ", "NO",
            "WITHDRAWAL", "DEPOSIT", "BALANCE", "INR", "DR", "CR",
        },
    },
    "CANARA": {
        "label": "Canara Bank",
        "default_ledger": "Canara Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}-\d{2}-\d{4}$"), "%d-%m-%Y"),
        ],
        "col_boundaries": [
            ("Date",       100,  280),
            ("Narration",  280, 1130),
            ("Chq_Ref",   1130, 1435),
            ("Withdrawal",1435, 1700),
            ("Deposit",   1700, 2000),
            ("Closing",   2000, 2500),
        ],
        "header_y_min": 800,
        "summary_keywords": set(),
        "header_texts": {
            "Txn", "Date", "Value", "Cheque", "No", "Description",
            "Branch", "Code", "Debit", "Credit", "Balance",
        },
    },
    "INDUSIND": {
        "label": "IndusInd Bank",
        "default_ledger": "IndusInd Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}-[A-Za-z]{3}-\d{4}$"), "%d-%b-%Y"),
        ],
        "col_boundaries": [
            ("Date",       100,  280),
            ("Narration",  280, 1130),
            ("Chq_Ref",   1130, 1435),
            ("Withdrawal",1435, 1700),
            ("Deposit",   1700, 2000),
            ("Closing",   2000, 2500),
        ],
        "header_y_min": 800,
        "summary_keywords": set(),
        "header_texts": {
            "Date", "Particulars", "Chq", "Ref", "No",
            "Withdrawl", "Withdrawal", "Deposit", "Balance",
        },
    },
    "ICICI": {
        "label": "ICICI Bank",
        "default_ledger": "ICICI Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}\.\d{2}\.\d{4}$"), "%d.%m.%Y"),
        ],
        # ICICI text PDFs render at 595 pt page width. Columns are
        # positional (detected from word x0/x1):
        #   Date       : x ~  55 - 115  (DD.MM.YYYY)
        #   Cheque No  : x ~ 122 - 186
        #   Narration  : x ~ 192 - 385
        #   Withdrawal : x ~ 395 - 455  (center ~425)
        #   Deposit    : x ~ 460 - 520  (center ~490)
        #   Balance    : x ~ 525 - 575  (center ~548)
        # The col_boundaries here are only used if the PDF falls back to
        # OCR — the dedicated _extract_icici uses the 595pt coords directly.
        "col_boundaries": [
            ("Date",        50,  120),
            ("Chq_Ref",    120,  190),
            ("Narration",  190,  390),
            ("Withdrawal", 390,  460),
            ("Deposit",    460,  525),
            ("Closing",    525,  600),
        ],
        "header_y_min": 100,
        "summary_keywords": {
            "Legends for transactions",
            "Statement of Transactions",
        },
        "header_texts": {
            "Transaction", "Date", "Cheque", "Number", "Remarks",
            "Withdrawal", "Deposit", "Balance", "Amount", "(INR)",
            "S No.", "S", "No.",
        },
    },
    "AXIS": {
        "label": "Axis Bank",
        "default_ledger": "Axis Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}/\d{2}/\d{4}$"), "%d/%m/%Y"),
        ],
        "col_boundaries": [
            ("Date",       100,  280),
            ("Narration",  280, 1130),
            ("Chq_Ref",   1130, 1435),
            ("Value_Dt",  1435, 1570),
            ("Withdrawal",1570, 1880),
            ("Deposit",   1880, 2200),
            ("Closing",   2200, 2800),
        ],
        "header_y_min": 800,
        "summary_keywords": set(),
        "header_texts": {
            "Transaction", "Date", "Value", "Cheque", "Number",
            "Particulars", "Amount", "Type", "Balance", "Branch", "Name",
        },
    },
    "PNB": {
        "label": "Punjab National Bank",
        "default_ledger": "Punjab National Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}-\d{2}-\d{4}$"), "%d-%m-%Y"),
        ],
        "col_boundaries": [
            ("Date",       150,  245),
            ("Narration",  245,  610),
            ("Chq_Ref",    740,  850),
            ("Withdrawal", 850,  960),
            ("Deposit",    960, 1050),
            ("Closing",   1050, 1160),
        ],
        "header_y_min": 0,
        "summary_keywords": set(),
        "header_texts": {
            "Cheque", "No.", "Dr", "Amount", "Cr", "KIMS", "Txn",
            "Date", "Description", "Branch", "Name", "Balance", "Remarks",
        },
    },
    "UPGB": {
        "label": "Uttar Pradesh Gramin Bank",
        "default_ledger": "Uttar Pradesh Gramin Bank",
        "date_patterns": [
            (re.compile(r"^\d{2}-\d{2}-\d{4}$"), "%d-%m-%Y"),
        ],
        "col_boundaries": [
            ("Date",        0,  110),
            ("Narration", 200,  550),
            ("Withdrawal",550,  680),
            ("Deposit",   680,  800),
            ("Closing",   800,  950),
        ],
        "header_y_min": 0,
        "summary_keywords": {
            "Closing Balance", "Total Credit", "Total Debit", "Order by GL",
            "Page Total Credit", "Page Total Debit",
        },
        "header_texts": {
            "GL.", "Date", "Value", "Instrmnt", "Particulars",
            "Transaction", "Debit", "Credit", "Balance", "Entry", "Verified",
        },
    },
}


# ── PDF Parsing ──────────────────────────────────────────────────────────────


def parse_amount(val):
    """Parse a bank-statement amount cell.

    Bank amounts always have .XX (two decimal places). We first try a strict
    decimal-pattern match. If the whole input is a simple integer we accept
    that too (some banks omit ".00" in OCR). Anything else — a cell that is
    OCR noise like "considered Tp 4186404.80, 126 Comme correct eais" — is
    ONLY accepted if a clean decimal pattern is found in isolation (bounded
    by non-digit chars on both sides); otherwise return 0 to avoid
    synthesising false amounts from concatenated tokens.
    """
    if not val or not str(val).strip():
        return 0.0
    raw = str(val).strip()
    upper = raw.upper()
    # Detect DR marker — banks often glue it to amount like "1770.00DR" so
    # don't require word boundaries here.
    is_dr = bool(re.search(r"(?<![A-Z])DR(?![A-Z])", upper))

    # Detect explicit leading minus (overdraft/SOD accounts like Canara
    # SOD SyndMSE show balance as "-33,19,086.47"). Track separately so
    # we can restore the sign after the digit-only parsing passes.
    is_negative = raw.lstrip().startswith("-")

    # Strip currency prefixes
    tmp = raw.lstrip("-").strip()
    for prefix in ("INR", "Rs.", "Rs", "₹"):
        tmp = tmp.replace(prefix, "")
    # Strip CR/DR markers so they don't get picked up as part of amount.
    # Banks commonly attach them without space: "1,24,521.45CR", "1770.00DR".
    # Use negative look-around on letters only (not word-boundary \b) so we
    # still strip when CR/DR is glued to a digit.
    tmp = re.sub(r"(?<![A-Z])[CD]R(?![A-Z])", " ", tmp, flags=re.IGNORECASE)

    # OCR often misreads the decimal point as a comma in Indian bank PDFs.
    # Rule: a comma followed by EXACTLY 2 digits AT END OF NUMBER is almost
    # certainly a decimal point, not a thousand-separator. Fix "18000,00" →
    # "18000.00", "202488,79" → "202488.79" before regex matching.
    # The lookahead `(?![\d,])` prevents false matches inside Indian lakh
    # formats like "1,24,521.45" where ",24" is followed by ",521".
    tmp = re.sub(r"(\d),(\d{2})(?![\d,])", r"\1.\2", tmp)

    # Case 1: whole cell, after trim, IS a clean amount.
    clean = tmp.strip().replace(",", "").replace(" ", "")
    if re.fullmatch(r"\d+\.\d{2}", clean):
        try:
            v = float(clean)
            return -v if (is_dr or is_negative) else v
        except ValueError:
            pass
    # Also accept plain integer (rare but possible), but only if the ORIGINAL
    # cell (before space removal) was a single integer token. "1980 2004"
    # must NOT collapse to 19802004. Cap integer length to 8 digits — no
    # legitimate bank amount without decimals exceeds ~1 crore.
    no_commas = tmp.strip().replace(",", "")
    if re.fullmatch(r"\d+", no_commas) and len(no_commas) <= 8:
        try:
            v = float(no_commas)
            return -v if (is_dr or is_negative) else v
        except ValueError:
            pass

    # Case 2: cell contains noise; find the FIRST well-formed decimal
    # amount bounded by non-digit/comma chars. The bound check prevents
    # concatenating adjacent tokens like "1980 2004" into "19802004".
    matches = re.findall(r"(?:^|[^\d.,])(\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+\.\d{2})(?:$|[^\d])", " " + tmp + " ")
    if matches:
        cleaned_match = matches[0].replace(",", "")
        try:
            result = float(cleaned_match)
            return -result if (is_dr or is_negative) else result
        except ValueError:
            pass
    return 0.0


def _assign_column(x_center, col_boundaries):
    for col_name, x_min, x_max in col_boundaries:
        if x_min <= x_center <= x_max:
            return col_name
    return None


def _cluster_rows(blocks, y_tolerance=30):
    if not blocks:
        return []
    sorted_blocks = sorted(blocks, key=lambda b: b["y"])
    rows = []
    current_row = [sorted_blocks[0]]
    current_y = sorted_blocks[0]["y"]
    for block in sorted_blocks[1:]:
        if abs(block["y"] - current_y) <= y_tolerance:
            current_row.append(block)
        else:
            rows.append(current_row)
            current_row = [block]
            current_y = block["y"]
    rows.append(current_row)
    return rows


def _cluster_rows_by_date_anchor(blocks, col_boundaries, date_patterns,
                                  row_top_slack=30):
    """Cluster blocks into table rows using the Date column as anchors.

    More robust than pure y-clustering for Tesseract's word-level output,
    where a transaction's wrapped narration spans 2-3 y-positions and would
    otherwise leak into adjacent rows.

    Strategy: identify every block in the Date column whose text parses as
    a valid date. Sort those date-blocks by y to get row anchor y's. Every
    other block is assigned to the highest-y anchor whose y <= block.y +
    row_top_slack (so that amounts printed slightly above the date line on
    the same physical row are still captured).

    Blocks above the first date anchor (column headers, stray text) become
    a "pre-row" that the caller can inspect for things like an Opening
    Balance line.
    """
    if not blocks:
        return []

    date_ys = []
    for b in blocks:
        col = _assign_column(b["x_center"], col_boundaries)
        if col != "Date":
            continue
        parsed = _parse_date(b["text"].strip(), date_patterns)
        if parsed:
            date_ys.append(b["y"])
    if not date_ys:
        # No dates found — fall back to pure y-clustering
        return _cluster_rows(blocks)

    date_ys = sorted(set(date_ys))
    # Build anchor ranges: [(anchor_y, next_anchor_y), ...]
    # A block at y belongs to anchor k if
    #   anchor_k - row_top_slack <= y < anchor_{k+1} - row_top_slack
    # The first "pre-row" holds everything before anchor_0 - row_top_slack.
    anchors = [y - row_top_slack for y in date_ys]
    # Append +inf sentinel
    import math
    anchors.append(math.inf)

    rows = [[] for _ in range(len(date_ys) + 1)]  # [0]=pre-row, [1..]=actual rows
    for b in blocks:
        y = b["y"]
        if y < anchors[0]:
            rows[0].append(b)
            continue
        # Find anchor bucket
        k = 0
        for i in range(len(date_ys)):
            if anchors[i] <= y < anchors[i + 1]:
                k = i
                break
        rows[k + 1].append(b)

    return rows


def _ocr_page(image_path, reader):
    results = reader.readtext(str(image_path))
    blocks = []
    for bbox, text, conf in results:
        x0 = bbox[0][0]
        y0 = bbox[0][1]
        x1 = bbox[2][0]
        x_center = (x0 + x1) / 2
        blocks.append({"x": x0, "x1": x1, "x_center": x_center, "y": y0, "text": text, "conf": conf})
    return blocks


def _ocr_fix_date_chars(s):
    """Fix common OCR misreads in date strings.
    E.g., '1I-JUL-2025' → '11-JUL-2025', 'O8-APR-2025' → '08-APR-2025'."""
    if not s:
        return s
    result = list(s.strip())
    # In date strings, positions 0-1 should be digits (day),
    # and the year portion (last 4 chars) should be digits.
    # Fix letter/digit confusion in those positions.
    digit_map = {"O": "0", "o": "0", "I": "1", "l": "1", "S": "5",
                 "s": "5", "B": "8", "G": "6", "g": "9", "Z": "2", "z": "2"}
    letter_map = {"0": "O", "1": "I", "5": "S"}

    for i, ch in enumerate(result):
        # First 2 chars should be digits (day)
        if i < 2 and ch in digit_map:
            result[i] = digit_map[ch]
        # Last 4 chars should be digits (year) if total length suggests DD-MMM-YYYY
        elif len(result) >= 10 and i >= len(result) - 4 and ch in digit_map:
            result[i] = digit_map[ch]
        # Month chars (positions 3-5 in DD-MMM-YYYY) should be letters
        elif 3 <= i <= 5 and len(result) >= 10 and ch in letter_map:
            result[i] = letter_map[ch]

    return "".join(result)


def _recover_ocr_numeric_date(s, date_patterns):
    """Last-resort numeric date recovery for OCR-damaged DD-MM-YYYY strings.

    Attempts limited corrections:
    - Replace '.' and '/' separators with '-' ("96.10.2028" -> "96-10-2028")
    - For the day portion: if day > 31, try the common OCR confusion pairs
      (0<->9, 0<->6, 0<->8, 5<->6, 1<->4) on the FIRST digit only.
    - For the month portion: if month > 12, same treatment.
    - For the year portion: only accept 2020-2030; if out of range, try
      fixing the last digit via common confusion pairs.

    Returns DD-MM-YYYY or None.
    """
    if not s:
        return None
    norm = re.sub(r"[./\s]+", "-", s.strip().strip(" |,:;"))
    m = re.match(r"^(\d{2})-(\d{2})-(\d{4})$", norm)
    if not m:
        return None
    d, mn, y = m.groups()

    confusions = {
        "0": ["0", "9", "6", "8"],
        "9": ["9", "0"],
        "6": ["6", "0", "5"],
        "8": ["8", "0", "3", "5"],
        "5": ["5", "6", "8", "0"],
        "1": ["1", "4", "7"],
        "4": ["4", "1", "7"],
        "7": ["7", "1", "2"],
        "2": ["2", "7"],
        "3": ["3", "8"],
    }

    def first_digit_variants(pair, max_val):
        out = []
        for v in confusions.get(pair[0], [pair[0]]):
            try:
                n = int(v + pair[1])
                if 1 <= n <= max_val:
                    out.append(v + pair[1])
            except ValueError:
                continue
        return out

    day_cands = first_digit_variants(d, 31)
    mon_cands = first_digit_variants(mn, 12)

    # Year: try the raw year if in range; else try fixing last digit
    year_cands = []
    try:
        yi = int(y)
        if 2020 <= yi <= 2030:
            year_cands.append(y)
    except ValueError:
        pass
    if not year_cands:
        for v in confusions.get(y[-1], [y[-1]]):
            new_y = y[:-1] + v
            try:
                yi = int(new_y)
                if 2020 <= yi <= 2030:
                    year_cands.append(new_y)
            except ValueError:
                continue

    for d2 in day_cands:
        for m2 in mon_cands:
            for y2 in year_cands:
                candidate = f"{d2}-{m2}-{y2}"
                for pattern, fmt in date_patterns:
                    if pattern.match(candidate):
                        try:
                            dt = datetime.strptime(candidate, fmt)
                            return dt.strftime("%d-%m-%Y")
                        except ValueError:
                            continue
    return None


def _parse_date(date_str, date_patterns):
    """Try each date pattern and return DD-MM-YYYY string, or None if no match."""
    raw = date_str.strip()
    # Try original string first, then OCR-corrected version
    candidates = [raw]
    fixed = _ocr_fix_date_chars(raw)
    if fixed != raw:
        candidates.append(fixed)
    # Also try a "cleaned" version — Tesseract often attaches column-separator
    # bars like "04-04-2025 |" or adds stray leading/trailing punctuation.
    # Strip common noise chars from both ends before re-trying.
    for cand in list(candidates):
        stripped = cand.strip(" |.,:;/()[]\\")
        if stripped != cand and stripped:
            candidates.append(stripped)
            f2 = _ocr_fix_date_chars(stripped)
            if f2 != stripped:
                candidates.append(f2)

    # Also extract any substring matching DD-MM-YYYY / DD/MM/YYYY / DD.MM.YYYY
    # from the raw string, in case Tesseract prefixed/suffixed junk tokens
    # like "ee 16-05-2025" or "- 22/03/2026 |".
    for cand in list(candidates):
        m = re.search(r"\d{2}[-/.]\d{2}[-/.]\d{4}", cand)
        if m:
            sub = m.group(0)
            if sub not in candidates:
                candidates.append(sub)
                f3 = _ocr_fix_date_chars(sub)
                if f3 != sub:
                    candidates.append(f3)
            # Normalise dots/slashes to hyphens for match against hyphen-only
            # patterns like Federal Bank's "^\d{2}-\d{2}-\d{4}$".
            norm = re.sub(r"[./]", "-", sub)
            if norm not in candidates:
                candidates.append(norm)

    for candidate in candidates:
        for pattern, fmt in date_patterns:
            if pattern.match(candidate):
                try:
                    dt = datetime.strptime(candidate, fmt)
                    return dt.strftime("%d-%m-%Y")
                except ValueError:
                    continue

    # Last resort: aggressive numeric date recovery for badly OCR'd dates
    # like "96.10.2028" (should be "06-10-2025") or "44-10-2025" (should be
    # "14-10-2025"). Only applies to DD-MM-YYYY style date patterns.
    for pattern, fmt in date_patterns:
        if fmt == "%d-%m-%Y":
            recovered = _recover_ocr_numeric_date(raw, date_patterns)
            if recovered:
                return recovered
            break
    return None


def _extract_sbi(pdf_path, progress_callback=None, pdf_password=None):
    """Positional parser for State Bank of India (SBI) statements.

    SBI's text-based PDFs have a two-column date layout plus debit/credit/
    balance columns. When available, statement headings determine the column
    positions; older layouts use fallback x-positions. Generic line parsing fails
    because (a) for large "lakh-range" amounts the balance baseline shifts
    ~5 pixels off the debit/credit baseline, and (b) the CR suffix on a big
    balance can split onto a continuation line. This parser uses pdfplumber's
    .extract_words() positional data and classifies amounts by x-center so
    every Debit/Credit/Balance amount lands in the correct column.

    Fallback column x-positions (observed, A4 595pt width):
      Txn Date:   x ~ 27 - 68
      Value Date: x ~ 84 - 125
      Narration:  x ~ 143 - 360
      Debit:      x-center ~ 390 (range 365-420)
      Credit:     x-center ~ 465 (range 435-495)
      Balance:    x-center ~ 535 (range 500-570, "CR" suffix)

    Returns (transactions, opening_balance).
    """
    import pdfplumber

    AMOUNT_RE = re.compile(r"^-?[\d,]+\.\d{2}(CR|DR|Cr|Dr)?$")
    DATE_RE = re.compile(
        r"^\d{2}-\d{2}-\d{4}$|^\d{2}/\d{2}/\d{4}$"
        r"|^\d{1,2}-[A-Za-z]{3}-\d{2}$"
    )

    # Default column x-center ranges for SBI layouts without extractable headers.
    DEBIT_MIN, DEBIT_MAX = 365, 420
    CREDIT_MIN, CREDIT_MAX = 435, 495
    BALANCE_MIN = 500
    NARRATION_MAX_X = 360   # narration ends before debit column
    REF_START_X = None
    BRANCH_START_X = None
    amount_boundaries = None

    if progress_callback:
        progress_callback("Reading SBI statement (positional)...")

    open_kwargs = {}
    if pdf_password:
        open_kwargs["password"] = pdf_password

    all_transactions = []
    opening_balance = 0.0

    with pdfplumber.open(str(pdf_path), **open_kwargs) as pdf:
        total_pages = len(pdf.pages)
        for page_num, page in enumerate(pdf.pages):
            if progress_callback:
                progress_callback(f"Extracting page {page_num + 1}/{total_pages}...")

            words = page.extract_words()
            if not words:
                continue

            # Use the statement's own column headings when available. SBI
            # statements vary in page size and column placement.
            header_rows = []
            for word in words:
                label = word["text"].strip().lower().rstrip(".,:")
                if label not in {"debit", "credit", "balance", "ref/cheque",
                                 "branch"}:
                    continue
                for row in header_rows:
                    if abs(row["top"] - word["top"]) <= 4:
                        row["words"][label] = word
                        break
                else:
                    header_rows.append({
                        "top": word["top"],
                        "words": {label: word},
                    })

            for row in header_rows:
                labels = row["words"]
                if {"debit", "credit", "balance"}.issubset(labels):
                    debit_center = (
                        labels["debit"]["x0"] + labels["debit"]["x1"]
                    ) / 2
                    credit_center = (
                        labels["credit"]["x0"] + labels["credit"]["x1"]
                    ) / 2
                    balance_center = (
                        labels["balance"]["x0"] + labels["balance"]["x1"]
                    ) / 2
                    amount_boundaries = (
                        (debit_center + credit_center) / 2,
                        (credit_center + balance_center) / 2,
                    )
                    if "ref/cheque" in labels:
                        REF_START_X = labels["ref/cheque"]["x0"]
                    if "branch" in labels:
                        BRANCH_START_X = labels["branch"]["x0"]
                    break

            # --- (A) Find opening balance from "BROUGHT FORWARD" row -------
            if opening_balance == 0.0:
                # Group nearby words by y-band of ±3
                bf_ys = set()
                for w in words:
                    if w["text"].upper() in ("BROUGHT", "B/F", "BALANCE"):
                        bf_ys.add(round(w["top"], 0))
                for by in bf_ys:
                    row_words = [w for w in words if abs(w["top"] - by) <= 4]
                    text_join = " ".join(w["text"] for w in row_words).upper()
                    if ("BROUGHT" in text_join and "FORWARD" in text_join) or \
                       "B/F" in text_join:
                        # Find balance-column amount
                        for w in row_words:
                            x_center = (w["x0"] + w["x1"]) / 2
                            if (AMOUNT_RE.match(w["text"]) and
                                x_center >= BALANCE_MIN):
                                opening_balance = parse_amount(w["text"])
                                break
                        if opening_balance != 0.0:
                            break

            # Some digital SBI statements state the opening balance explicitly
            # instead of using a "BROUGHT FORWARD" row.
            if opening_balance == 0.0:
                opening_rows = {}
                for word in words:
                    opening_rows.setdefault(round(word["top"] / 5), []).append(word)
                for row_words in opening_rows.values():
                    row_text = " ".join(w["text"] for w in row_words).upper()
                    if "OPENING" not in row_text or "BALANCE" not in row_text:
                        continue
                    amounts = [
                        w for w in row_words
                        if AMOUNT_RE.match(w["text"])
                        and (w["x0"] + w["x1"]) / 2 < 250
                    ]
                    if amounts:
                        opening_balance = parse_amount(amounts[-1]["text"])
                        break

            # --- (B) Locate rows that start with a Txn Date token ---------
            date_rows = []  # list of (y, date_str)
            for w in words:
                if (DATE_RE.match(w["text"]) and
                    20 <= w["x0"] <= 75):
                    date_rows.append((w["top"], w["text"]))
            if not date_rows:
                continue
            date_rows.sort(key=lambda t: t[0])

            # --- (C) For each date row, gather amounts/narration in y-band
            for row_idx, (row_y, date_str) in enumerate(date_rows):
                prev_y = date_rows[row_idx - 1][0] if row_idx > 0 else row_y - 10
                next_y = (date_rows[row_idx + 1][0]
                          if row_idx + 1 < len(date_rows) else row_y + 30)
                y_lo = (prev_y + row_y) / 2
                y_hi = (row_y + next_y) / 2

                row_words = [w for w in words
                             if y_lo <= w["top"] <= y_hi]
                row_words.sort(key=lambda w: (w["top"], w["x0"]))

                withdrawal = 0.0
                deposit = 0.0
                closing = 0.0
                narration_parts = []

                for w in row_words:
                    text = w["text"]
                    x_center = (w["x0"] + w["x1"]) / 2

                    if DATE_RE.match(text):
                        continue

                    if AMOUNT_RE.match(text):
                        val = parse_amount(text)
                        if amount_boundaries and x_center < amount_boundaries[0]:
                            withdrawal = abs(val)
                        elif amount_boundaries and x_center < amount_boundaries[1]:
                            deposit = abs(val)
                        elif amount_boundaries:
                            closing = val
                        elif DEBIT_MIN <= x_center <= DEBIT_MAX:
                            withdrawal = abs(val)
                        elif CREDIT_MIN <= x_center <= CREDIT_MAX:
                            deposit = abs(val)
                        elif x_center >= BALANCE_MIN:
                            closing = val  # parse_amount handles CR/DR sign
                        continue

                    # Bare CR/DR suffix detached from its amount → ignore.
                    if text.upper() in ("CR", "DR"):
                        continue

                    # Narration text: only accept tokens in the narration area.
                    narration_end = REF_START_X or NARRATION_MAX_X
                    if w["x0"] < narration_end:
                        narration_parts.append(text)

                cheque_reference = ""
                if REF_START_X is not None:
                    ref_end = BRANCH_START_X or (REF_START_X + 80)
                    cheque_reference = " ".join(
                        w["text"] for w in row_words
                        if REF_START_X <= w["x0"] < ref_end
                        and not AMOUNT_RE.match(w["text"])
                    ).strip()

                # Skip rows that have no movement (shouldn't happen, but guard)
                if withdrawal == 0 and deposit == 0 and closing == 0:
                    continue

                narration = re.sub(r"\s+", " ", " ".join(narration_parts)).strip()

                # Skip rows that are actually the Closing Balance marker line.
                if (withdrawal == 0 and deposit == 0 and
                    "CLOSING" in narration.upper() and
                    "BALANCE" in narration.upper()):
                    continue

                # Parse date into DD-MM-YYYY
                try:
                    if "-" in date_str and re.search(r"[A-Za-z]", date_str):
                        dt = datetime.strptime(date_str, "%d-%b-%y")
                    elif "/" in date_str:
                        dt = datetime.strptime(date_str, "%d/%m/%Y")
                    else:
                        dt = datetime.strptime(date_str, "%d-%m-%Y")
                    formatted_date = dt.strftime("%d-%m-%Y")
                except ValueError:
                    formatted_date = date_str

                all_transactions.append({
                    "Date": formatted_date,
                    "Narration": narration,
                    "Chq_Ref": cheque_reference,
                    "Withdrawal": withdrawal,
                    "Deposit": deposit,
                    "Closing_Balance": closing,
                })

    # If OB still not found, back-calculate from first transaction's balance.
    if opening_balance == 0.0 and all_transactions:
        first = all_transactions[0]
        opening_balance = (first["Closing_Balance"]
                           - first["Deposit"] + first["Withdrawal"])

    return all_transactions, opening_balance


def _extract_canara(pdf_path, progress_callback=None, pdf_password=None):
    """Parse Canara statement tables using header positions when available.

    Canara PDFs use multiple layouts; narrations may wrap across lines and
    overdraft/SOD balances may be negative. Older layouts retain fixed-position
    fallbacks for debit, credit, and balance columns.
    """
    import pdfplumber

    AMOUNT_RE = re.compile(r"^-?[\d,]+\.\d{2}$")
    DATE_RE = re.compile(r"^\d{2}-\d{2}-\d{4}$")

    # Fallback positions for older Canara statements without readable headers.
    DEBIT_MIN, DEBIT_MAX = 490, 545
    CREDIT_MIN, CREDIT_MAX = 565, 620
    BALANCE_MIN, BALANCE_MAX = 625, 710
    NARRATION_MIN_X, NARRATION_MAX_X = 250, 460
    HEADER_ALIASES = {
        "date": "date",
        "debit": "debit",
        "debits": "debit",
        "debitdr": "debit",
        "withdrawal": "debit",
        "withdrawals": "debit",
        "withdrawaldr": "debit",
        "credit": "credit",
        "credits": "credit",
        "creditcr": "credit",
        "deposit": "credit",
        "deposits": "credit",
        "depositcr": "credit",
        "balance": "balance",
        "balanceinr": "balance",
        "particulars": "narration",
        "description": "narration",
        "narration": "narration",
    }

    if progress_callback:
        progress_callback("Reading Canara Bank statement (positional)...")

    open_kwargs = {}
    if pdf_password:
        open_kwargs["password"] = pdf_password

    all_transactions = []
    opening_balance = 0.0
    ob_found = False

    with pdfplumber.open(str(pdf_path), **open_kwargs) as pdf:
        total_pages = len(pdf.pages)
        for page_num, page in enumerate(pdf.pages):
            if progress_callback and (page_num % 10 == 0 or page_num == total_pages - 1):
                progress_callback(
                    f"Extracting page {page_num + 1}/{total_pages}...")

            words = page.extract_words()
            if not words:
                continue

            amount_columns = None
            date_x_min, date_x_max = 15, 65
            narration_min_x, narration_max_x = NARRATION_MIN_X, NARRATION_MAX_X
            header_rows = []
            for word in words:
                label = HEADER_ALIASES.get(
                    re.sub(r"[^a-z]+", "", word["text"].lower())
                )
                if not label:
                    continue
                for row in header_rows:
                    if abs(row["top"] - word["top"]) <= 4:
                        if label not in row["words"] or (
                            label == "date"
                            and word["x0"] < row["words"][label]["x0"]
                        ):
                            row["words"][label] = word
                        break
                else:
                    header_rows.append({
                        "top": word["top"],
                        "words": {label: word},
                    })

            for row in header_rows:
                labels = row["words"]
                if not {"date", "debit", "credit", "balance"}.issubset(labels):
                    continue
                amount_columns = {
                    name: (labels[name]["x0"] + labels[name]["x1"]) / 2
                    for name in ("debit", "credit", "balance")
                }
                date_x_min = max(0, labels["date"]["x0"] - 25)
                date_x_max = labels["date"]["x1"] + 25
                if "narration" in labels:
                    narration_min_x = max(0, labels["narration"]["x0"] - 65)
                    narration_max_x = min(
                        labels[name]["x0"] for name in ("debit", "credit", "balance")
                    ) - 5
                break

            # --- (A) Opening balance — only on page 1 -------------------
            if not ob_found and page_num == 0:
                for w in words:
                    if w["text"].upper() == "OPENING":
                        y = w["top"]
                        row = [ww for ww in words if abs(ww["top"] - y) <= 3]
                        text_join = " ".join(ww["text"] for ww in row).upper()
                        if "BALANCE" in text_join:
                            for ww in row:
                                if AMOUNT_RE.match(ww["text"]):
                                    opening_balance = parse_amount(ww["text"])
                                    ob_found = True
                                    break
                        if ob_found:
                            break

            # --- (B) Identify transaction rows by date in leftmost column
            date_rows = []  # (y, date_str)
            for w in words:
                if (DATE_RE.match(w["text"]) and
                    date_x_min <= w["x0"] <= date_x_max):
                    date_rows.append((w["top"], w["text"]))
            if not date_rows:
                continue
            date_rows.sort(key=lambda t: t[0])

            # --- (C) Process each date row --------------------------------
            for row_idx, (row_y, date_str) in enumerate(date_rows):
                prev_y = (date_rows[row_idx - 1][0]
                          if row_idx > 0 else row_y - 30)
                next_y = (date_rows[row_idx + 1][0]
                          if row_idx + 1 < len(date_rows) else row_y + 80)

                # Row occupies: from midpoint-above-row up to midpoint-below.
                # Canara narrations can span 4-5 continuation lines, so we
                # let y_hi extend all the way to just before the next date.
                y_lo = max(row_y - 8, (prev_y + row_y) / 2 + 0.5)
                y_hi = (row_y + next_y) / 2 - 0.5

                row_words = [w for w in words
                             if y_lo <= w["top"] <= y_hi]
                row_words.sort(key=lambda w: (w["top"], w["x0"]))

                withdrawal = 0.0
                deposit = 0.0
                closing = 0.0
                chq_ref = ""
                narration_parts = []
                value_date = ""

                for w in row_words:
                    text = w["text"]
                    x_center = (w["x0"] + w["x1"]) / 2

                    # Skip the Txn Date token and its Time token
                    if DATE_RE.match(text) and date_x_min <= w["x0"] <= date_x_max:
                        continue
                    # Skip the time token right after date (HH:MM:SS)
                    if re.match(r"^\d{2}:\d{2}(:\d{2})?$", text):
                        continue

                    if AMOUNT_RE.match(text):
                        val = parse_amount(text)
                        if amount_columns:
                            nearest = min(
                                amount_columns,
                                key=lambda name: abs(x_center - amount_columns[name]),
                            )
                            min_gap = min(
                                abs(amount_columns[left] - amount_columns[right])
                                for left, right in (
                                    ("debit", "credit"),
                                    ("debit", "balance"),
                                    ("credit", "balance"),
                                )
                            )
                            if abs(x_center - amount_columns[nearest]) > min_gap / 2 + 2:
                                continue
                            if nearest == "debit":
                                withdrawal = abs(val)
                            elif nearest == "credit":
                                deposit = abs(val)
                            else:
                                closing = val   # may be negative (SOD account)
                        elif DEBIT_MIN <= x_center <= DEBIT_MAX:
                            withdrawal = abs(val)
                        elif CREDIT_MIN <= x_center <= CREDIT_MAX:
                            deposit = abs(val)
                        elif BALANCE_MIN <= x_center <= BALANCE_MAX:
                            closing = val
                        continue

                    # Cheque number — 12-digit numeric block in cheque column
                    if (w["x0"] >= 160 and w["x1"] <= 230 and
                        text.isdigit() and len(text) >= 8):
                        if text != "000000000000":
                            chq_ref = text
                        continue

                    # Narration: text tokens within description column
                    if narration_min_x <= w["x0"] <= narration_max_x:
                        narration_parts.append(text)

                # Skip rows with no debit, no credit and no balance
                if withdrawal == 0 and deposit == 0 and closing == 0:
                    continue
                # Skip rows with only balance but no movement (defensive)
                if withdrawal == 0 and deposit == 0:
                    continue

                # Parse date DD-MM-YYYY
                try:
                    dt = datetime.strptime(date_str, "%d-%m-%Y")
                    formatted_date = dt.strftime("%d-%m-%Y")
                except ValueError:
                    formatted_date = date_str

                narration = re.sub(r"\s+", " ",
                                   " ".join(narration_parts)).strip()

                all_transactions.append({
                    "Date": formatted_date,
                    "Narration": narration,
                    "Chq_Ref": chq_ref,
                    "Withdrawal": withdrawal,
                    "Deposit": deposit,
                    "Closing_Balance": closing,
                })

    # Back-calc OB if we never found the label
    if not ob_found and all_transactions:
        first = all_transactions[0]
        opening_balance = (first["Closing_Balance"]
                           - first["Deposit"] + first["Withdrawal"])

    return all_transactions, opening_balance


def _extract_pnb(pdf_path, progress_callback=None, pdf_password=None):
    """Extract text-based Punjab National Bank statement tables by position."""
    import pdfplumber

    date_re = re.compile(r"^\d{2}-\d{2}-\d{4}$")
    amount_re = re.compile(r"^-?[\d,]+\.\d{2}$")
    if progress_callback:
        progress_callback("Reading Punjab National Bank statement (positional)...")

    open_kwargs = {"password": pdf_password} if pdf_password else {}
    statement_rows = []

    with pdfplumber.open(str(pdf_path), **open_kwargs) as pdf:
        for page_num, page in enumerate(pdf.pages):
            if progress_callback:
                progress_callback(f"Extracting page {page_num + 1}/{len(pdf.pages)}...")

            words = page.extract_words()
            date_words = []
            for word in words:
                if not date_re.fullmatch(word["text"]):
                    continue
                if not 150 <= word["x0"] <= 245:
                    continue
                try:
                    datetime.strptime(word["text"], "%d-%m-%Y")
                except ValueError:
                    continue
                date_words.append(word)

            date_words.sort(key=lambda word: word["top"])
            for row_index, date_word in enumerate(date_words):
                row_y = date_word["top"]
                previous_y = date_words[row_index - 1]["top"] if row_index else row_y - 44
                next_y = (
                    date_words[row_index + 1]["top"]
                    if row_index + 1 < len(date_words)
                    else row_y + 44
                )
                y_min = (previous_y + row_y) / 2
                y_max = (row_y + next_y) / 2
                row_words = [
                    word for word in words if y_min <= word["top"] < y_max
                ]

                debit = credit = balance = 0.0
                cheque_ref = ""
                narration_parts = []
                balance_side = ""
                for word in row_words:
                    text = word["text"].strip()
                    center_x = (word["x0"] + word["x1"]) / 2
                    if amount_re.fullmatch(text):
                        amount = parse_amount(text)
                        if 850 <= center_x < 960:
                            debit = abs(amount)
                        elif 960 <= center_x < 1050:
                            credit = abs(amount)
                        elif 1050 <= center_x < 1160:
                            balance = amount
                        continue
                    if 740 <= center_x < 850 and text not in {"-", "—"}:
                        cheque_ref = text
                    elif center_x >= 1120 and text.rstrip(".").upper() in {"DR", "CR"}:
                        balance_side = text.rstrip(".").upper()
                    elif 245 <= word["x0"] < 610:
                        narration_parts.append((word["top"], word["x0"], text))

                if debit == 0 and credit == 0:
                    continue

                date_value = datetime.strptime(
                    date_word["text"], "%d-%m-%Y"
                ).strftime("%d-%m-%Y")
                narration = " ".join(
                    text for _, _, text in sorted(narration_parts)
                ).strip()
                statement_rows.append({
                    "Date": date_value,
                    "Narration": narration,
                    "Chq_Ref": cheque_ref,
                    "Withdrawal": debit,
                    "Deposit": credit,
                    "Closing_Balance": balance,
                    "_Balance_Side": balance_side,
                })

    # PNB prints the newest transactions first, including within a date.
    transactions = list(reversed(statement_rows))
    opening_balance = 0.0
    if transactions:
        debit_balance_rows = sum(
            row["_Balance_Side"] == "DR" for row in transactions
        )
        credit_balance_rows = sum(
            row["_Balance_Side"] == "CR" for row in transactions
        )
        if debit_balance_rows > credit_balance_rows:
            # A Dr running balance (as on a cash-credit account) increases
            # when the statement's Dr amount is drawn, opposite a normal bank
            # balance. Normalize movements to the import ledger convention.
            for transaction in transactions:
                transaction["Withdrawal"], transaction["Deposit"] = (
                    transaction["Deposit"],
                    transaction["Withdrawal"],
                )

        first = transactions[0]
        opening_balance = (
            first["Closing_Balance"] - first["Deposit"] + first["Withdrawal"]
        )
        for transaction in transactions:
            transaction.pop("_Balance_Side", None)

    if progress_callback:
        progress_callback(f"Punjab National Bank parser found {len(transactions)} transactions.")
    return transactions, opening_balance


def _extract_icici(pdf_path, progress_callback=None, pdf_password=None):
    """Dedicated parser for ICICI Bank text PDFs.

    ICICI layout (per page, at 595 pt page width):

        ┌───┬──────────┬─────────┬─────────────────┬──────┬─────┬──────┐
        │ S │   Date   │  Chq    │    Narration    │ Wdr  │ Dep │ Bal  │
        ├───┼──────────┼─────────┼─────────────────┼──────┼─────┼──────┤
        │ 1 │01.04.2025│         │ UPI/foo/bar/    │2000. │     │203k  │
        │   │          │         │ continued-line  │      │     │      │
        └───┴──────────┴─────────┴─────────────────┴──────┴─────┴──────┘

    A single transaction "row" spans multiple y-lines: the narration wraps
    both ABOVE and BELOW the main line that carries the Date + amounts +
    balance. We therefore anchor each txn on the Date word (uniquely
    identifiable by column x-position and DD.MM.YYYY format), then
    vertically slice from the midpoint to the prior anchor to the midpoint
    to the next anchor.

    Direction (W vs D) comes directly from the x-position of the amount,
    so no balance-chain reconciliation is required.

    Opening balance is derived from the first transaction:
        OB = first.Closing_Balance + first.Withdrawal - first.Deposit
    (ICICI statements do not carry an explicit Statement Summary.)
    """
    import pdfplumber

    DATE_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")
    AMT_RE = re.compile(r"^-?[\d,]+\.\d{2}$")
    DATE_PATTERNS = BANK_CONFIGS["ICICI"]["date_patterns"]

    # Column x-ranges at 595 pt page width. If a statement uses a larger
    # page size (rare — we haven't seen one), we rescale linearly.
    REF_PAGE_WIDTH = 595.0
    COLS = {
        "Date_lo": 55.0, "Date_hi": 115.0,
        "Chq_lo": 115.0, "Chq_hi": 190.0,
        "Narr_lo": 190.0, "Narr_hi": 385.0,
        "Wd_lo": 390.0, "Wd_hi": 460.0,
        "Dep_lo": 460.0, "Dep_hi": 525.0,
        "Bal_lo": 525.0, "Bal_hi": 600.0,
    }

    open_kwargs = {"password": pdf_password} if pdf_password else {}
    pdf = pdfplumber.open(str(pdf_path), **open_kwargs)
    all_transactions = []
    try:
        total_pages = len(pdf.pages)
        for page_num, page in enumerate(pdf.pages):
            if progress_callback:
                progress_callback(
                    f"ICICI: page {page_num + 1}/{total_pages}")
            words = page.extract_words(
                use_text_flow=False, keep_blank_chars=False)
            if not words:
                continue

            # Rescale column x-ranges if the page width differs.
            scale = page.width / REF_PAGE_WIDTH if page.width else 1.0
            cols = {k: v * scale for k, v in COLS.items()}

            # Find txn main-row anchors = Date words in the Date column.
            date_anchors = []
            for w in words:
                xc = (w["x0"] + w["x1"]) / 2
                if cols["Date_lo"] < xc < cols["Date_hi"] and \
                        DATE_RE.match(w["text"]):
                    fmt = _parse_date(w["text"], DATE_PATTERNS)
                    if fmt:
                        date_anchors.append({
                            "top": w["top"], "x": w["x0"],
                            "text": w["text"], "formatted": fmt,
                        })
            if not date_anchors:
                continue
            date_anchors.sort(key=lambda a: a["top"])

            # Row y-band per anchor. Between adjacent anchors we split at
            # the midpoint — narration length scales with spacing, so the
            # midpoint tracks the real row break. For the first anchor on
            # a page we only allow 10 pt above the date line to avoid
            # picking up a repeated header row like "Transaction Remarks".
            # Header words that still slip through are filtered below.
            HEADER_WORDS = {
                "Transaction", "Withdrawal", "Deposit", "Balance",
                "Remarks", "Amount", "(INR)", "Cheque", "Number",
                "S", "No.", "Date",
            }

            for i, anchor in enumerate(date_anchors):
                y_main = anchor["top"]
                # Each row's band: [this_anchor - 10, next_anchor - 10).
                # Narration wraps up to 25 pt below the main line AND ~5 pt
                # above the next line. Setting the boundary at
                # next_anchor - 10 keeps the current row's below-wraps
                # (which stop at next_anchor - 15) in this row, and
                # assigns the next row's above-wrap (at next_anchor - 5)
                # to the next row. Crucially, adjacent bands meet exactly
                # — no overlap, no gap.
                y_start = y_main - 10
                if i + 1 < len(date_anchors):
                    y_end = date_anchors[i + 1]["top"] - 10
                else:
                    y_end = y_main + 40

                row_words = [w for w in words
                             if y_start <= w["top"] < y_end]

                # Main-line words (same top ± 3 pt as the date anchor).
                main_words = [w for w in row_words
                              if abs(w["top"] - y_main) <= 3]

                withdrawal = 0.0
                deposit = 0.0
                balance = 0.0
                chq_parts = []
                for w in main_words:
                    xc = (w["x0"] + w["x1"]) / 2
                    t = w["text"]
                    if cols["Chq_lo"] <= xc < cols["Chq_hi"]:
                        chq_parts.append(t)
                        continue
                    if not AMT_RE.match(t):
                        continue
                    val = parse_amount(t)
                    if cols["Wd_lo"] <= xc < cols["Wd_hi"]:
                        withdrawal = val
                    elif cols["Dep_lo"] <= xc < cols["Dep_hi"]:
                        deposit = val
                    elif xc >= cols["Bal_lo"]:
                        balance = val

                # Narration = all words in the Narration column across the
                # entire row y-band (including wrapped lines above/below
                # the main row). Strip header words that pages occasionally
                # repeat inside the data zone.
                narr_words = [w for w in row_words
                              if cols["Narr_lo"] <= (w["x0"] + w["x1"]) / 2
                              < cols["Narr_hi"]
                              and w["text"] not in HEADER_WORDS]
                narr_words.sort(key=lambda w: (w["top"], w["x0"]))
                narration = " ".join(w["text"] for w in narr_words)

                # Skip if no amount at all AND no balance (probably noise).
                if withdrawal == 0 and deposit == 0 and balance == 0:
                    continue

                all_transactions.append({
                    "Date": anchor["formatted"],
                    "Narration": narration.strip(),
                    "Chq_Ref": " ".join(chq_parts).strip(),
                    "Withdrawal": withdrawal,
                    "Deposit": deposit,
                    "Closing_Balance": balance,
                })
    finally:
        pdf.close()

    # Opening balance derived from the first transaction.
    opening_balance = 0.0
    if all_transactions:
        first = all_transactions[0]
        opening_balance = (first["Closing_Balance"]
                           + first["Withdrawal"]
                           - first["Deposit"])

    return all_transactions, opening_balance


def _extract_bob(pdf_path, progress_callback=None, pdf_password=None):
    """Specialized parser for Bank of Baroda statements.
    BOB has a unique format where:
    - Line 1: TRAN_DATE  NARRATION  [WITHDRAWAL]  [DEPOSIT]  BALANCE_Cr/Dr
    - Line 2: VALUE_DATE  [AMOUNT_if_not_on_line1]
    - Line 3+: Narration continuation
    Balance always has 'Cr' or 'Dr' suffix. Transactions are in reverse order.
    """
    import pdfplumber

    AMOUNT_RE = re.compile(r"[\d,]+\.\d{2}")
    BALANCE_RE = re.compile(r"([\d,]+\.\d{2})(Cr|Dr)", re.IGNORECASE)
    DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")

    if progress_callback:
        progress_callback("Reading Bank of Baroda statement...")

    open_kwargs = {}
    if pdf_password:
        open_kwargs["password"] = pdf_password

    all_transactions = []
    current_txn = None

    with pdfplumber.open(str(pdf_path), **open_kwargs) as pdf:
        for page_num, page in enumerate(pdf.pages):
            if progress_callback:
                progress_callback(f"Extracting page {page_num + 1}/{len(pdf.pages)}...")
            text = page.extract_text()
            if not text:
                continue

            lines = text.split("\n")
            for line in lines:
                line = line.strip()
                if not line:
                    continue

                # Skip header/footer lines
                line_upper = line.upper()
                if any(kw in line_upper for kw in [
                    "TRAN DATE", "WITHDRAWAL(DR)", "DEPOSIT(CR)", "BALANCE(INR)",
                    "MAIN ACCOUNT", "JOINT ACCOUNT", "CUSTOMER ID", "BRANCH NAME",
                    "IFSC CODE", "ACCOUNT STATEMENT", "STATEMENT OF TRANS",
                    "CONTACT-US", "COMPUTER-GENERATED", "MAYUR AGARWAL",
                    "SAVINGS ACCOUNT", "MICR CODE", "NOMINEE REG",
                    "STATEMENT PERIOD", "PAGE ", "ADDRESS",
                ]):
                    continue

                words = line.split()
                if not words:
                    continue

                # Check if line starts with a date
                first_word = words[0]
                has_date = DATE_RE.match(first_word)

                # Check if line has a balance (amount with Cr/Dr suffix)
                balance_match = BALANCE_RE.search(line)

                if has_date and balance_match:
                    # This is a MAIN transaction line
                    # Save previous transaction
                    if current_txn:
                        all_transactions.append(current_txn)

                    # Parse date
                    try:
                        dt = datetime.strptime(first_word, "%d/%m/%Y")
                        formatted_date = dt.strftime("%d-%m-%Y")
                    except ValueError:
                        formatted_date = first_word

                    # Extract balance
                    bal_value = parse_amount(balance_match.group(1))
                    bal_suffix = balance_match.group(2).upper()

                    # Extract narration (everything between date and amounts)
                    # Remove the date, balance, and any amounts from the line
                    narration_text = line
                    narration_text = narration_text.replace(first_word, "", 1).strip()
                    narration_text = narration_text.replace(balance_match.group(0), "").strip()

                    # Find all plain amounts (no Cr/Dr suffix)
                    # These are the actual withdrawal/deposit amounts
                    remaining = narration_text
                    amounts = []
                    for m in AMOUNT_RE.finditer(remaining):
                        amt_str = m.group()
                        # Make sure this isn't part of the balance we already extracted
                        if amt_str not in balance_match.group(0):
                            amounts.append(parse_amount(amt_str))
                            narration_text = narration_text.replace(amt_str, "", 1).strip()

                    # Clean narration
                    narration_text = re.sub(r"\s+", " ", narration_text).strip()

                    # Determine withdrawal vs deposit from context
                    withdrawal = 0.0
                    deposit = 0.0
                    if amounts:
                        amt = amounts[0]
                        # We'll fix direction later using balance chain
                        deposit = amt  # Default to deposit, balance fix will correct

                    current_txn = {
                        "Date": formatted_date,
                        "Narration": narration_text,
                        "Chq_Ref": "",
                        "Withdrawal": withdrawal,
                        "Deposit": deposit,
                        "Closing_Balance": bal_value,
                    }

                elif has_date and current_txn:
                    # Value date line — may have an amount
                    line_amounts = [parse_amount(m) for m in AMOUNT_RE.findall(line)]
                    if line_amounts and current_txn["Withdrawal"] == 0 and current_txn["Deposit"] == 0:
                        # This amount belongs to the current transaction
                        current_txn["Deposit"] = line_amounts[0]  # Will be fixed by balance chain

                elif current_txn:
                    # Narration continuation line
                    # Check for amounts on this line too
                    line_amounts = [parse_amount(m) for m in AMOUNT_RE.findall(line)]
                    if line_amounts and current_txn["Withdrawal"] == 0 and current_txn["Deposit"] == 0:
                        current_txn["Deposit"] = line_amounts[0]
                        # Remove amount from narration
                        for m in AMOUNT_RE.finditer(line):
                            line = line.replace(m.group(), "", 1)
                    clean_text = line.strip()
                    if clean_text and not DATE_RE.match(clean_text):
                        current_txn["Narration"] += " " + clean_text

    if current_txn:
        all_transactions.append(current_txn)

    # Transactions are in reverse chronological order — reverse them
    all_transactions.reverse()

    # Fix withdrawal/deposit direction using balance chain
    # In BOB, all amounts were defaulted to "deposit". Use the balance
    # progression to determine the correct direction.

    # First: fix the FIRST transaction using narration + balance logic
    if all_transactions:
        first = all_transactions[0]
        amount = first["Withdrawal"] or first["Deposit"]
        if amount > 0:
            narr_upper = first["Narration"].upper()
            # Check narration for clear debit/credit keywords
            is_credit = any(kw in narr_upper for kw in [
                "NEFT CR", "RTGS CR", "INT.PD", "INTEREST", "DEPOSIT",
                "CREDIT", "SALARY", "REFUND",
            ])
            is_debit = any(kw in narr_upper for kw in [
                "UPI/", "NEFT-", "ATW ", "POS ", "CHQ ", "DEBIT",
                "WITHDRAWAL", "TRANSFER",
            ])
            if is_debit and not is_credit:
                first["Withdrawal"] = amount
                first["Deposit"] = 0
            elif is_credit and not is_debit:
                first["Deposit"] = amount
                first["Withdrawal"] = 0
            elif first["Closing_Balance"] < amount:
                # Balance is less than amount → must be withdrawal
                first["Withdrawal"] = amount
                first["Deposit"] = 0

    # Then fix remaining transactions using balance chain
    for i in range(1, len(all_transactions)):
        txn = all_transactions[i]
        prev_bal = all_transactions[i - 1]["Closing_Balance"]
        curr_bal = txn["Closing_Balance"]
        amount = txn["Withdrawal"] or txn["Deposit"]

        if amount > 0:
            diff = curr_bal - prev_bal
            if diff < 0:
                txn["Withdrawal"] = amount
                txn["Deposit"] = 0
            else:
                txn["Deposit"] = amount
                txn["Withdrawal"] = 0

    # Calculate opening balance from first transaction
    opening_balance = 0.0
    if all_transactions:
        first = all_transactions[0]
        if first["Deposit"] > 0:
            opening_balance = first["Closing_Balance"] - first["Deposit"]
        else:
            opening_balance = first["Closing_Balance"] + first["Withdrawal"]

    return all_transactions, opening_balance


def _extract_upgb(pdf_path, progress_callback=None, pdf_password=None):
    """Specialized parser for Uttar Pradesh Gramin Bank (Finacle REP31 Customer Account Ledger Report)."""
    import pdfplumber

    row_re = re.compile(
        r"^\s*(?P<gl_date>\d{2}-\d{2}-\d{4})\s+(?P<val_date>\d{2}-\d{2}-\d{4})\s+"
        r"(?P<rest>.+?)\s+(?P<amount>[\d,]+\.\d{2})\s+"
        r"(?P<balance>[\d,]+\.\d{2})(?P<bal_side>Cr|Dr)(?:\s+[A-Za-z0-9]+){0,3}\s*$",
        re.IGNORECASE,
    )
    ob_re = re.compile(r"\bOpening\s+Balance\s*:\s*([\d,]+\.\d{2})\s*(Cr|Dr)?", re.IGNORECASE)
    skip_re = re.compile(
        r"^(?:-+|Order\s+by\s+GL|GL\.\s+Value|Date\s+Date|Date\s+Limits|"
        r"Customer\s+Account|Service\s+OutLet|Account\s+No|Gl\s+Sub\s+Head|"
        r"Opening\s+Balance|B/F\s+Balance|Peg\s+Review|Page\s+Total|"
        r"Closing\s+Balance|Total\s+Credit|Total\s+Debit|Signature|"
        r"Transaction\s+Details|https?://|\*+)",
        re.IGNORECASE,
    )

    if progress_callback:
        progress_callback("Reading Uttar Pradesh Gramin Bank statement...")

    open_kwargs = {"password": pdf_password} if pdf_password else {}
    raw_rows = []
    opening_balance = None

    with pdfplumber.open(str(pdf_path), **open_kwargs) as pdf:
        for page_num, page in enumerate(pdf.pages):
            if progress_callback:
                progress_callback(f"Extracting page {page_num + 1}/{len(pdf.pages)}...")
            text = page.extract_text() or ""
            if not text.strip():
                continue
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                if opening_balance is None:
                    ob_match = ob_re.search(line)
                    if ob_match:
                        ob_val = parse_amount(ob_match.group(1))
                        opening_balance = -ob_val if (ob_match.group(2) or "").upper() == "DR" else ob_val
                        continue
                m = row_re.match(line)
                if m:
                    rest = m.group("rest").strip()
                    chq_ref = ""
                    inst_match = re.match(r"^(\d{4,12})\s+(.+)$", rest)
                    if inst_match:
                        chq_ref = inst_match.group(1)
                        rest = inst_match.group(2).strip()
                    bal_val = parse_amount(m.group("balance"))
                    if m.group("bal_side").upper() == "DR":
                        bal_val = -bal_val
                    raw_rows.append({
                        "Date": m.group("gl_date"),
                        "Narration": re.sub(r"\s+", " ", rest).strip(),
                        "Chq_Ref": chq_ref,
                        "Amount": parse_amount(m.group("amount")),
                        "Closing_Balance": bal_val,
                    })
                elif raw_rows and not skip_re.match(line) and not re.match(r"^\d{2}-\d{2}-\d{4}\b", line):
                    # Ignore page-1 header timestamp lines before the ledger table.
                    if not re.search(r"\b(?:UTTAR\s+PRADESH\s+GRAMIN\s+BANK|REP31|Report\s+To|SolId|Set\s+Id|Period\s*:|Limit\s+Details|Acct\s+Range)\b", line, re.IGNORECASE):
                        cleaned_cont = re.sub(r"\s+", " ", line).strip()
                        raw_rows[-1]["Narration"] = f"{raw_rows[-1]['Narration']} {cleaned_cont}".strip()

    all_transactions = []
    prev_bal = opening_balance
    for idx, row in enumerate(raw_rows):
        amt = row["Amount"]
        curr_bal = row["Closing_Balance"]
        withdrawal = 0.0
        deposit = 0.0
        if amt > 0:
            if prev_bal is not None:
                if abs((prev_bal + amt) - curr_bal) <= 0.05:
                    deposit = amt
                elif abs((prev_bal - amt) - curr_bal) <= 0.05:
                    withdrawal = amt
                elif curr_bal < prev_bal:
                    withdrawal = amt
                else:
                    deposit = amt
            elif idx + 1 < len(raw_rows):
                narr_u = row["Narration"].upper()
                if any(k in narr_u for k in ("BY CASH", "CR", "CREDIT", "DEPOSIT", "REFUND", "INTEREST")):
                    deposit = amt
                else:
                    withdrawal = amt
            else:
                deposit = amt
        prev_bal = curr_bal
        all_transactions.append({
            "Date": row["Date"],
            "Narration": row["Narration"],
            "Chq_Ref": row["Chq_Ref"],
            "Withdrawal": withdrawal,
            "Deposit": deposit,
            "Closing_Balance": curr_bal,
        })

    if opening_balance is None and all_transactions:
        first = all_transactions[0]
        opening_balance = first["Closing_Balance"] - first["Deposit"] + first["Withdrawal"]
    elif opening_balance is None:
        opening_balance = 0.0

    return all_transactions, opening_balance


def _detect_table_columns(header_row):
    """Detect column mapping from table header row."""
    col_map = {}
    for idx, cell in enumerate(header_row):
        if not cell:
            continue
        upper = str(cell).upper().strip().replace("\n", " ")
        if ("TXN" in upper and "DATE" in upper) or ("TRANSACTION" in upper and "DATE" in upper):
            col_map[idx] = "date"
        elif "VALUE" in upper and "DATE" in upper:
            col_map[idx] = "value_date"
        elif "DATE" in upper and "date" not in col_map.values():
            col_map[idx] = "date"
        elif any(kw in upper for kw in ["NARRATION", "PARTICULARS", "DESCRIPTION"]):
            col_map[idx] = "narration"
        elif any(kw in upper for kw in ["CHQ", "REF", "CHEQUE"]):
            col_map[idx] = "chq_ref"
        elif "WITHDRAWAL" in upper or (upper == "DEBIT" or "DEBIT" in upper and "CREDIT" not in upper):
            col_map[idx] = "withdrawal"
        elif "DEPOSIT" in upper or "CREDIT" in upper:
            col_map[idx] = "deposit"
        elif "CLOSING" in upper or ("BALANCE" in upper and "CLOSING" not in " ".join(str(c).upper() for c in header_row)):
            col_map[idx] = "closing"
        elif "BALANCE" in upper:
            col_map[idx] = "closing"
        elif upper in ("AMOUNT", "AMT") or "AMOUNT" in upper:
            col_map[idx] = "amount"
        elif "TYPE" in upper or upper in ("DR", "CR"):
            col_map[idx] = "txn_type"
    return col_map


def _try_parse_date_from_cell(cell_text, date_patterns):
    """Try to extract a date from a cell that might contain extra text."""
    if not cell_text:
        return None
    # Try whole cell first
    result = _parse_date(cell_text, date_patterns)
    if result:
        return result
    words = cell_text.replace("\n", " ").split()
    # Try each word
    for word in words:
        result = _parse_date(word.strip(), date_patterns)
        if result:
            return result
    # Try 3-word combinations (for "01 Feb 2026" style dates)
    for i in range(len(words) - 2):
        combo = f"{words[i]} {words[i+1]} {words[i+2]}"
        result = _parse_date(combo, date_patterns)
        if result:
            return result
    return None


def _extract_hdfc(pdf_path, progress_callback=None, pdf_password=None):
    """Dedicated HDFC Bank parser.

    HDFC statement layout (per page):
        Lines 1..H-1     Header block (PageNo, Address, Mr. X, CustID, IFSC/MICR...)
        Line  H          Header terminator — either the column-header row
                         "Date Narration Chq./Ref.No. ValueDt Withdrawal..." (page 1)
                         or "From : DD/MM/YYYY To : DD/MM/YYYY Statementof account"
                         (subsequent pages).
        Lines H+1..F-1   Transaction rows + continuation lines.
        Lines F..end     Footer — starts with "HDFCBANKLIMITED" or "*Closing...".

    Transaction row:
        DD/MM/YY  <Narration ...>  <ChqRef>  DD/MM/YY  <Amount>  <ClosingBalance>

    Continuation lines have no leading date. Some continuation lines carry a
    trailing numeric fragment of a wrapped ChqRef, e.g.
        ",MUM-HDFCN52025041785066985-DSLEASERE 066985"
    The tail "066985" belongs to Chq_Ref, the rest to narration.

    This parser exists because the generic text parser (a) collapses
    Narration+ChqRef into Narration (single-space layout), and (b) during page
    breaks it treats the next page's header lines (address, IFSC/MICR rows) as
    narration continuations of the last transaction on the previous page.
    """
    import pdfplumber

    # Single HDFC transaction row: date, narration (non-greedy), chq_ref token,
    # value date, amount, closing balance. All amounts have 2 decimals.
    HDFC_TXN_RE = re.compile(
        r"^(\d{2}/\d{2}/\d{2})\s+"
        r"(.+?)\s+"
        r"(\S+)\s+"
        r"(\d{2}/\d{2}/\d{2})\s+"
        r"(-?[\d,]+\.\d{2})\s+"
        r"(-?[\d,]+\.\d{2})\s*$"
    )
    # Continuation line ending in a space-separated digit block (chq-ref tail
    # from a wrapped reference number).
    HDFC_CONT_CHQ_RE = re.compile(r"^(.+?)\s+(\d{4,})\s*$")
    DATE_PATTERNS = BANK_CONFIGS["HDFC"]["date_patterns"]

    all_transactions = []
    current_txn = None

    open_kwargs = {"password": pdf_password} if pdf_password else {}
    pdf = pdfplumber.open(str(pdf_path), **open_kwargs)
    try:
        total_pages = len(pdf.pages)
        for page_num, page in enumerate(pdf.pages):
            if progress_callback:
                progress_callback(f"HDFC: page {page_num + 1}/{total_pages}")
            text = page.extract_text() or ""
            if not text:
                continue
            text = re.sub(r"\(cid:\d+\)", " ", text)
            lines = text.split("\n")

            # Locate header-end line and footer-start line on this page.
            # Header ends at the column-header row (page 1) or the "From : ...
            # To : ... Statement of account" row (subsequent pages).
            header_end_idx = -1
            footer_start_idx = len(lines)
            for idx, ln in enumerate(lines):
                lu = ln.upper()
                lns = lu.replace(" ", "")
                if header_end_idx == -1:
                    if (
                        "DATE" in lu
                        and "NARRATION" in lu
                        and ("WITHDRAWAL" in lu or "DEPOSIT" in lu)
                    ):
                        header_end_idx = idx
                    elif (
                        "FROM:" in lns
                        and "TO:" in lns
                        and "STATEMENT" in lns
                    ):
                        header_end_idx = idx
                if (
                    "HDFCBANKLIMITED" in lns
                    or lns.startswith("*CLOSING")
                    or "STATEMENTSUMMARY" in lns
                ):
                    footer_start_idx = idx
                    break

            for idx in range(header_end_idx + 1, footer_start_idx):
                line = lines[idx].strip()
                if not line:
                    continue

                m = HDFC_TXN_RE.match(line)
                if m:
                    if current_txn:
                        all_transactions.append(current_txn)
                    date_str, narration, chq_ref, _vdt, amt, cb = m.groups()
                    formatted_date = _parse_date(date_str, DATE_PATTERNS) or date_str
                    # Default to Deposit; direction is fixed downstream via
                    # narration keywords + balance-chain reconciliation in
                    # extract_transactions() Steps 1 & 2.
                    current_txn = {
                        "Date": formatted_date,
                        "Narration": narration.strip(),
                        "Chq_Ref": chq_ref.strip(),
                        "Withdrawal": 0.0,
                        "Deposit": parse_amount(amt),
                        "Closing_Balance": parse_amount(cb),
                    }
                    continue

                # Continuation line. Only attach if we have an open txn.
                if current_txn is None:
                    continue
                cm = HDFC_CONT_CHQ_RE.match(line)
                if cm:
                    narr_part, chq_tail = cm.groups()
                    current_txn["Narration"] = (
                        current_txn["Narration"] + " " + narr_part.strip()
                    ).strip()
                    if chq_tail.isdigit() and len(chq_tail) >= 4:
                        current_txn["Chq_Ref"] = (
                            (current_txn.get("Chq_Ref") or "") + chq_tail
                        )
                    else:
                        current_txn["Narration"] = (
                            current_txn["Narration"] + " " + chq_tail
                        ).strip()
                else:
                    current_txn["Narration"] = (
                        current_txn["Narration"] + " " + line
                    ).strip()
    finally:
        pdf.close()

    if current_txn:
        all_transactions.append(current_txn)

    # Opening balance: HDFC's Statement Summary prints a two-row table:
    #   "OpeningBalance DrCount CrCount Debits Credits ClosingBal"   <- header
    #   "0.00           64       69      ...     ...     7,215,492.48" <- values
    # The opening-balance amount is on the LINE AFTER the header. A single-line
    # regex will miss it. Also support the rare "Opening Balance : 12,345.67"
    # inline form.
    opening_balance = None  # sentinel: None = not found; 0.0 is a valid value
    try:
        pdf2 = pdfplumber.open(str(pdf_path), **open_kwargs)
        try:
            AMT_RE = re.compile(r"-?[\d,]+\.\d{2}")
            for page in pdf2.pages:
                ptext = page.extract_text() or ""
                ptext = re.sub(r"\(cid:\d+\)", " ", ptext)
                plines = ptext.split("\n")
                for li, ln in enumerate(plines):
                    lns = ln.upper().replace(" ", "")
                    if "OPENINGBALANCE" not in lns:
                        continue
                    # (a) Try same line for inline "Opening Balance : 0.00"
                    amts = AMT_RE.findall(ln)
                    if amts:
                        opening_balance = parse_amount(amts[0])
                        break
                    # (b) Summary table case: pick first amount from NEXT
                    #     non-blank line.
                    for nxt_i in range(li + 1, min(li + 4, len(plines))):
                        nxt = plines[nxt_i].strip()
                        if not nxt:
                            continue
                        nxt_amts = AMT_RE.findall(nxt)
                        if nxt_amts:
                            opening_balance = parse_amount(nxt_amts[0])
                        break
                    if opening_balance is not None:
                        break
                if opening_balance is not None:
                    break
        finally:
            pdf2.close()
    except Exception:
        opening_balance = None

    # Fallback: derive OB from first txn using narration keywords to decide
    # direction. HDFC narrations encode direction clearly:
    #   CR indicators: FT-CR, NEFTCR, RTGSCR, IMPS (and any with "CR-" early),
    #                  FDBOOKED reversal, REFUND, CASHDEP
    #   DR indicators: FT-DR, NEFTDR, RTGSDR, IBFUNDSTRANSFERDR, CHQPAID,
    #                  DEBIT, ATW, POS, BILLPAY, EMI, UPI-DR
    if opening_balance is None and all_transactions:
        first = all_transactions[0]
        cb = first["Closing_Balance"]
        amt = first["Deposit"] or first["Withdrawal"]
        narr_u = (first.get("Narration") or "").upper().replace(" ", "")
        cr_keys = ("FT-CR", "NEFTCR", "RTGSCR", "IMPS-",
                   "CASHDEP", "REFUND", "-CR-", "BYCLG", "BYTRANSFER",
                   "SALARY", "INTEREST", "INT.CREDIT")
        dr_keys = ("FT-DR", "NEFTDR", "RTGSDR", "IBFUNDSTRANSFERDR",
                   "CHQPAID", "CHQISSUED", "ATW", "POS-", "BILLPAY",
                   "EMI", "UPI-DR", "-DR-", "TOCLG", "TOTRANSFER")
        is_credit = any(k in narr_u for k in cr_keys)
        is_debit = any(k in narr_u for k in dr_keys)
        if is_credit and not is_debit:
            opening_balance = cb - amt  # credit: OB + amt = CB
        elif is_debit and not is_credit:
            opening_balance = cb + amt  # debit: OB - amt = CB
        else:
            # Unknown direction: prefer the non-negative guess closer to zero.
            guess_debit = cb + amt
            guess_credit = cb - amt
            if guess_credit >= 0:
                opening_balance = guess_credit
            else:
                opening_balance = guess_debit
    if opening_balance is None:
        opening_balance = 0.0

    return all_transactions, opening_balance


def _extract_via_pdfplumber(pdf_path, bank_config, progress_callback=None, pdf_password=None):
    """Extract transactions using pdfplumber text extraction (line-by-line parsing)."""
    import pdfplumber

    date_patterns = bank_config["date_patterns"]
    AMOUNT_RE = re.compile(r"-?[\d,]+\.\d{2}")
    all_transactions = []
    current_txn = None
    opening_balance = 0.0

    # Lines to skip (headers, footers, summaries)
    SKIP_KEYWORDS = [
        "FROM :", "FROM:", "STATEMENT OF", "STATEMENT SUMMARY",
        "OPENING BALANCE", "CLOSING BALANCE", "CLOSING BAL",
        "DR COUNT", "CR COUNT", "GENERATED ON", "PAGE ",
        "HDFC BANK LIMITED", "STATE BANK OF INDIA",
        "*CLOSING", "THIS IS A COMPUTER", "DOES NOT REQUIRE",
        "ACCOUNT NAME", "ACCOUNT NUMBER", "IFS CODE",
        "CIF NO", "MICR CODE", "MOD BALANCE", "INTEREST RATE",
        "DRAWING POWER", "ACCOUNT DESCRIPTION", "ADDRESS",
        "REGISTERED OFFICE", "TOTAL DEBIT", "TOTAL CREDIT",
        "CUSTOMER ID", "ACCOUNT NO", "STATEMENT PERIOD",
        "CUSTOMER NAME", "COMMUNICATION", "NOMINEE", "PHONE NO",
        "EMAIL ID", "CKYC", "NOMINATION", "CURRENCY",
        "ACCOUNT OPENING", "ACCOUNT STATUS", "ACCOUNT TYPE",
        "ALWAYS YOU FIRST", "IDFC FIRST",
        "BROUGHT FORWARD", "PAGE NO", "WELCOME:",
        "CLEAR BALANCE", "UNCLEARED AMOUNT", "MOD BAL",
        "STATEMENT FROM", "STATEMENT SUMMARY",
        "PLEASE DO NOT SHARE", "POWER OF ATTORNEY",
        "BRANCH EMAIL", "BRANCH PHONE", "BRANCH CODE",
        "PRODUCT :", "LIEN :", "LIMIT :", "CURRENCY :",
        "MONTHLY AVG", "INTEREST RATE", "DRAWING POWER",
        "ACCOUNT OPEN DATE", "NOMINEE NAME",
        "DATE OF STATEMENT",
        "CURRENT & SAVING", "ACCOUNT STATEMENT AS OF",
        "ACCOUNT HOLDERS", "CUSTOMER ID", "BRANCH NAME",
        "MICR CODE", "IFSC CODE", "SEARCHED BY",
        "ACCOUNT CURRENCY", "PRODUCT NAME",
        "OPENING BALANCE RS", "CLOSING BALANCE RS",
        "IMPORTANT MESSAGE", "IMPORTANT:",
        "ACCOUNT ACTIVITY", "ACCOUNT HOLDER", "ACCOUNT DETAILS",
        "ACCOUNT SUMMARY", "ENDING BALANCE", "TOTAL DEBITS", "TOTAL CREDITS",
        "FOR PERIOD", "ACCOUNT STATEMENT",
        "PERIOD :", "GENERATION DATE", "CUSTOMER ID", "ACCOUNT NO.",
        "EFFECTIVE AVAILABLE", "BANKING NUMBERS", "BANKING NUMBER",
        "CORPORATE IDENTITY", "SERVICE TAX", "INDUSIND BANK",
        "SYSTEM GENERATED", "COMPUTER GENERATED", "REACHABLE",
        "REACHUSAT", "REACHUS@", "DISCREPANCIES",
        "THE LIMITS AND", "LIMITS AND EFFECTIVE",
        "PAGE NO.", "PAGENO.", "PAGENO:",
        "STATEMENT OF ACCOUNT", "STATEMENTOFACCOUNT",
        "ACCOUNT BRANCH", "ACCOUNTBRANCH",
        "A/C OPEN DATE", "A/COPENDATE",
        "JOINT HOLDERS", "JOINTHOLDERS",
        "BRANCH CODE", "BRANCHCODE",
        "PREFERRED CUSTOMER", "PREFERREDCUSTOMER",
        "OPP SBI COLONY", "OPPSBICOLONY",
        "SENAPATI BAPAT", "LOWER PAREL",
        "CONTENTS OF THIS STATEMENT", "CONTENTSOFTHIS",
        "GSTIN NUMBER", "GSTINNUMBER", "HDFCBANKGSTIN",
        "NOT REQUIRE SIGNATURE", "NOTREQUIRESIGNATURE",
        "CLOSING BALANCE INCLUDES", "CLOSINGBALANCEINCLUDES",
        "CONSIDERED CORRECT", "CONSIDEREDCORRECT",
        "EARMARKED FOR HOLD", "EARMARKEDFORHOLD",
        "THISSTATEMENT", "THIS STATEMENT",
        "CONTACT-US", "CONTACT US",
        "STAY SAFE", "STAYSAFE",
        "PHONE NO.", "PHONENO.",
        "CUST ID", "CUSTID", "OD LIMIT", "ODLIMIT",
        "EMAIL :", "EMAIL:", "CITY :", "STATE :",
        "CURRENCY :", "CURRENCY:",
        "FEDERAL BANK", "YOUR PERFECT BANKING",
        "MANJARI KASERA", "CELESTA RESIDENT",
        "MAKUM ROAD", "COMMUNICATION ADDRESS",
        "EFFECTIVE AVAILABLE", "SWIFT CODE",
        "DATE OF ISSUE", "SAVINGS ACCOUNT",
        "SCHEME", "REGD. MOBILE",
    ]

    # Generic patterns for header lines (key:value pairs with no transaction amounts).
    # IMPORTANT: All alternatives are anchored to start-of-line (``^``).
    # Without anchoring, tokens like ``MICR``/``IFSC``/``NOMINEE`` match substrings
    # inside valid transaction narrations (e.g. "CHQPAID-MICRCTS-RK-..." contains
    # "MICR"), causing real transactions to be silently dropped.
    HEADER_PATTERN = re.compile(
        r"^(MR\.|MRS\.|MS\.|CITY|STATE|EMAIL|PHONE|CUST|OD\s?LIMIT|"
        r"ACCOUNT\s?(NO|STATUS|TYPE|BRANCH)|IFSC|MICR|NOMINEE|"
        r"JOINT\s?HOLDER|BRANCH\s?(CODE|NAME)|PREFERRED|"
        r"\d+\w*FLOOR|TOWERS?\b|COLONY\b|NAGAR\b|CHIRWAPATTY|PAREL)",
        re.IGNORECASE,
    )

    if progress_callback:
        progress_callback("Reading PDF (text-based)...")

    open_kwargs = {}
    if pdf_password:
        open_kwargs["password"] = pdf_password

    pdf = pdfplumber.open(str(pdf_path), **open_kwargs)
    total_pages = len(pdf.pages)

    for page_num, page in enumerate(pdf.pages):
        if progress_callback:
            progress_callback(f"Extracting page {page_num + 1}/{total_pages}...")
        # Reset per page; guards against hard-footer text leaking across pages.
        stop_page = False

        text = page.extract_text()
        if not text:
            continue

        # Clean PDF encoding artifacts like (cid:9)
        text = re.sub(r"\(cid:\d+\)", " ", text)

        # Pre-process: merge lines with split dates (e.g., "10 May" + "2024")
        MONTH_NAMES = {"JAN","FEB","MAR","APR","MAY","JUN","JUL","AUG","SEP","OCT","NOV","DEC"}
        raw_lines = text.split("\n")
        merged_lines = []
        i = 0
        while i < len(raw_lines):
            line = raw_lines[i].strip()
            if not line:
                i += 1
                continue
            words_check = line.split()
            # Check if line starts with "DD Mon" (partial date without year)
            if (len(words_check) >= 2 and
                words_check[0].isdigit() and len(words_check[0]) <= 2 and
                words_check[1].upper()[:3] in MONTH_NAMES and
                i + 1 < len(raw_lines)):
                next_line = raw_lines[i + 1].strip()
                next_words = next_line.split() if next_line else []
                # Check if next line starts with a year (4-digit number)
                if next_words and next_words[0].isdigit() and len(next_words[0]) == 4:
                    # Insert year after each "DD Mon" group in current line
                    year = next_words[0]
                    rest_of_next = " ".join(next_words[1:])  # remaining text from next line
                    # Rebuild: find "DD Mon" patterns and insert year
                    rebuilt_words = []
                    j = 0
                    while j < len(words_check):
                        rebuilt_words.append(words_check[j])
                        if (j + 1 < len(words_check) and
                            words_check[j].isdigit() and len(words_check[j]) <= 2 and
                            words_check[j + 1].upper()[:3] in MONTH_NAMES):
                            rebuilt_words.append(words_check[j + 1])
                            rebuilt_words.append(year)
                            j += 2
                        else:
                            j += 1
                    merged = " ".join(rebuilt_words)
                    if rest_of_next:
                        merged += " " + rest_of_next
                    merged_lines.append(merged)
                    i += 2
                    continue
            merged_lines.append(line)
            i += 1

        # Hard-stop footer markers. When encountered, finalize the current
        # transaction and stop absorbing continuation lines for the rest of
        # this page. Without this, disclaimer / legend / abbreviation text
        # leaks into the last transaction's narration (seen on IDFC page 3,
        # Axis pages 10-11, Federal, etc. producing 2000+ char narrations).
        HARD_FOOTER_MARKERS = (
            "IMPORTANTMESSAGE", "IMPORTANT:", "IMPORTANTSAFETYTIPS",
            "ENDOFSTATEMENT", "ENDOFTHESTATEMENT", "ENDOFREPORT",
            "COMMONLYUSEDABBREVIATIONS", "LEGEND:",
            "REGISTEREDOFFICE:", "REGISTEREDOFFICE-",
            "GRIEVANCEREDRESSAL", "CONTACTUS:",
            "SAVEPAPER", "SAVETREES",
            "++++END", "-------ENDOF",
            "CORPORATEIDENTITYNUMBER",
        )

        for line in merged_lines:
            line = line.strip()
            if not line:
                continue

            line_upper = line.upper()
            # Also create a spaceless version for matching against PDFs that
            # merge words together (e.g., HDFC: "HDFCBANKLIMITED")
            line_nospace = line_upper.replace(" ", "")

            # Stop-mode check: once we hit a hard footer marker, skip rest
            # of page. Reset per page in the outer loop.
            if stop_page:
                continue
            if any(m in line_nospace for m in HARD_FOOTER_MARKERS):
                if current_txn is not None:
                    all_transactions.append(current_txn)
                    current_txn = None
                stop_page = True
                continue

            # Skip header/footer/summary lines
            if any(kw in line_upper or kw.replace(" ", "") in line_nospace
                   for kw in SKIP_KEYWORDS):
                continue
            if line.startswith("*"):
                continue
            if HEADER_PATTERN.search(line_nospace):
                continue

            # Skip column header lines
            if ("DATE" in line_upper and
                any(kw in line_upper for kw in ["WITHDRAWAL", "DEPOSIT", "NARRATION",
                    "PARTICULARS", "DEBIT", "CREDIT", "AMOUNT"])):
                continue

            words = line.split()
            if not words:
                continue

            # Try to find a date at start of line
            formatted_date = None
            # Try multi-word dates first ("01 Feb 2026") — strict match only
            date_word_count = 0
            if len(words) >= 3:
                formatted_date = _parse_date(
                    f"{words[0]} {words[1]} {words[2]}", date_patterns)
                if formatted_date:
                    date_word_count = 3
            if not formatted_date and len(words) >= 2:
                formatted_date = _parse_date(
                    f"{words[0]} {words[1]}", date_patterns)
                if formatted_date:
                    date_word_count = 2
            # Try single-word dates ("01/09/25", "05-Apr-2024")
            if not formatted_date:
                for w in words[:3]:
                    formatted_date = _parse_date(w, date_patterns)
                    if formatted_date:
                        date_word_count = 1
                        break
            # Remove date words from the beginning for narration building
            if date_word_count > 0:
                words = words[date_word_count:]

            if formatted_date:
                if current_txn:
                    all_transactions.append(current_txn)

                # Extract all amounts from the line
                amounts = [parse_amount(m) for m in AMOUNT_RE.findall(line)]

                # Detect DR/CR indicator
                txn_type = ""
                for w in words:
                    if w.upper() in ("DR", "CR"):
                        txn_type = w.upper()

                # Try column-based split first (2+ spaces between columns)
                columns = re.split(r"\s{2,}", line.strip())
                columns = [c.strip() for c in columns if c.strip()]

                # Build narration and chq_ref
                narration_parts = []
                chq_ref = ""

                if len(columns) >= 4:
                    # Good column separation — extract by position
                    for i_col, col in enumerate(columns):
                        col_clean = col.strip()
                        if not col_clean:
                            continue
                        if _parse_date(col_clean, date_patterns):
                            continue
                        if AMOUNT_RE.search(col_clean):
                            continue
                        if col_clean.upper() in ("DR", "CR", "INR"):
                            continue
                        if col_clean.isdigit() and len(col_clean) <= 3:
                            continue
                        # First text column = narration, second = chq_ref (if clearly separate)
                        if not narration_parts:
                            narration_parts.append(col_clean)
                        elif not chq_ref and i_col > 0 and len(columns) >= 5:
                            chq_ref = col_clean
                        else:
                            narration_parts.append(col_clean)
                else:
                    # Single-spaced — build narration from words
                    MONTHS = {"JAN","FEB","MAR","APR","MAY","JUN","JUL","AUG","SEP","OCT","NOV","DEC"}
                    TIME_RE = re.compile(r"^\d{2}:\d{2}(:\d{2})?$")
                    for w in words:
                        if _parse_date(w, date_patterns):
                            continue
                        if AMOUNT_RE.match(w) or w.upper() in ("DR", "CR", "INR", "RS", "RS."):
                            continue
                        if w.isdigit() and len(w) <= 4:
                            if len(w) <= 3 or w.startswith("20"):
                                continue
                        if w.upper() in MONTHS:
                            continue
                        if TIME_RE.match(w):
                            continue
                        narration_parts.append(w)

                narration = " ".join(narration_parts)

                # Assign amounts — always use last 2 (amount + balance)
                # Earlier amounts in the line are often part of narration text
                withdrawal = 0.0
                deposit = 0.0
                closing = 0.0

                if len(amounts) >= 2:
                    closing = amounts[-1]
                    deposit = amounts[-2]  # default to deposit, narration/balance will fix
                elif len(amounts) == 1:
                    closing = amounts[0]

                # Use DR/CR indicator
                if txn_type == "DR" and deposit > 0 and withdrawal == 0:
                    withdrawal = deposit
                    deposit = 0.0

                # Handle negative amounts
                if deposit < 0:
                    withdrawal += abs(deposit)
                    deposit = 0.0
                if withdrawal < 0:
                    deposit += abs(withdrawal)
                    withdrawal = 0.0

                current_txn = {
                    "Date": formatted_date,
                    "Narration": narration,
                    "Chq_Ref": chq_ref,
                    "Withdrawal": withdrawal,
                    "Deposit": deposit,
                    "Closing_Balance": closing,
                }
            elif current_txn:
                # Continuation line — skip if it matches header/footer keywords
                cont_upper = line.upper()
                cont_nospace = cont_upper.replace(" ", "")
                is_skip = any(kw in cont_upper or kw.replace(" ", "") in cont_nospace
                              for kw in SKIP_KEYWORDS)
                # Also skip lines matching generic header patterns (MR., CITY:, etc.)
                if not is_skip and HEADER_PATTERN.search(cont_nospace):
                    is_skip = True
                if not is_skip:
                    cont_amounts = [parse_amount(m) for m in AMOUNT_RE.findall(line)]
                    if cont_amounts and current_txn["Withdrawal"] == 0 and current_txn["Deposit"] == 0:
                        if len(cont_amounts) >= 2:
                            current_txn["Closing_Balance"] = cont_amounts[-1]
                            current_txn["Deposit"] = cont_amounts[-2]
                        elif len(cont_amounts) == 1 and current_txn["Closing_Balance"] == 0:
                            current_txn["Closing_Balance"] = cont_amounts[0]

                    # Append non-amount, non-date text to narration
                    MONTHS = {"JAN","FEB","MAR","APR","MAY","JUN","JUL","AUG","SEP","OCT","NOV","DEC"}
                    clean_words = []
                    for w in words:
                        if AMOUNT_RE.match(w):
                            continue
                        if _try_parse_date_from_cell(w, date_patterns):
                            continue
                        if w.upper() in MONTHS:
                            continue
                        if w.isdigit() and len(w) == 4 and w.startswith("20"):
                            continue
                        clean_words.append(w)
                    if clean_words:
                        current_txn["Narration"] += " " + " ".join(clean_words)

    pdf.close()

    if current_txn:
        all_transactions.append(current_txn)

    # Fix first transaction using opening balance
    if all_transactions:
        try:
            pdf2 = pdfplumber.open(str(pdf_path), **open_kwargs)
            opening_balance = 0.0
            ob_found = False
            for pg in pdf2.pages:
                page_text = pg.extract_text() or ""
                page_text = re.sub(r"\(cid:\d+\)", " ", page_text)
                all_lines = page_text.split("\n")
                for i, ln in enumerate(all_lines):
                    ul = ln.upper()
                    if ("OPENING" in ul and "BALANCE" in ul) or \
                       "BALANCE AS ON" in ul or \
                       "BROUGHT FORWARD" in ul:
                        # Find amount with decimal point (skip date numbers like "1" in "1 Apr")
                        ob_found = False
                        AMT_WITH_CRDR = re.compile(r"^-?[\d,]*\.\d{2}(CR|DR)?$", re.IGNORECASE)
                        for w in ln.replace(":", " ").split():
                            if "." in w and AMT_WITH_CRDR.match(w):
                                opening_balance = parse_amount(w)
                                ob_found = True
                                break
                        if not ob_found and i + 1 < len(all_lines):
                            # Check FIRST amount on next line only (it's the OB value)
                            next_words = all_lines[i + 1].split()
                            if next_words:
                                first_amt = next_words[0]
                                if "." in first_amt and AMT_WITH_CRDR.match(first_amt):
                                    opening_balance = parse_amount(first_amt)
                                    ob_found = True
                    if ob_found:
                        break
                if ob_found:
                    break
            pdf2.close()

            first = all_transactions[0]
            fc = first["Closing_Balance"]
            if fc == 0 and len(all_transactions) > 1:
                s = all_transactions[1]
                if s["Closing_Balance"] != 0:
                    fc = s["Closing_Balance"] + s["Withdrawal"] - s["Deposit"]
                    first["Closing_Balance"] = fc

            if opening_balance != 0 and fc != 0:
                diff = fc - opening_balance
                amount = first["Withdrawal"] or first["Deposit"]
                if amount == 0:
                    # No amount captured — calculate from balance
                    if diff < 0:
                        first["Withdrawal"] = abs(diff)
                    elif diff > 0:
                        first["Deposit"] = diff
                elif abs(abs(diff) - amount) < 1.0:
                    # Amount exists but may be in wrong column — fix using balance direction
                    if diff < 0 and first["Deposit"] > 0 and first["Withdrawal"] == 0:
                        first["Withdrawal"] = first["Deposit"]
                        first["Deposit"] = 0
                    elif diff > 0 and first["Withdrawal"] > 0 and first["Deposit"] == 0:
                        first["Deposit"] = first["Withdrawal"]
                        first["Withdrawal"] = 0
        except Exception:
            pass

    return all_transactions, opening_balance


# ──────────────────────────────────────────────────────────────────────────
#  Smart OCR pipeline for SCANNED PDFs
#  ---------------------------------------------------------------------
#  This path is completely separate from _extract_via_pdfplumber (text PDFs)
#  and from the legacy _extract_via_ocr (fixed-column OCR). It only runs
#  when _detect_file_type() flags a PDF as scanned/image-based.
#
#  Pipeline per page:
#    1. Rasterize at 300 DPI → PIL image
#    2. Pre-process: deskew, denoise, adaptive threshold, upscale
#    3. Try OpenCV grid detection  → per-cell OCR (best for ruled tables)
#    4. If no grid, use dynamic column detection:
#         - OCR the header row, record each header word's x-position
#         - OCR the rest, assign each data block to the nearest header x
#       (this fixes the "column drift across pages" bug that kills fixed
#        x-range OCR on scans)
#    5. Cross-check totals against the Statement Summary block on the last
#       page; flag mismatches in the returned summary dict.
# ──────────────────────────────────────────────────────────────────────────


def _preprocess_scan(pil_img):
    """Return an improved grayscale ndarray ready for OCR.

    Steps: grayscale → deskew → denoise (bilateral) → adaptive threshold.
    Upscaling is done by `convert_from_path(dpi=400)` upstream, not here.
    """
    import cv2
    import numpy as np

    # PIL → ndarray (BGR for cv2)
    arr = np.array(pil_img)
    if arr.ndim == 3 and arr.shape[2] == 3:
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        gray = cv2.cvtColor(arr, cv2.COLOR_RGBA2GRAY)
    else:
        gray = arr

    # Deskew — find dominant text angle via Hough transform on edge pixels.
    try:
        edges = cv2.Canny(gray, 50, 150, apertureSize=3)
        lines = cv2.HoughLinesP(edges, 1, np.pi / 180, 200,
                                minLineLength=gray.shape[1] // 4,
                                maxLineGap=20)
        if lines is not None and len(lines) > 0:
            angles = []
            for ln in lines:
                x1, y1, x2, y2 = ln[0]
                if x2 == x1:
                    continue
                ang = np.degrees(np.arctan2(y2 - y1, x2 - x1))
                # Only near-horizontal lines (table rulings), not vertical
                if -15 < ang < 15:
                    angles.append(ang)
            if angles:
                median_angle = float(np.median(angles))
                if abs(median_angle) > 0.2:  # only rotate if meaningful skew
                    h, w = gray.shape
                    M = cv2.getRotationMatrix2D((w // 2, h // 2),
                                                median_angle, 1.0)
                    gray = cv2.warpAffine(
                        gray, M, (w, h),
                        flags=cv2.INTER_CUBIC,
                        borderMode=cv2.BORDER_REPLICATE)
    except Exception:
        pass

    # Bilateral filter — removes noise while preserving character edges.
    try:
        gray = cv2.bilateralFilter(gray, d=5, sigmaColor=40, sigmaSpace=40)
    except Exception:
        pass

    return gray


def _ocr_blocks_from_array(img_array, config="--psm 4"):
    """Run Tesseract on an ndarray and return blocks {x, x1, x_center, y, text, conf}.

    Default uses PSM 4 (variable-width columns) which outperforms PSM 6 on
    bank statements. Caller can override `config` to pass a character
    whitelist or different PSM (e.g. for a digit-only amount OCR pass).
    """
    import pytesseract
    from PIL import Image
    _is_tesseract_available()

    pil = Image.fromarray(img_array)
    data = pytesseract.image_to_data(
        pil, output_type=pytesseract.Output.DICT, config=config
    )
    blocks = []
    for i in range(len(data["text"])):
        txt = data["text"][i]
        if not txt or not txt.strip():
            continue
        try:
            conf = float(data["conf"][i])
        except (ValueError, TypeError):
            conf = 0.0
        if conf < 0:
            continue
        x = int(data["left"][i])
        y = int(data["top"][i])
        w = int(data["width"][i])
        h = int(data["height"][i])
        blocks.append({
            "x": x, "x1": x + w, "x_center": x + w / 2,
            "y": y, "h": h,
            "text": txt, "conf": conf,
        })
    blocks = _merge_split_dates(blocks)
    return blocks


# Column-name synonyms for dynamic header detection. Maps raw header
# tokens to our canonical field names.
_HEADER_SYNONYMS = {
    "Date": ("DATE", "TXN", "TRAN", "TRANS", "TRANSACTION", "POST", "POSTING"),
    "Value_Dt": ("VALUE", "VALUEDATE", "VALUEDT", "V.DATE", "VDATE"),
    "Narration": ("NARRATION", "PARTICULARS", "DESCRIPTION", "DESC",
                  "REMARKS", "DETAILS", "NARRATIVE", "TRANSACTION"),
    "Chq_Ref": ("CHEQUE", "CHQ", "CHQ.", "REF", "REFERENCE", "REF.NO",
                "CHEQUENO", "REFNO", "TRANID", "TRAN"),
    "Withdrawal": ("WITHDRAWAL", "WITHDRAWALS", "DEBIT", "DEBITS", "DR",
                   "WITHDRAWN", "PAYMENT", "PAYMENTS"),
    "Deposit": ("DEPOSIT", "DEPOSITS", "CREDIT", "CREDITS", "CR",
                "RECEIPT", "RECEIPTS"),
    "Closing": ("BALANCE", "CLOSINGBALANCE", "CLOSING", "BAL",
                "RUNNINGBAL", "CLOSINGBAL"),
    "CrDr": ("CR/DR", "DR/CR", "CRDR", "DRCR", "TYPE"),
}


def _find_header_band(blocks):
    """Locate the y-range where header-keyword blocks cluster.

    Returns (y_top, y_bottom) of the header band, or (None, None) if no
    strong header was found.

    Strategy: slide a 120-pixel-tall window down the page. For each window,
    count how many DISTINCT canonical fields match its blocks. Keep the
    window with the highest match count. Then extend the window upward and
    downward while adjacent bands still contain header-like tokens
    (multi-line headers like "Value\\nDate" span 50-100 px).
    """
    if not blocks:
        return None, None

    def _token_match(u):
        """Return the set of canonical fields the token matches."""
        hits = set()
        for canon, syns in _HEADER_SYNONYMS.items():
            if u in syns:
                hits.add(canon)
            else:
                for s in syns:
                    if len(s) >= 4 and s in u:
                        hits.add(canon)
                        break
        return hits

    # Score each 40-px y-bucket by # distinct canon fields
    max_y = max(b["y"] for b in blocks)
    WIN = 120
    best_score = 0
    best_y = None
    for y0 in range(0, max_y, 40):
        in_win = [b for b in blocks if y0 <= b["y"] < y0 + WIN]
        if len(in_win) < 3:
            continue
        canon_hits = set()
        for b in in_win:
            u = b["text"].upper().replace(" ", "").rstrip(".:,|/")
            canon_hits |= _token_match(u)
        if len(canon_hits) > best_score:
            best_score = len(canon_hits)
            best_y = y0

    if best_y is None or best_score < 3:
        return None, None

    # Extend the band upward/downward while neighbours still have header
    # tokens (captures multi-line headers).
    y_top = best_y
    y_bot = best_y + WIN
    # extend down
    while True:
        band = [b for b in blocks if y_bot <= b["y"] < y_bot + 40]
        if not band:
            break
        hits = set()
        for b in band:
            u = b["text"].upper().replace(" ", "").rstrip(".:,|/")
            hits |= _token_match(u)
        if len(hits) == 0:
            break
        y_bot += 40
    # extend up
    while y_top >= 40:
        band = [b for b in blocks if y_top - 40 <= b["y"] < y_top]
        if not band:
            break
        hits = set()
        for b in band:
            u = b["text"].upper().replace(" ", "").rstrip(".:,|/")
            hits |= _token_match(u)
        if len(hits) == 0:
            break
        y_top -= 40

    return y_top, y_bot


def _label_columns_from_grid(col_xs, header_blocks):
    """Given grid-detected column x-boundaries and the header-band blocks,
    return a dict { col_index: canonical_field } labelling which field sits
    in each column of the grid.

    For each column (col_xs[i]..col_xs[i+1]), find all header tokens whose
    x_center falls inside the range, concatenate their text (handles
    multi-line headers like "Tran Type"), and map to a canonical field.
    """
    labels = {}
    taken_fields = set()
    for ci in range(len(col_xs) - 1):
        x_lo, x_hi = col_xs[ci], col_xs[ci + 1]
        tokens = [b for b in header_blocks
                  if x_lo <= b["x_center"] < x_hi]
        if not tokens:
            continue
        combined = " ".join(b["text"] for b in tokens)
        u = combined.upper().replace(" ", "").rstrip(".:,|/")
        # Try each canonical in order; prefer the most-specific match.
        # Priority: CrDr > Closing > Withdrawal > Deposit > Chq_Ref >
        # Value_Dt > Narration > Date
        priority = ["CrDr", "Closing", "Withdrawal", "Deposit",
                    "Chq_Ref", "Value_Dt", "Narration", "Date"]
        chosen = None
        for canon in priority:
            if canon in taken_fields:
                continue
            syns = _HEADER_SYNONYMS[canon]
            if u in syns or any(s in u for s in syns if len(s) >= 3):
                chosen = canon
                break
        if chosen:
            labels[ci] = chosen
            taken_fields.add(chosen)
    return labels


def _assign_to_dynamic_column(x_center, col_map, page_width):
    """Pick the canonical field whose header x_center is nearest to the block.

    Uses half-way points between adjacent columns as boundaries. If the block
    is closer to the midpoint between two columns than to either, it gets the
    column it is numerically closer to.
    """
    if not col_map:
        return None
    items = sorted(col_map.items(), key=lambda kv: kv[1])
    best_name = None
    best_dist = float("inf")
    for name, cx in items:
        d = abs(x_center - cx)
        if d < best_dist:
            best_dist = d
            best_name = name
    # Reject blocks that sit way outside any column (prevents off-page noise)
    if best_dist > page_width * 0.18:
        return None
    return best_name


def _cluster_rows_by_y(blocks, row_tol=30):
    """Cluster blocks into rows using simple y-proximity. Returns list-of-lists
    sorted top-to-bottom, each inner list sorted left-to-right."""
    if not blocks:
        return []
    sorted_blocks = sorted(blocks, key=lambda b: b["y"])
    rows = [[sorted_blocks[0]]]
    for b in sorted_blocks[1:]:
        last_row_y = rows[-1][-1]["y"]
        if abs(b["y"] - last_row_y) <= row_tol:
            rows[-1].append(b)
        else:
            rows.append([b])
    for row in rows:
        row.sort(key=lambda b: b["x"])
    return rows


def _read_summary_block(blocks_all_pages, page_texts):
    """Find the Statement Summary row on the last few pages and return a
    dict of { 'debits': N, 'credits': N, 'closing': N, 'opening': N }.

    Used for cross-checking extracted totals. Returns {} if not found.
    """
    AMT_RE = re.compile(r"[\d,]+\.\d{2}")
    result = {}
    # Search last 3 pages of text output
    for text in page_texts[-3:]:
        lines = text.split("\n")
        for i, ln in enumerate(lines):
            U = ln.upper()
            # GRAND TOTAL line (Federal/BOB) — has two amounts: Debits, Credits
            if "GRAND" in U and "TOTAL" in U:
                amts = AMT_RE.findall(ln)
                if len(amts) >= 2:
                    result["debits"] = parse_amount(amts[0])
                    result["credits"] = parse_amount(amts[1])
                elif i + 1 < len(lines):
                    nxt = lines[i + 1]
                    nxt_amts = AMT_RE.findall(nxt)
                    if len(nxt_amts) >= 2:
                        result["debits"] = parse_amount(nxt_amts[0])
                        result["credits"] = parse_amount(nxt_amts[1])
            # Opening/Closing balance lines
            if "OPENING" in U and "BALANCE" in U:
                amts = AMT_RE.findall(ln)
                if amts and "opening" not in result:
                    result["opening"] = parse_amount(amts[-1])
            if ("CLOSING" in U and "BALANCE" in U) or \
               ("ENDING" in U and "BALANCE" in U):
                amts = AMT_RE.findall(ln)
                if amts and "closing" not in result:
                    result["closing"] = parse_amount(amts[-1])
    return result


def _extract_via_smart_ocr(pdf_path, bank_config, progress_callback=None,
                           pdf_password=None):
    """Preprocess → date-anchored row parsing for SCANNED PDFs.

    Rationale: on noisy scans, OCR reliably reads DATES and AMOUNTS (few
    characters, high contrast, fixed format). It unreliably reads header
    words, long narrations, and column rulings. So we:

      1. Preprocess the page (deskew, denoise).
      2. Full-page Tesseract OCR.
      3. Find all blocks matching a DATE regex — these anchor row starts.
      4. For each date, define a row y-range (up to the next date).
      5. Within that y-range, pull out:
           - all amount-shaped blocks (sorted left→right)
           - any Cr/Dr marker
           - everything else as narration (between date and first amount)
      6. Assign: rightmost amount = closing balance; next = Deposit if
         Cr/Dr=='CR' else Withdrawal; optional 3rd = the other side.
      7. Cross-check totals against Statement Summary on the last page.

    This approach does NOT depend on header OCR, grid detection, or
    calibrated column x-ranges — only on dates and amounts being readable.
    """
    if not _is_tesseract_available():
        raise RuntimeError(
            "Tesseract is required for smart OCR path but was not found.")

    date_patterns = bank_config["date_patterns"]
    summary_keywords = bank_config.get("summary_keywords", set()) or set()

    # Build a regex matching any of the bank's date formats for row anchoring.
    # Falls back to a generic "DD-MM-YYYY | DD/MM/YYYY | DD-Mon-YYYY" regex.
    DATE_ROW_RE = re.compile(
        r"^\d{2}[-/]\d{2}[-/]\d{2,4}$"
        r"|^\d{2}[-/][A-Za-z]{3}[-/]\d{2,4}$"
    )
    # Amount regex — Indian format with at most two decimals. Accepts OCR
    # artifacts at the tail (")", "]", "|", ","). Excludes dates (contain "-"
    # or "/") and IDs (no decimal point).
    AMT_RE = re.compile(r"^-?[\d,]+\.\d{2}[\]\)\|,.]?$")
    # "Decimal-dropped" amount: OCR sometimes loses the ".91" decimal point,
    # producing "11047591" for "110475.91". Accept long numeric tokens
    # (7–12 digits) in RIGHTMOST amount columns as recoverable balances.
    AMT_NODEC_RE = re.compile(r"^[\d,]{6,12}[\]\)\|,.]?$")
    # CR/DR direction marker. Tolerates common OCR garble of "CR/DR" as
    # "CriDr", "CrIDr", "cR", etc.
    CRDR_RE = re.compile(r"^(CR|DR|cR|cr|dR|dr)[/|\\]?[DC]?[rR]?$")

    if progress_callback:
        progress_callback("Smart OCR: rasterising at 300 DPI...")

    # 300 DPI gives the best balance: high enough for small digits, low
    # enough to avoid the PSM-4 column detector getting confused by wider
    # inter-character gaps at 400 DPI.
    images = convert_from_path(str(pdf_path), dpi=300, userpw=pdf_password)
    n_pages = len(images)

    all_txns = []
    current_txn = None
    page_texts = []

    for page_num, pil_img in enumerate(images):
        if progress_callback:
            progress_callback(
                f"Smart OCR: page {page_num + 1}/{n_pages} — preprocessing...")

        gray = _preprocess_scan(pil_img)
        page_h, page_w = gray.shape

        if progress_callback:
            progress_callback(
                f"Smart OCR: page {page_num + 1}/{n_pages} — running OCR...")

        blocks = _ocr_blocks_from_array(gray)
        if not blocks:
            continue

        # SECOND OCR pass on the right-side amount zone with a DIGIT-ONLY
        # whitelist. Tesseract's LSTM is hugely more accurate when it only
        # has to distinguish 0-9 / . / , vs when it also has to consider
        # letters. This recovers amounts like "12120.00" that otherwise
        # come through as "e407" or "5500." (truncated decimals).
        amt_zone_x = int(gray.shape[1] * 0.52)
        if gray.shape[1] > amt_zone_x:
            right_strip = gray[:, amt_zone_x:]
            digit_cfg = (
                "--psm 6 "
                "-c tessedit_char_whitelist=0123456789.,CRDrcdr/- "
                "-c classify_bln_numeric_mode=1"
            )
            digit_blocks = _ocr_blocks_from_array(right_strip, digit_cfg)
            # Re-offset x coords back to full-page coordinates
            for b in digit_blocks:
                b["x"] += amt_zone_x
                b["x1"] += amt_zone_x
                b["x_center"] += amt_zone_x
                b["_digit_pass"] = True
            # Merge: drop any original blocks whose x is in the amt zone AND
            # that overlap a digit-pass block, then append the digit-pass.
            def _overlaps_digit_block(b):
                for db in digit_blocks:
                    if (abs(db["y"] - b["y"]) < 20
                            and abs(db["x_center"] - b["x_center"]) < 60):
                        return True
                return False
            blocks = [b for b in blocks
                      if b["x"] < amt_zone_x or not _overlaps_digit_block(b)]
            blocks.extend(digit_blocks)

        # Record raw text (newline-preserving) for Statement-Summary lookup.
        page_texts.append("\n".join(
            b["text"] for b in sorted(blocks, key=lambda b: (b["y"], b["x"]))
        ))

        # Find date anchor blocks. OCR often splits "04-04-2025" into one
        # block; sometimes two like "04-04-" + "2025" — handle both.
        date_anchors = []
        for b in blocks:
            raw = b["text"].strip().rstrip(",|)]")
            # Try raw first — numeric-month dates break the alphabetic
            # OCR fix. Fall back to alphabetic-month repair only if raw
            # didn't parse.
            formatted = None
            chosen_text = raw
            if DATE_ROW_RE.match(raw):
                formatted = _parse_date(raw, date_patterns)
            if not formatted:
                repaired = _ocr_fix_date_chars(raw)
                if DATE_ROW_RE.match(repaired):
                    formatted = _parse_date(repaired, date_patterns)
                    if formatted:
                        chosen_text = repaired
            if formatted:
                date_anchors.append({
                    "y": b["y"], "x": b["x"], "x1": b["x1"],
                    "text": chosen_text, "formatted": formatted,
                })
        # Deduplicate anchors on the same row (Tran Date + Value Date).
        # Keep the LEFTMOST date per y-cluster (row anchor).
        date_anchors.sort(key=lambda a: (a["y"], a["x"]))
        dedup_anchors = []
        for a in date_anchors:
            if dedup_anchors and abs(a["y"] - dedup_anchors[-1]["y"]) < 40:
                # same row — keep the one with smaller x
                if a["x"] < dedup_anchors[-1]["x"]:
                    dedup_anchors[-1] = a
                continue
            dedup_anchors.append(a)
        date_anchors = dedup_anchors

        if not date_anchors:
            continue

        # Find footer / summary y-cutoff. Pull the cutoff back by 60 px —
        # OCR often reorders rows so that the "GRAND TOTAL" amount values
        # physically appear just ABOVE the literal "GRAND" / "TOTAL" text
        # blocks. Without a back-off, those totals leak into the last
        # transaction's row.
        footer_y = None
        for b in blocks:
            u = b["text"].upper().replace(" ", "")
            if any(kw.upper().replace(" ", "") in u
                   for kw in summary_keywords):
                footer_y = max(0, b["y"] - 60)
                break
        if footer_y is not None:
            date_anchors = [a for a in date_anchors if a["y"] < footer_y]

        # For each date-anchored row, pull in blocks between this anchor's y
        # and the next anchor's y (with a small top margin for multi-line
        # amounts that sit just above the date).
        for i, anchor in enumerate(date_anchors):
            y_start = anchor["y"] - 10
            y_end = (date_anchors[i + 1]["y"] - 8
                     if i + 1 < len(date_anchors)
                     else anchor["y"] + 120)
            if footer_y is not None:
                y_end = min(y_end, footer_y)

            row_blocks = [b for b in blocks
                          if y_start <= b["y"] < y_end]

            # ── Explicit column ZONES for Federal-style layouts ──
            # The layout is:
            #   [Date][Value Date][Particulars][Tran Type][Tran Id][Cheque]
            #   [Withdrawals][Deposits][Balance][Cr/Dr]
            #
            # User instruction: IGNORE Value Date, Tran Type, Tran Id, and
            # Cheque Details. They add OCR noise (8-digit Tran Ids get
            # mis-read as amounts; Value Date confuses the row anchor) and
            # carry no information the Tally import needs.
            #
            # Zones as fractions of page width:
            #   Narration   : anchor.x1+10  → 0.45 * page_w
            #   DEAD ZONE   : 0.45 * page_w → 0.63 * page_w   (IGNORED)
            #   Amounts     : 0.63 * page_w → 0.93 * page_w
            #   Cr/Dr       : 0.93 * page_w → page_w
            narr_zone_hi = int(page_w * 0.45)
            amt_zone_lo = int(page_w * 0.63)
            crdr_zone_lo = int(page_w * 0.93)

            # Find amount-shaped blocks ONLY in the amount zone. This stops
            # Tran Id 8-digit codes, "TRF", etc. from contaminating amounts.
            amt_blocks = []
            for b in row_blocks:
                if b["x_center"] < amt_zone_lo or b["x_center"] >= crdr_zone_lo:
                    continue
                t = b["text"].strip()
                t_clean = re.sub(r"[\]\)\|,]+$", "", t)
                t_clean = re.sub(r"(\d)\.\s+(\d{2})$", r"\1.\2", t_clean)
                if AMT_RE.match(t_clean):
                    amt_blocks.append({
                        "x": b["x"], "x_center": b["x_center"], "y": b["y"],
                        "value": parse_amount(t_clean),
                        "recovered": False,
                    })
                elif AMT_NODEC_RE.match(t_clean):
                    digits = re.sub(r"[^\d]", "", t_clean)
                    if len(digits) >= 5:
                        recovered = f"{digits[:-2]}.{digits[-2:]}"
                        val = parse_amount(recovered)
                        amt_blocks.append({
                            "x": b["x"], "x_center": b["x_center"],
                            "y": b["y"], "value": val, "recovered": True,
                        })
            amt_blocks.sort(key=lambda z: z["x"])

            # Find CR/DR marker — must sit in the Cr/Dr zone (far right).
            cr_dr = None
            for b in sorted(row_blocks, key=lambda z: -z["x"]):
                if b["x_center"] < crdr_zone_lo:
                    continue
                t = b["text"].strip().rstrip(".,|)]")
                if CRDR_RE.match(t):
                    U = t.upper()
                    if "CR" in U and "DR" not in U:
                        cr_dr = "CR"
                    elif "DR" in U:
                        cr_dr = "DR"
                    break

            # Assemble narration: ONLY blocks in the narration zone
            # (anchor.x1+10 → narr_zone_hi). Value Date, Tran Type, Tran Id,
            # and Cheque Details blocks sit in the dead zone and are
            # silently ignored. Any date-shaped token (likely the Value
            # Date leaking through on narrow pages) is also skipped.
            narr_tokens = []
            for b in sorted(row_blocks, key=lambda z: (z["y"], z["x"])):
                if b["x_center"] < anchor["x1"] + 10:
                    continue
                if b["x_center"] >= narr_zone_hi:
                    continue  # dead zone, amount zone, or Cr/Dr zone
                t = b["text"].strip()
                t_nop = re.sub(r"[\]\)\|,]+$", "", t)
                # Skip any date tokens (Tran Date or Value Date)
                if DATE_ROW_RE.match(t_nop) and _parse_date(t_nop, date_patterns):
                    continue
                # Skip amount-shaped and CR/DR tokens that wandered left
                if AMT_RE.match(t_nop) or CRDR_RE.match(t_nop):
                    continue
                narr_tokens.append(t)

            # Build row_data dict compatible with _ingest_row.
            # Chq_Ref stays empty — we explicitly discard Tran Type/Id/Cheque.
            row_data = {
                "Date": anchor["text"],
                "Narration": " ".join(narr_tokens).strip(),
                "Chq_Ref": "",
            }

            # Amount assignment:
            #   0 amounts → continuation row; skip
            #   1 amount  → balance only (no txn amount — skip)
            #   2 amounts → left = txn amount, right = balance.
            #               Direction via CR/DR marker (CR → Deposit).
            #   3 amounts → left = Withdrawal, middle = Deposit, right = Balance.
            if len(amt_blocks) >= 2:
                balance_val = amt_blocks[-1]["value"]

                # Prior balance — look backward through all_txns + the
                # in-flight current_txn for the most recent Closing_Balance.
                # Used as the direction oracle when the CR/DR marker is
                # garbled or missing.
                prev_bal = None
                if current_txn and current_txn.get("Closing_Balance"):
                    prev_bal = current_txn["Closing_Balance"]
                elif all_txns:
                    for pt in reversed(all_txns):
                        if pt.get("Closing_Balance"):
                            prev_bal = pt["Closing_Balance"]
                            break

                if len(amt_blocks) == 2:
                    amt_val = amt_blocks[0]["value"]
                    direction = None
                    # Direction: prefer balance-chain delta when it matches
                    # the OCR amount within 1% tolerance. Otherwise, fall
                    # back to the Cr/Dr marker, then to the sign of delta.
                    # We do NOT rewrite the amount from |delta| — when the
                    # balance itself is OCR-noisy that would amplify error
                    # into phantom transactions.
                    if prev_bal is not None:
                        delta = balance_val - prev_bal
                        tol_pct = max(1.0, amt_val * 0.01)
                        if abs(delta - amt_val) < tol_pct:
                            direction = "CR"
                        elif abs(delta + amt_val) < tol_pct:
                            direction = "DR"
                    if direction is None:
                        if cr_dr == "CR":
                            direction = "CR"
                        elif cr_dr == "DR":
                            direction = "DR"
                        elif prev_bal is not None:
                            direction = "CR" if (balance_val - prev_bal) > 0 else "DR"
                        else:
                            direction = "CR"

                    if direction == "CR":
                        row_data["Withdrawal"] = ""
                        row_data["Deposit"] = f"{amt_val:.2f}"
                    else:
                        row_data["Withdrawal"] = f"{amt_val:.2f}"
                        row_data["Deposit"] = ""
                else:  # 3+ amounts — rare; left=Wd, mid=Dp, right=Bal
                    row_data["Withdrawal"] = f"{amt_blocks[0]['value']:.2f}"
                    row_data["Deposit"] = f"{amt_blocks[1]['value']:.2f}"

                row_data["Closing"] = f"{balance_val:.2f}"
                # Deliberately DO NOT pass cr_dr through — smart OCR has
                # already placed the amount in the correct column based on
                # balance-chain delta. _ingest_row's CrDr-override logic
                # would otherwise flip direction on rows where the OCR
                # misread the marker.
                row_data["CrDr"] = ""
                current_txn = _ingest_row(
                    row_data, date_patterns, all_txns,
                    current_txn_ref=[current_txn])

    if current_txn:
        all_txns.append(current_txn)

    # Statement Summary cross-check
    summary = _read_summary_block(None, page_texts)
    opening_balance = summary.get("opening", 0.0) or 0.0

    return all_txns, opening_balance, summary


def _ingest_row(row_data, date_patterns, all_txns, current_txn_ref):
    """Helper: take a row_data dict, decide if it starts a new txn or is a
    continuation, and append/update all_txns accordingly. Returns the
    possibly-updated current_txn (also stored on .last_current for the grid
    path which can't use Python list mutation as cleanly).
    """
    current_txn = current_txn_ref[0] if current_txn_ref else None

    date_str = (row_data.get("Date") or "").replace("\n", " ").strip()
    date_str = re.sub(r"\s+", " ", date_str)
    # Try the raw string first — numeric-month dates (DD-MM-YYYY) break
    # _ocr_fix_date_chars, which assumes DD-MMM-YYYY (alphabetic month).
    formatted_date = _parse_date(date_str, date_patterns)
    if not formatted_date and date_str:
        repaired = _ocr_fix_date_chars(date_str)
        formatted_date = _parse_date(repaired, date_patterns)
    # If still no match, try per-token scan with both raw and repaired
    if not formatted_date and date_str:
        for tok in date_str.split():
            formatted_date = _parse_date(tok, date_patterns)
            if not formatted_date:
                formatted_date = _parse_date(
                    _ocr_fix_date_chars(tok), date_patterns)
            if formatted_date:
                break

    def _num(s):
        if not s:
            return 0.0
        s = re.sub(r"[^\d.,\-]", "", s.strip())
        if not s or s == "-":
            return 0.0
        # Multi-dot Indian amount fix: "4.50.124.27" → "4,50,124.27"
        if s.count(".") >= 2:
            last = s.rfind(".")
            s = s[:last].replace(".", ",") + s[last:]
        return parse_amount(s)

    w = _num(row_data.get("Withdrawal", ""))
    d = _num(row_data.get("Deposit", ""))
    cb = _num(row_data.get("Closing", ""))
    cr_dr = (row_data.get("CrDr") or "").upper()

    # If only one amount column is filled and a CR/DR marker is present,
    # use the marker to decide direction.
    if cr_dr and (w or d) and not (w and d):
        amt = w or d
        if "CR" in cr_dr and "DR" not in cr_dr:
            w, d = 0.0, amt
        elif "DR" in cr_dr:
            w, d = amt, 0.0

    if formatted_date:
        if current_txn:
            all_txns.append(current_txn)
        current_txn = {
            "Date": formatted_date,
            "Narration": row_data.get("Narration", "").strip(),
            "Chq_Ref": (row_data.get("Chq_Ref") or "").strip(),
            "Withdrawal": w,
            "Deposit": d,
            "Closing_Balance": cb,
        }
    elif current_txn:
        # Continuation row — extend narration, fill empty fields
        narr = (row_data.get("Narration") or "").strip()
        if narr:
            current_txn["Narration"] = (
                (current_txn.get("Narration") or "") + " " + narr
            ).strip()
        if current_txn["Withdrawal"] == 0 and w:
            current_txn["Withdrawal"] = w
        if current_txn["Deposit"] == 0 and d:
            current_txn["Deposit"] = d
        if cb:
            current_txn["Closing_Balance"] = cb
        ref = (row_data.get("Chq_Ref") or "").strip()
        if ref and not current_txn.get("Chq_Ref"):
            current_txn["Chq_Ref"] = ref

    current_txn_ref[0] = current_txn
    _ingest_row.last_current = current_txn
    return current_txn


_ingest_row.last_current = None


def _detect_table_grid(img_gray):
    """Detect table grid lines using OpenCV morphological operations.
    Returns (row_ys, col_xs) — sorted lists of Y and X positions of grid lines."""
    import cv2
    _, binary = cv2.threshold(img_gray, 180, 255, cv2.THRESH_BINARY_INV)

    # Detect horizontal lines (long horizontal structures)
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (80, 1))
    h_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, h_kernel)
    h_contours, _ = cv2.findContours(h_lines, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h_ys = sorted(set(cv2.boundingRect(c)[1] for c in h_contours if cv2.boundingRect(c)[2] > 200))

    # Detect vertical lines (long vertical structures)
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 40))
    v_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, v_kernel)
    v_contours, _ = cv2.findContours(v_lines, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    v_xs = sorted(set(cv2.boundingRect(c)[0] for c in v_contours if cv2.boundingRect(c)[3] > 50))

    # Merge close lines (within threshold px)
    def merge_close(vals, threshold=15):
        if not vals:
            return vals
        merged = [vals[0]]
        for v in vals[1:]:
            if v - merged[-1] > threshold:
                merged.append(v)
        return merged

    h_ys = merge_close(h_ys, 15)
    v_xs = merge_close(v_xs, 15)

    # Remove columns that create very narrow cells (< min_col_width px)
    # These are sub-dividers inside date columns, not real column boundaries
    min_col_width = 150
    if len(v_xs) > 2:
        filtered = [v_xs[0]]
        for i in range(1, len(v_xs)):
            if v_xs[i] - filtered[-1] >= min_col_width:
                filtered.append(v_xs[i])
            # If this is the last column boundary, always keep it
            elif i == len(v_xs) - 1:
                filtered.append(v_xs[i])
        v_xs = filtered

    return h_ys, v_xs


def _extract_via_table_ocr(pdf_path, bank_config, progress_callback=None, pdf_password=None):
    """Extract transactions using OpenCV table detection + cell-by-cell OCR.
    This is much more reliable than full-page OCR because:
    - Table grid lines define exact cell boundaries
    - Each cell is OCR'd individually (small text region = higher accuracy)
    - No row clustering or column guessing needed
    """
    import cv2
    reader = get_ocr_reader()
    date_patterns = bank_config["date_patterns"]

    if progress_callback:
        progress_callback("Converting PDF to images...")

    images = convert_from_path(str(pdf_path), dpi=300, userpw=pdf_password)
    all_transactions = []
    current_txn = None

    # Column name mapping based on column index
    # Most bank statements: Date | Value Date | Cheque/Ref | Description | Debit | Credit | Balance
    # We'll auto-detect from header row

    # Track the "canonical" column positions from the first valid page.
    # Later pages (especially the last page with Statement Summary) may have
    # different grid structures — reuse the known-good columns for them.
    canonical_col_xs = None
    canonical_n_cols = 0

    for page_num, img_pil in enumerate(images):
        if progress_callback:
            progress_callback(f"Table detection page {page_num + 1}/{len(images)}...")

        # Convert PIL to OpenCV
        temp_path = APP_DIR / f"_temp_table_{page_num}.png"
        img_pil.save(str(temp_path))
        img = cv2.imread(str(temp_path))
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        # Detect table grid
        row_ys, col_xs = _detect_table_grid(gray)

        if len(row_ys) < 3 or len(col_xs) < 3:
            try:
                temp_path.unlink()
            except OSError:
                pass
            continue

        n_cols = len(col_xs) - 1

        # If grid detection found too many columns (>10), the page has a
        # complex layout (header tables, merged grids) that cell OCR can't
        # handle. Abort table OCR entirely to avoid wasting minutes on
        # hundreds of useless cell OCR calls.
        if n_cols > 10 and canonical_col_xs is None:
            try:
                temp_path.unlink()
            except OSError:
                pass
            if progress_callback:
                progress_callback(f"Page has {n_cols} cols (too complex for table OCR), skipping...")
            return [], 0.0, {}

        # Save canonical columns from first good page (usually 7 cols)
        if canonical_col_xs is None and 5 <= n_cols <= 8:
            canonical_col_xs = col_xs
            canonical_n_cols = n_cols

        # If this page has a different column count (e.g., last page with
        # Statement Summary table mixed in), use canonical columns instead
        if canonical_col_xs and n_cols != canonical_n_cols:
            col_xs = canonical_col_xs
            n_cols = canonical_n_cols

        if progress_callback:
            progress_callback(f"Cell OCR page {page_num + 1}/{len(images)} ({len(row_ys)-1} rows, {n_cols} cols)...")

        # OCR each cell
        stop_page = False
        for row_idx in range(len(row_ys) - 1):
            if stop_page:
                break

            y1, y2 = row_ys[row_idx], row_ys[row_idx + 1]
            if y2 - y1 < 15:
                continue

            row_cells = []
            for col_idx in range(n_cols):
                x1, x2 = col_xs[col_idx], col_xs[col_idx + 1]
                if x2 - x1 < 20:
                    row_cells.append("")
                    continue
                # Crop cell with padding to avoid grid lines
                pad = 4
                cell_img = img[y1+pad:y2-pad, x1+pad:x2-pad]
                if cell_img.size == 0:
                    row_cells.append("")
                    continue
                results = reader.readtext(cell_img, detail=0)
                cell_text = " ".join(results).strip() if results else ""
                row_cells.append(cell_text)

            # Skip empty rows and header rows
            if not any(row_cells):
                continue
            row_text = " ".join(row_cells).upper()
            if "TRANS" in row_text and "DATE" in row_text and ("DEBIT" in row_text or "CREDIT" in row_text):
                continue  # Header row
            # Stop processing when we hit summary/footer sections
            if any(kw in row_text for kw in ["STATEMENT SUMMARY", "EACH DEPOSITOR",
                                              "OPENING BALANCE", "TOTAL DEBIT",
                                              "TOTAL CREDIT", "END OF STATEMENT",
                                              "CLOSING BALANCE", "COMPUTER GENERATED",
                                              "ENDING BALANCE"]):
                stop_page = True
                break  # Stop processing this page — we've hit the summary

            # Map cells to fields based on column count and position
            # For Bandhan Bank and similar: 7 columns
            #   0=Trans Date, 1=Value Date, 2=Cheque, 3=Description,
            #   4=Debits, 5=Credits, 6=Balance
            # For 5-column tables: Date, Description, Debit, Credit, Balance

            date_str = ""
            narration = ""
            chq_ref = ""
            withdrawal_str = ""
            deposit_str = ""
            closing_str = ""

            if n_cols >= 7:
                date_str = row_cells[0] if len(row_cells) > 0 else ""
                chq_ref = row_cells[2] if len(row_cells) > 2 else ""
                narration = row_cells[3] if len(row_cells) > 3 else ""
                withdrawal_str = row_cells[4] if len(row_cells) > 4 else ""
                deposit_str = row_cells[5] if len(row_cells) > 5 else ""
                closing_str = row_cells[6] if len(row_cells) > 6 else ""
            elif n_cols >= 5:
                date_str = row_cells[0] if len(row_cells) > 0 else ""
                narration = row_cells[1] if len(row_cells) > 1 else ""
                withdrawal_str = row_cells[2] if len(row_cells) > 2 else ""
                deposit_str = row_cells[3] if len(row_cells) > 3 else ""
                closing_str = row_cells[4] if len(row_cells) > 4 else ""

            # Clean and normalize the date
            date_str = date_str.replace("\n", " ").strip()
            date_str = re.sub(r"\s+", " ", date_str)
            # Fix OCR date artifacts: "16-APR- 2025" → "16-APR-2025"
            date_str = re.sub(r"(\d{2}-[A-Za-z]{3})-?\s+(\d{4})", r"\1-\2", date_str)
            # Also try OCR character fixes
            date_str = _ocr_fix_date_chars(date_str)

            # Try to parse date
            formatted_date = _parse_date(date_str, date_patterns)
            if not formatted_date:
                # Try extracting date from mixed text (e.g., "2025 02-JUN")
                words = date_str.split()
                for w_i in range(len(words)):
                    for w_j in range(w_i + 1, min(w_i + 4, len(words) + 1)):
                        combo = "-".join(words[w_i:w_j]) if w_j - w_i == 1 else " ".join(words[w_i:w_j])
                        combo = re.sub(r"(\d{2}-[A-Za-z]{3})-?\s+(\d{4})", r"\1-\2", combo)
                        combo = _ocr_fix_date_chars(combo)
                        formatted_date = _parse_date(combo, date_patterns)
                        if formatted_date:
                            break
                    if formatted_date:
                        break

            # Clean amounts — handle OCR artifacts in Indian number format
            def clean_amount(s):
                if not s:
                    return 0.0
                s = s.strip()
                # Remove spaces, stray letters, currency symbols
                s = re.sub(r"[^\d.,\-]", "", s)
                if not s or s == "-":
                    return 0.0
                # Handle OCR reading commas as dots in Indian format:
                # "4.50.124.27" should be "4,50,124.27" = 450124.27
                # "500.000.00" should be "500,000.00" = 500000.00
                # Rule: if multiple dots exist, the LAST dot is the decimal,
                # all previous dots are comma-substitutes
                dot_count = s.count(".")
                if dot_count >= 2:
                    last_dot = s.rfind(".")
                    before_decimal = s[:last_dot].replace(".", ",")
                    after_decimal = s[last_dot:]
                    s = before_decimal + after_decimal
                val = parse_amount(s)
                return val

            withdrawal = clean_amount(withdrawal_str)
            deposit = clean_amount(deposit_str)
            closing = clean_amount(closing_str)

            if formatted_date:
                # New transaction
                if current_txn:
                    all_transactions.append(current_txn)
                current_txn = {
                    "Date": formatted_date,
                    "Narration": narration,
                    "Chq_Ref": chq_ref,
                    "Withdrawal": withdrawal,
                    "Deposit": deposit,
                    "Closing_Balance": closing,
                }
            elif current_txn:
                # Continuation row — append narration
                if narration:
                    current_txn["Narration"] += " " + narration
                if current_txn["Withdrawal"] == 0 and withdrawal > 0:
                    current_txn["Withdrawal"] = withdrawal
                if current_txn["Deposit"] == 0 and deposit > 0:
                    current_txn["Deposit"] = deposit
                if closing > 0:
                    current_txn["Closing_Balance"] = closing

        try:
            temp_path.unlink()
        except OSError:
            pass

    if current_txn:
        all_transactions.append(current_txn)

    # Extract statement summary from last page blocks (if any summary rows were found)
    summary_data = {}

    return all_transactions, 0.0, summary_data


def _extract_via_ocr(pdf_path, bank_config, progress_callback=None, pdf_password=None):
    """Extract transactions using full-page OCR (fallback for PDFs without table grids).

    Prefers Tesseract (faster and more accurate on Indian-format decimals) when
    available; falls back to EasyOCR otherwise.
    """
    use_tesseract = _is_tesseract_available()
    if not use_tesseract:
        reader = get_ocr_reader()
    col_boundaries = bank_config["col_boundaries"]
    header_y_min = bank_config["header_y_min"]
    summary_keywords = bank_config["summary_keywords"]
    header_texts = bank_config["header_texts"]
    date_patterns = bank_config["date_patterns"]

    if progress_callback:
        engine = "Tesseract" if use_tesseract else "EasyOCR"
        progress_callback(f"Converting PDF to images (OCR engine: {engine})...")

    images = convert_from_path(str(pdf_path), dpi=300, userpw=pdf_password)
    all_transactions = []
    current_txn = None
    ob_from_page1 = 0.0  # Opening Balance captured from page 1 "Opening Balance" row

    for page_num, img in enumerate(images):
        if progress_callback:
            progress_callback(f"OCR processing page {page_num + 1}/{len(images)}...")

        temp_path = APP_DIR / f"_temp_page_{page_num}.png"
        img.save(str(temp_path))
        if use_tesseract:
            blocks = _ocr_page_tesseract(temp_path)
        else:
            blocks = _ocr_page(temp_path, reader)
        try:
            temp_path.unlink()
        except OSError:
            pass

        # Scan the full page (before header_y_min filter) for a top
        # "Opening Balance" panel — some banks (e.g., Indian Bank scanned
        # statements) print a mini-summary at the top of page 1 with the
        # OB amount. The panel text sits above the transaction table so
        # would otherwise be stripped by header_y_min.
        if page_num == 0 and ob_from_page1 == 0:
            AMOUNT_RE = re.compile(r"^[\d,]+\.\d{2}$")
            for b in blocks:
                if "OPENING" not in b["text"].upper():
                    continue
                # Look right on the same line for an amount token
                same_line = [nb for nb in blocks
                             if abs(nb["y"] - b["y"]) <= 20 and nb["x"] > b["x"]]
                for nb in sorted(same_line, key=lambda x: x["x"]):
                    if AMOUNT_RE.match(nb["text"].strip()):
                        val = parse_amount(nb["text"])
                        if val > 0:
                            ob_from_page1 = val
                            break
                if ob_from_page1:
                    break

        txn_blocks = [b for b in blocks if b["y"] > header_y_min]

        summary_y = float("inf")
        for b in txn_blocks:
            if any(kw in b["text"] for kw in summary_keywords):
                # Summary labels ("GRAND TOTAL", "Abbreviations Used") often
                # sit slightly BELOW their amounts on the same physical row
                # (different font baselines). Subtract a one-row-height
                # margin so the totals row itself is also excluded.
                summary_y = min(summary_y, b["y"] - 120)
        txn_blocks = [b for b in txn_blocks if b["y"] < summary_y]

        txn_blocks = [b for b in txn_blocks
                      if not any(b["text"].strip().rstrip(".:_") in ht for ht in header_texts)]

        # Use date-anchored clustering when Tesseract is in effect — Tesseract
        # emits one block per word, and plain y-clustering merges adjacent
        # rows when narrations wrap. Date-anchored clustering uses the Date
        # column as the source of truth for row boundaries.
        if use_tesseract:
            rows = _cluster_rows_by_date_anchor(txn_blocks, col_boundaries, date_patterns)
            # rows[0] is the pre-row (before first date). Check page 1 for
            # Opening Balance.
            if page_num == 0 and ob_from_page1 == 0 and rows:
                pre_row = rows[0]
                pre_texts = " ".join(b["text"] for b in pre_row).upper()
                if ("OPENING" in pre_texts or "PPENING" in pre_texts):
                    # Find the balance amount in the pre-row's Closing column
                    for b in pre_row:
                        col = _assign_column(b["x_center"], col_boundaries)
                        if col == "Closing":
                            val = parse_amount(b["text"])
                            if val > 0:
                                ob_from_page1 = val
                                break
            rows = rows[1:]  # drop pre-row; it's not a transaction
        else:
            rows = _cluster_rows(txn_blocks)

        # Merge rows with split dates (e.g., Bandhan Bank: "DD-MMM-" + "YYYY")
        # OCR may read "16-OCT-" or "16-OCT -" (with extra space before dash)
        PARTIAL_DATE_RE = re.compile(r"^\d{2}-[A-Za-z]{3}\s*-$")
        YEAR_RE = re.compile(r"^\d{4}$")
        merged_rows = []
        i_row = 0
        while i_row < len(rows):
            row_blocks = rows[i_row]
            date_blocks = [b for b in row_blocks
                           if _assign_column(b["x_center"], col_boundaries) in ("Date", "Value_Dt")]
            has_partial = any(PARTIAL_DATE_RE.match(b["text"].strip()) for b in date_blocks)

            if has_partial and i_row + 1 < len(rows):
                next_row = rows[i_row + 1]
                next_date_blocks = [b for b in next_row
                                    if _assign_column(b["x_center"], col_boundaries) in ("Date", "Value_Dt")]
                year_blocks = [b for b in next_date_blocks if YEAR_RE.match(b["text"].strip())]

                if year_blocks:
                    year = year_blocks[0]["text"].strip()
                    # Append year to partial dates, normalizing spaces
                    for b in date_blocks:
                        if PARTIAL_DATE_RE.match(b["text"].strip()):
                            # Normalize: "16-OCT -" → "16-OCT-", then append year
                            clean = re.sub(r"\s*-$", "-", b["text"].strip())
                            b["text"] = clean + year
                    # Merge non-year blocks from next row into current row
                    for b in next_row:
                        if not YEAR_RE.match(b["text"].strip()):
                            row_blocks.append(b)
                    merged_rows.append(row_blocks)
                    i_row += 2
                    continue

            merged_rows.append(row_blocks)
            i_row += 1

        for row_blocks in merged_rows:
            row_data = {}
            narration_parts = []

            for block in sorted(row_blocks, key=lambda b: b["x"]):
                col = _assign_column(block["x_center"], col_boundaries)
                if col == "Narration":
                    narration_parts.append(block["text"])
                elif col:
                    if col in row_data:
                        row_data[col] += " " + block["text"]
                    else:
                        row_data[col] = block["text"]

            if narration_parts:
                row_data["Narration"] = " ".join(narration_parts)

            date_str = row_data.get("Date", "").strip()
            formatted_date = _parse_date(date_str, date_patterns)

            if formatted_date:
                if current_txn:
                    all_transactions.append(current_txn)
                current_txn = {
                    "Date": formatted_date,
                    "Narration": row_data.get("Narration", ""),
                    "Chq_Ref": row_data.get("Chq_Ref", ""),
                    "Withdrawal": parse_amount(row_data.get("Withdrawal", "")),
                    "Deposit": parse_amount(row_data.get("Deposit", "")),
                    "Closing_Balance": parse_amount(row_data.get("Closing", "")),
                }
            elif current_txn:
                if row_data.get("Narration"):
                    current_txn["Narration"] += " " + row_data["Narration"]
                if current_txn["Withdrawal"] == 0 and row_data.get("Withdrawal"):
                    current_txn["Withdrawal"] = parse_amount(row_data["Withdrawal"])
                if current_txn["Deposit"] == 0 and row_data.get("Deposit"):
                    current_txn["Deposit"] = parse_amount(row_data["Deposit"])
                if row_data.get("Closing"):
                    current_txn["Closing_Balance"] = parse_amount(row_data["Closing"])
            elif page_num == 0 and ob_from_page1 == 0:
                # Page 1 "Opening Balance" row has no date — capture its balance
                # as the statement's opening balance. The word "Balance" may have
                # been filtered as a header word, so match on "Opening" alone
                # (with OCR-variant spellings like "ppening" when the leading O
                # is dropped).
                narr_up = (row_data.get("Narration", "") or "").upper()
                if ("OPENING" in narr_up or "PPENING" in narr_up
                        or "OPFNING" in narr_up):
                    ob_val = parse_amount(row_data.get("Closing", ""))
                    if ob_val > 0:
                        ob_from_page1 = ob_val

    if current_txn:
        all_transactions.append(current_txn)

    # ── Extract Statement Summary from last page as ground truth ──
    # Scan ALL blocks from the last page (including summary area) for
    # Opening Balance, Closing Balance, Total Debits, Total Credits.
    summary_data = {}
    if images:
        last_page_idx = len(images) - 1
        temp_path = APP_DIR / f"_temp_page_last.png"
        images[last_page_idx].save(str(temp_path))
        if use_tesseract:
            last_blocks = _ocr_page_tesseract(temp_path)
        else:
            last_blocks = _ocr_page(temp_path, reader)
        try:
            temp_path.unlink()
        except OSError:
            pass

        # Sort by Y position and look for summary keywords and amounts
        last_blocks_sorted = sorted(last_blocks, key=lambda b: (b["y"], b["x"]))
        AMOUNT_RE = re.compile(r"^[\d,]+\.\d{2}$")
        for idx, block in enumerate(last_blocks_sorted):
            text_upper = block["text"].upper()
            # Look for amounts that follow summary keywords
            if "CLOSING" in text_upper and "BALANCE" in text_upper:
                # Find the next amount after this keyword
                for nb in last_blocks_sorted[idx + 1: idx + 5]:
                    clean = nb["text"].strip().replace(",", "")
                    try:
                        val = float(clean)
                        if val > 0:
                            summary_data["closing_balance"] = val
                            break
                    except ValueError:
                        continue
            elif "OPENING" in text_upper and "BALANCE" in text_upper:
                for nb in last_blocks_sorted[idx + 1: idx + 5]:
                    clean = nb["text"].strip().replace(",", "")
                    try:
                        val = float(clean)
                        if val > 0:
                            summary_data["opening_balance"] = val
                            break
                    except ValueError:
                        continue

    # If summary gave us opening balance, prefer it; otherwise use page-1 row.
    final_ob = summary_data.get("opening_balance") or ob_from_page1

    # ── Balance-chain reconstruction & validation ──
    # On low-quality scans Tesseract often misses the narrow Debit/Credit
    # amount tokens, or misreads them (e.g. "2.60" as "11"), while cleanly
    # reading the Closing Balance column (balances live on their own line
    # with no adjacent text). Use consecutive Closing Balances as ground
    # truth: for each row compute diff = curr_cb - prev_cb and
    #   • fill Withdrawal/Deposit when both are zero,
    #   • overwrite Withdrawal/Deposit when the existing values don't
    #     reconcile with diff (tolerance 1.00 for OCR rounding).
    # Also drop "summary-panel leaks" — the mini-panel at the bottom of
    # the last page reads "Balance 0.00" which can collapse into the last
    # txn row with huge W/D equal to the statement's grand totals.
    if all_transactions and final_ob:
        prev_cb = final_ob
        cleaned = []
        for idx, t in enumerate(all_transactions):
            cb = t.get("Closing_Balance") or 0.0
            w = t.get("Withdrawal") or 0.0
            d = t.get("Deposit") or 0.0

            is_last = (idx == len(all_transactions) - 1)

            # Summary-panel leak: huge W/D on the LAST row indicates the
            # statement's grand-total amounts bled in from the summary
            # panel below. Zero them out and trust the balance chain to
            # fill the real amount. Keep the row because CB (e.g. 0.00)
            # typically IS the real closing balance.
            if is_last and (w > 1_00_000 or d > 1_00_000) and abs(prev_cb) < max(w, d) * 0.5:
                w = 0.0
                d = 0.0
                t["Withdrawal"] = 0.0
                t["Deposit"] = 0.0

            # Always compare against balance chain (cb==0 is a valid CB
            # too for fully-drawn-down accounts).
            if cb or is_last:
                diff = round(cb - prev_cb, 2)
                reported = round(d - w, 2)
                if abs(diff - reported) > 1.0:
                    # Amounts don't reconcile with balance chain — trust
                    # balances and rewrite W/D from diff.
                    if diff > 0:
                        t["Deposit"] = diff
                        t["Withdrawal"] = 0.0
                    elif diff < 0:
                        t["Withdrawal"] = -diff
                        t["Deposit"] = 0.0
                    else:
                        t["Withdrawal"] = 0.0
                        t["Deposit"] = 0.0

            cleaned.append(t)
            prev_cb = cb if cb else prev_cb
        all_transactions = cleaned

    return all_transactions, final_ob, summary_data


def extract_bank_account_number(file_path, pdf_password=None):
    """Extract a labelled, unmasked account number from statement text or first-page OCR."""
    account_pattern = re.compile(
        r"\b(?:account\s*(?:no\.?|number|#)|a\s*/\s*c\s*(?:no\.?|number|#)|acct\s*(?:no\.?|number|#))"
        r"\s*[:#-]?\s*([0-9Xx* -]{6,32})",
        re.IGNORECASE,
    )

    def find_number(text):
        for line in text.splitlines():
            match = account_pattern.search(line)
            if not match:
                continue
            value = match.group(1).strip()
            digits = re.sub(r"\D", "", value)
            if value and re.fullmatch(r"[0-9 -]{6,32}", value) and 6 <= len(digits) <= 20:
                return digits
        return None

    path = Path(file_path)
    if path.suffix.lower() not in {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}:
        return None

    text = ""
    if path.suffix.lower() == ".pdf":
        try:
            import pdfplumber
            open_kwargs = {"password": pdf_password} if pdf_password else {}
            with pdfplumber.open(str(path), **open_kwargs) as pdf:
                text = "\n".join((page.extract_text() or "") for page in pdf.pages[:2])
        except (ImportError, OSError, ValueError):
            text = ""
    number = find_number(text)
    if number:
        return number

    try:
        if path.suffix.lower() == ".pdf":
            images = convert_from_path(str(path), dpi=200, first_page=1, last_page=1, userpw=pdf_password)
            image = images[0] if images else None
        else:
            from PIL import Image
            image = Image.open(path)
        if image is None:
            return None
        import numpy as np
        ocr_text = "\n".join(result[1] for result in get_ocr_reader().readtext(np.asarray(image)))
        return find_number(ocr_text)
    except (ImportError, OSError, ValueError, RuntimeError):
        return None


def detect_bank_from_pdf(file_path, pdf_password=None):
    """Detect the statement issuer from its first-page header."""
    try:
        import pdfplumber
        open_kwargs = {}
        if pdf_password:
            open_kwargs["password"] = pdf_password
        pdf = pdfplumber.open(str(file_path), **open_kwargs)
        text = ""
        pnb_text = ""
        if pdf.pages:
            page = pdf.pages[0]
            header = page.crop((0, 0, page.width, page.height * 0.25))
            text = (header.extract_text() or "").upper()
            pnb_header = page.crop((0, 0, page.width, page.height * 0.45))
            pnb_text = (pnb_header.extract_text() or "").upper()
        pdf.close()
    except Exception:
        return None  # can't read — skip detection

    if "PUNJAB NATIONAL BANK" in pnb_text or re.search(r"\bPUNB0[A-Z0-9]{6,}\b", pnb_text):
        return "PNB"

    # Bank detection patterns (keyword → bank_key)
    bank_patterns = [
        # Order matters: more specific bank names first to avoid false matches
        # (e.g., "HDFC BANK" appears in NEFT narrations of other banks, and
        # "ICICI BANK" appears in MOST other banks' NEFT/UPI narrations too,
        # so ICICI must be checked BEFORE HDFC/SBI/AXIS/etc.)
        (["FEDERAL BANK", "FDRL0", "FEDERAL BANK LTD"], "FEDERAL"),
        (["BANDHAN BANK", "BDBL0", "BANDHAN"], "BANDHAN"),
        (["UTTAR PRADESH GRAMIN BANK", "UP GRAMIN BANK", "BARODARRB"], "UPGB"),
        (["BANK OF BARODA", "BARB0", "BOB WORLD", "BOB INTERNET"], "BOB"),
        (["PUNJAB NATIONAL BANK", "PUNB0"], "PNB"),
        (["INDIAN BANK", "IDIB0", "ALLAHABAD"], "INDIAN"),
        (["INDUSIND BANK", "INDB0", "INDUSIND"], "INDUSIND"),
        (["CANARA BANK", "CNRB0", "SYNDICATE"], "CANARA"),
        (["IDFC FIRST", "IDFB0", "IDFC FIRST BANK"], "IDFC"),
        # ICICI must precede AXIS/SBI/HDFC. The "Your Base Branch: ICICI
        # BANK LIMITED" and "ICIC0" IFSC prefix only ever appear on actual
        # ICICI statements — they do NOT turn up in other banks' narration
        # fields (which might mention "ICICI BANK" in passing).
        (["YOUR BASE BRANCH: ICICI BANK LIMITED", "ICIC0",
          "STATEMENT OF TRANSACTIONS IN SAVING ACCOUNT"], "ICICI"),
        (["AXIS BANK", "UTIB0", "AXISBANK"], "AXIS"),
        (["STATE BANK OF INDIA", "SBIN0", "SBI "], "SBI"),
        (["HDFC BANK", "HDFC0", "HDFCBANK"], "HDFC"),
    ]

    for keywords, bank_key in bank_patterns:
        for kw in keywords:
            if kw in text:
                return bank_key

    # If the header is vector artwork rather than text, try OCR on that area.
    if not text.strip():
        try:
            images = convert_from_path(str(file_path), dpi=150, first_page=1, last_page=1,
                                       userpw=pdf_password)
            reader = get_ocr_reader()
            temp_path = Path(file_path).parent / "_temp_detect.png"
            img = images[0]
            crop_height = int(img.size[1] * 0.25)
            img_cropped = img.crop((0, 0, img.size[0], crop_height))
            img_cropped.save(str(temp_path))
            results = reader.readtext(str(temp_path))
            try:
                temp_path.unlink()
            except OSError:
                pass
            ocr_text = " ".join(r[1] for r in results).upper()
            for keywords, bank_key in bank_patterns:
                for kw in keywords:
                    if kw in ocr_text:
                        return bank_key
        except Exception:
            pass

    return None


def _detect_file_type(file_path, progress_callback=None):
    """Detect file type and properties. Returns dict with type info."""
    path = Path(file_path)
    ext = path.suffix.lower()
    info = {
        "extension": ext,
        "is_image": ext in (".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp"),
        "is_pdf": ext == ".pdf",
        "is_encrypted": False,
        "is_scanned": False,
        "has_text": False,
    }

    if info["is_image"]:
        if progress_callback:
            progress_callback(f"Detected image file ({ext}). Will use OCR.")
        return info

    if info["is_pdf"]:
        # Check if encrypted
        try:
            import pdfplumber
            pdf = pdfplumber.open(str(file_path))
            pdf.close()
            info["is_encrypted"] = False
        except Exception:
            info["is_encrypted"] = True

        # Check if text-extractable (not scanned)
        if not info["is_encrypted"]:
            try:
                import pdfplumber
                pdf = pdfplumber.open(str(file_path))
                # Check first 3 pages for text
                text_found = False
                for page in pdf.pages[:3]:
                    text = page.extract_text()
                    if text and len(text.strip()) > 50:
                        text_found = True
                        break
                pdf.close()
                info["has_text"] = text_found
                info["is_scanned"] = not text_found
            except Exception:
                info["is_scanned"] = True

        status = "PDF"
        if info["is_encrypted"]:
            status += " (password-protected)"
        if info["is_scanned"]:
            status += " (scanned/image — will use OCR)"
        elif info["has_text"]:
            status += " (digital — fast text extraction)"
        if progress_callback:
            progress_callback(f"Detected: {status}")

    return info


def _extract_from_image(image_path, bank_config, progress_callback=None):
    """Extract transactions from an image file using OCR."""
    from PIL import Image

    reader = get_ocr_reader()
    col_boundaries = bank_config["col_boundaries"]
    header_y_min = bank_config.get("header_y_min", 0)
    header_texts = bank_config.get("header_texts", set())
    date_patterns = bank_config["date_patterns"]

    if progress_callback:
        progress_callback("OCR processing image...")

    # Convert image to standard format for OCR
    img = Image.open(str(image_path))
    temp_path = Path(image_path).parent / "_temp_ocr_image.png"
    img.save(str(temp_path), "PNG")

    blocks = _ocr_page(temp_path, reader)
    try:
        temp_path.unlink()
    except OSError:
        pass

    # Use same OCR processing as PDF pages
    txn_blocks = [b for b in blocks if b["y"] > header_y_min]
    txn_blocks = [b for b in txn_blocks
                  if not any(b["text"].strip().rstrip(".:_") in ht for ht in header_texts)]

    rows = _cluster_rows(txn_blocks)
    all_transactions = []
    current_txn = None

    for row_blocks in rows:
        row_data = {}
        narration_parts = []
        for block in sorted(row_blocks, key=lambda b: b["x"]):
            col = _assign_column(block["x_center"], col_boundaries)
            if col == "Narration":
                narration_parts.append(block["text"])
            elif col:
                if col in row_data:
                    row_data[col] += " " + block["text"]
                else:
                    row_data[col] = block["text"]
        if narration_parts:
            row_data["Narration"] = " ".join(narration_parts)

        date_str = row_data.get("Date", "").strip()
        formatted_date = _parse_date(date_str, date_patterns)

        if formatted_date:
            if current_txn:
                all_transactions.append(current_txn)
            current_txn = {
                "Date": formatted_date,
                "Narration": row_data.get("Narration", ""),
                "Chq_Ref": row_data.get("Chq_Ref", ""),
                "Withdrawal": parse_amount(row_data.get("Withdrawal", "")),
                "Deposit": parse_amount(row_data.get("Deposit", "")),
                "Closing_Balance": parse_amount(row_data.get("Closing", "")),
            }
        elif current_txn:
            if row_data.get("Narration"):
                current_txn["Narration"] += " " + row_data["Narration"]
            if current_txn["Withdrawal"] == 0 and row_data.get("Withdrawal"):
                current_txn["Withdrawal"] = parse_amount(row_data["Withdrawal"])
            if current_txn["Deposit"] == 0 and row_data.get("Deposit"):
                current_txn["Deposit"] = parse_amount(row_data["Deposit"])

    if current_txn:
        all_transactions.append(current_txn)

    if progress_callback:
        progress_callback(f"OCR found {len(all_transactions)} transactions from image.")

    return all_transactions, 0.0


def extract_transactions(file_path, bank_config, progress_callback=None, pdf_password=None):
    """Extract transactions from any supported file (PDF, image, scanned PDF)."""
    # Step 0: Detect file type
    file_info = _detect_file_type(file_path, progress_callback)

    opening_balance = 0.0
    ocr_summary = {}  # Statement Summary data from last page (ground truth)

    # Check for bank-specific parsers first
    bank_key = bank_config.get("_key", "")
    # Find the bank key from config
    for k, v in BANK_CONFIGS.items():
        if v is bank_config:
            bank_key = k
            break

    if bank_key == "PNB" and file_info["is_pdf"] and not file_info.get("is_scanned"):
        all_transactions, opening_balance = _extract_pnb(
            file_path, progress_callback, pdf_password
        )
        if not all_transactions:
            raise ValueError("Punjab National Bank parser found 0 transactions.")

    elif bank_key == "BOB" and file_info["is_pdf"]:
        # Bank of Baroda has a unique format — use dedicated parser
        all_transactions, opening_balance = _extract_bob(file_path, progress_callback, pdf_password)

    elif bank_key == "UPGB" and file_info["is_pdf"] and not file_info.get("is_scanned"):
        all_transactions, opening_balance = _extract_upgb(file_path, progress_callback, pdf_password)
        if not all_transactions:
            raise ValueError("Uttar Pradesh Gramin Bank parser found 0 transactions.")

    elif bank_key == "HDFC" and file_info["is_pdf"]:
        # HDFC has single-space-delimited columns where the Chq./Ref.No.
        # sits between the narration and the value date. The generic line
        # parser collapses narration + chq_ref into narration. It also mis-
        # attributes page-2 header lines (address, IFSC/MICR) as continuations
        # of the last txn on the previous page. Use the dedicated HDFC parser
        # that per-page trims the header/footer and splits Chq_Ref via regex.
        try:
            all_transactions, opening_balance = _extract_hdfc(
                file_path, progress_callback, pdf_password)
            if not all_transactions:
                raise ValueError("HDFC parser found 0 transactions")
            if progress_callback:
                progress_callback(
                    f"HDFC parser found {len(all_transactions)} transactions.")
        except Exception as e:
            if progress_callback:
                progress_callback(f"HDFC parser failed ({e}), "
                                  "falling back to generic text extraction...")
            txns, ob = _extract_via_pdfplumber(
                file_path, bank_config, progress_callback, pdf_password)
            if txns:
                all_transactions, opening_balance = txns, ob
            else:
                if progress_callback:
                    progress_callback("Generic text failed, using OCR...")
                ocr_result = _extract_via_ocr(
                    file_path, bank_config, progress_callback, pdf_password)
                all_transactions = ocr_result[0]
                opening_balance = ocr_result[1]
                ocr_summary = ocr_result[2] if len(ocr_result) > 2 else {}

    elif bank_key == "CANARA" and file_info["is_pdf"]:
        # Use the statement's own date and amount headers when available,
        # retaining fixed positions for older layouts. SOD balances may be negative.
        try:
            all_transactions, opening_balance = _extract_canara(
                file_path, progress_callback, pdf_password)
            if not all_transactions:
                raise ValueError("Canara positional parser found 0 transactions")
            if progress_callback:
                progress_callback(
                    f"Canara positional parser found {len(all_transactions)} transactions.")
        except Exception as e:
            if progress_callback:
                progress_callback(f"Canara positional parser failed ({e}), "
                                  "falling back to generic text extraction...")
            txns, ob = _extract_via_pdfplumber(
                file_path, bank_config, progress_callback, pdf_password)
            if txns:
                all_transactions, opening_balance = txns, ob
            else:
                if progress_callback:
                    progress_callback("Generic text failed, using OCR...")
                ocr_result = _extract_via_ocr(
                    file_path, bank_config, progress_callback, pdf_password)
                all_transactions = ocr_result[0]
                opening_balance = ocr_result[1]
                ocr_summary = ocr_result[2] if len(ocr_result) > 2 else {}

    elif bank_key == "ICICI" and file_info["is_pdf"] and not file_info.get("is_scanned"):
        # ICICI text PDFs use a 595pt-wide positional layout with amount
        # columns that are only ~60pt wide each (Withdrawal / Deposit /
        # Balance). Line-based parsing can't tell W from D because the
        # generic parser sees just "<amount> <balance>" regardless of
        # which column was filled. The dedicated parser reads word
        # x-positions directly to route each amount into the right field.
        try:
            all_transactions, opening_balance = _extract_icici(
                file_path, progress_callback, pdf_password)
            if not all_transactions:
                raise ValueError("ICICI positional parser found 0 transactions")
            if progress_callback:
                progress_callback(
                    f"ICICI positional parser found "
                    f"{len(all_transactions)} transactions.")
        except Exception as e:
            if progress_callback:
                progress_callback(f"ICICI positional parser failed ({e}), "
                                  "falling back to generic text extraction...")
            txns, ob = _extract_via_pdfplumber(
                file_path, bank_config, progress_callback, pdf_password)
            if txns:
                all_transactions, opening_balance = txns, ob
            else:
                if progress_callback:
                    progress_callback("Generic text failed, using OCR...")
                ocr_result = _extract_via_ocr(
                    file_path, bank_config, progress_callback, pdf_password)
                all_transactions = ocr_result[0]
                opening_balance = ocr_result[1]
                ocr_summary = ocr_result[2] if len(ocr_result) > 2 else {}

    elif bank_key == "SBI" and file_info["is_pdf"]:
        # SBI's text PDFs need positional extraction: Debit/Credit/Balance
        # columns have fixed x-positions and line-based parsing mis-assigns
        # them (especially for lakh-range amounts where the balance baseline
        # shifts off the credit baseline). Try the dedicated parser first,
        # fall back to generic text / OCR if it yields nothing.
        try:
            all_transactions, opening_balance = _extract_sbi(
                file_path, progress_callback, pdf_password)
            if not all_transactions:
                raise ValueError("SBI positional parser found 0 transactions")
            if progress_callback:
                progress_callback(
                    f"SBI positional parser found {len(all_transactions)} transactions.")
        except Exception as e:
            if progress_callback:
                progress_callback(f"SBI positional parser failed ({e}), "
                                  "falling back to generic text extraction...")
            txns, ob = _extract_via_pdfplumber(
                file_path, bank_config, progress_callback, pdf_password)
            if txns:
                all_transactions, opening_balance = txns, ob
            else:
                if progress_callback:
                    progress_callback("Generic text failed, using OCR...")
                ocr_result = _extract_via_ocr(
                    file_path, bank_config, progress_callback, pdf_password)
                all_transactions = ocr_result[0]
                opening_balance = ocr_result[1]
                ocr_summary = ocr_result[2] if len(ocr_result) > 2 else {}

    # Step 1: Image files → OCR directly
    elif file_info["is_image"]:
        all_transactions, opening_balance = _extract_from_image(file_path, bank_config, progress_callback)

    # Step 2: PDF files → try text extraction, fall back to OCR
    elif file_info["is_pdf"]:
        # Try pdfplumber first (fast, accurate for digital PDFs)
        try:
            if progress_callback:
                progress_callback("Trying text-based extraction...")
            txns, ob = _extract_via_pdfplumber(file_path, bank_config, progress_callback, pdf_password)
            if len(txns) >= 1:
                if progress_callback:
                    progress_callback(f"Text extraction found {len(txns)} transactions.")
                all_transactions = txns
                opening_balance = ob
            else:
                raise ValueError("No transactions found via text extraction")
        except Exception as e:
            if progress_callback:
                progress_callback(f"Text extraction failed ({e}), using OCR...")

            # ── Scanned PDF routing ──
            # When the file-type detector flags the PDF as scanned, prefer
            # the new smart OCR pipeline: image preprocessing + dynamic
            # column detection + OpenCV grid detection + summary cross-check.
            # This is isolated from the legacy OCR path below; if it returns
            # zero transactions, we fall back to the original behaviour.
            all_transactions = []
            opening_balance = 0.0
            ocr_summary = {}
            used_smart_ocr = False

            if file_info.get("is_scanned"):
                try:
                    if progress_callback:
                        progress_callback(
                            "Using smart OCR pipeline (scanned PDF)...")
                    smart_txns, smart_ob, smart_sum = _extract_via_smart_ocr(
                        file_path, bank_config, progress_callback, pdf_password)
                    if smart_txns:
                        all_transactions = smart_txns
                        opening_balance = smart_ob
                        ocr_summary = smart_sum or {}
                        used_smart_ocr = True
                        if progress_callback:
                            progress_callback(
                                f"Smart OCR found {len(smart_txns)} "
                                f"transactions.")
                except Exception as smart_exc:
                    if progress_callback:
                        progress_callback(
                            f"Smart OCR failed ({smart_exc}), falling back "
                            "to legacy OCR...")

            if not used_smart_ocr:
                # For banks with simple table grids (like Bandhan: 7 cols), try
                # table OCR first. For complex layouts (like Federal: 15+ cols),
                # skip straight to full-page OCR to save time.
                used_table_ocr = False
                if bank_key in ("BANDHAN",):
                    if progress_callback:
                        progress_callback("Trying table OCR (OpenCV)...")
                    ocr_result = _extract_via_table_ocr(file_path, bank_config, progress_callback, pdf_password)
                    all_transactions = ocr_result[0]
                    opening_balance = ocr_result[1]
                    ocr_summary = ocr_result[2] if len(ocr_result) > 2 else {}
                    if len(all_transactions) >= 1:
                        used_table_ocr = True
                        if progress_callback:
                            progress_callback(f"Table OCR found {len(all_transactions)} transactions.")

                if not used_table_ocr:
                    if progress_callback:
                        progress_callback("Using full-page OCR...")
                    ocr_result = _extract_via_ocr(file_path, bank_config, progress_callback, pdf_password)
                    all_transactions = ocr_result[0]
                    opening_balance = ocr_result[1]
                    ocr_summary = ocr_result[2] if len(ocr_result) > 2 else {}

    else:
        raise ValueError(f"Unsupported file type: {file_info['extension']}")

    # ── Step 0: Detect B/F (Balance Forward / Brought Forward) as opening balance ──
    # Many banks (Bandhan, SBI, etc.) include a B/F entry as the first "transaction"
    # This is actually the opening balance, not a real transaction.
    BF_KEYWORDS = ["B/F", "BIF", "BAL B/F", "BAL BF", "BALANCE B/F",
                   "BALANCE BROUGHT FORWARD", "BROUGHT FORWARD",
                   "BAL BROUGHT", "OPENING BAL", "OPENING BALANCE",
                   "PENING BALANCE"]  # OCR may misread "O" as empty
    if all_transactions and opening_balance == 0:
        first = all_transactions[0]
        narr_upper = first["Narration"].upper().strip()
        is_bf = any(kw in narr_upper for kw in BF_KEYWORDS)
        # Also check for very short narrations that are just "B/F" or "BIF" (OCR variants)
        if not is_bf and len(narr_upper) <= 5:
            is_bf = narr_upper in ("B/F", "BIF", "B/F.", "BF", "B\\F", "B /F")
        if is_bf:
            # Use the closing balance (or deposit amount) as the opening balance
            opening_balance = first["Closing_Balance"] or first["Deposit"] or 0.0
            all_transactions = all_transactions[1:]  # Remove B/F from transactions

    # ── Step 1: Narration-based debit/credit classification ──
    debit_keywords = [
        "NEFT DR", "NEFTDR", "RTGS DR", "IMPS DR", " DR-", "DR-SBIN",
        "DIRECT DEBIT", "DEBIT SWEEP", "DEBITSWEEP", "DEBIT-",
        "TRANSFER/DEBIT", "TRANSFER FOR FD",
        "CHQ PAID", "CHEQUE PAID", "INWARD CLEARING",
        "CASA DEBIT", "FOLIO AMT",
        "CHG INCL GST", "CHGINCLGST", "CASH CHG", "CASHCHG",
        "TXN CHGS", "TXNCHGS", "CHARGES",
        "A/C Keeping", "NACH", "EMI ",
        "_HLIC_", "_INST",
        "INT. ON SWCR", "INT.ONSWCR", "SWCR ON",
        "TO TRANSFER", "WDL TFR", "UPI/DR",  # SBI
        "DEBIT-CMP", "DEBIT SWEEP", "BY DEBIT CARD",
    ]
    credit_keywords = [
        "NEFT CR", "NEFTCR", "RTGS CR", "IMPS CR", " CR-",
        "CASH DEPOSIT", "CASHDEPOSIT", "DEPOSIT BY", "DEPOSITBY",
        "SWEEP-IN CREDIT", "SWEEPIN CREDIT", "SWEEP-INCREDIT", "SWEEPINCREDIT",
        "CREDIT-Chq", "CREDIT -", "CREDIT-",
        "INTEREST CREDIT", "INTERESTCREDIT",
        "MONTHLY INTEREST", "MONTHLYINTEREST",
        "INWARD CUSTOMER", "INWARD REMITTANCE",
        "DEP TFR", "UPI/CR", "TRANSFER CREDIT", "CREDIT INTEREST",
        "BULK POSTING",
        "BY TRANSFER", "CHEQUE DEPOSIT",  # SBI
    ]

    def _classify_narration(narration):
        upper = narration.upper()
        for kw in debit_keywords:
            if kw.upper() in upper:
                return "debit"
        for kw in credit_keywords:
            if kw.upper() in upper:
                return "credit"
        return None

    if bank_key != "PNB":
        for txn in all_transactions:
            amount = txn["Withdrawal"] or txn["Deposit"]
            if amount == 0:
                continue
            classification = _classify_narration(txn["Narration"])
            if classification == "debit" and txn["Deposit"] > 0 and txn["Withdrawal"] == 0:
                txn["Withdrawal"] = txn["Deposit"]
                txn["Deposit"] = 0
            elif classification == "credit" and txn["Withdrawal"] > 0 and txn["Deposit"] == 0:
                txn["Deposit"] = txn["Withdrawal"]
                txn["Withdrawal"] = 0

    # ── Step 2: Balance-based direction fix ──
    # Use OCR'd closing balances to fix debit/credit direction.
    for i, txn in enumerate(all_transactions):
        if bank_key == "PNB":
            continue
        prev_balance = opening_balance if i == 0 else all_transactions[i - 1].get("Closing_Balance", 0)
        curr_balance = txn.get("Closing_Balance", 0)
        if prev_balance == 0 and curr_balance == 0:
            continue

        diff = curr_balance - prev_balance
        amount = txn["Withdrawal"] or txn["Deposit"]

        # No amount captured — calculate from balance. Only if BOTH balances
        # are non-zero AND curr_balance didn't come from a failed OCR read
        # (0.0 indistinguishable from "OCR missed it"), otherwise we'd create
        # a fake amount equal to the prev balance, inflating totals.
        if (txn["Withdrawal"] == 0 and txn["Deposit"] == 0
                and diff != 0 and prev_balance != 0 and curr_balance != 0):
            if diff < 0:
                txn["Withdrawal"] = abs(diff)
            else:
                txn["Deposit"] = diff

        # Amount exists but direction may be wrong — validate with balance
        elif amount > 0 and abs(diff) > 0:
            ratio = abs(diff) / amount if amount > 0 else 0
            if 0.8 < ratio < 1.2:
                if txn["Deposit"] > 0 and txn["Withdrawal"] == 0 and diff < 0:
                    txn["Withdrawal"] = txn["Deposit"]
                    txn["Deposit"] = 0
                elif txn["Withdrawal"] > 0 and txn["Deposit"] == 0 and diff > 0:
                    txn["Deposit"] = txn["Withdrawal"]
                    txn["Withdrawal"] = 0

    # ── Step 3: Recalculate closing balances from running total ──
    # Trust the OCR amounts (they're usually correct) and recompute
    # the balance chain so it's always consistent.
    if bank_key != "PNB":
        running = opening_balance
        for txn in all_transactions:
            running = running - txn["Withdrawal"] + txn["Deposit"]
            txn["Closing_Balance"] = round(running, 2)

    if progress_callback:
        progress_callback("Done.")

    return all_transactions, opening_balance


# ── Excel Export ─────────────────────────────────────────────────────────────


def export_to_excel(transactions, bank_account_name, output_path, opening_balance=0.0, bank_label=""):
    # Columns: A=Date, B=Particulars, C=Vch Type, D=Debit, E=Credit,
    #          F=LedgerName, G=AccountName, H=Chq No, I=Running Balance, J=Remarks
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Bank"

    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_alignment = Alignment(horizontal="center", vertical="center")
    ob_font = Font(bold=True, size=11)
    ob_fill = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    headers = ["Date", "Particulars", "Vch Type", "Debit", "Credit",
               "LedgerName", "AccountName", "Chq No", "Vch No", "Running Balance"]

    # Row 1: Headers
    for col_idx, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = thin_border

    # Row 2+: Transaction rows (OB/CB moved to Summary sheet)
    for i, txn in enumerate(transactions):
        row = i + 2  # data starts at row 2

        if txn["Withdrawal"] > 0:
            vch_type = "Payment"
            debit = txn["Withdrawal"]
            credit = ""
        else:
            vch_type = "Receipt"
            debit = ""
            credit = txn["Deposit"]

        values = [
            txn["Date"],                            # A: Date
            txn["Narration"],                       # B: Particulars
            vch_type,                               # C: Vch Type
            debit,                                  # D: Debit
            credit,                                 # E: Credit
            txn.get("LedgerName", "Suspense"),      # F: LedgerName
            bank_account_name,                      # G: AccountName
            txn["Chq_Ref"],                         # H: Chq No
            i + 1,                                  # I: Vch No (1, 2, 3...)
            None,                                   # J: Running Balance (formula)
        ]

        for col_idx, value in enumerate(values, 1):
            cell = ws.cell(row=row, column=col_idx)
            if col_idx == 10:
                # Running Balance formula (now column J)
                if i == 0:
                    cell.value = f"=Summary!C5-IF(D{row}=\"\",0,D{row})+IF(E{row}=\"\",0,E{row})"
                else:
                    prev_row = row - 1
                    cell.value = f"=J{prev_row}-IF(D{row}=\"\",0,D{row})+IF(E{row}=\"\",0,E{row})"
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right")
            elif col_idx in (4, 5):
                cell.value = value
                if value != "":
                    cell.number_format = "#,##0.00"
                    cell.alignment = Alignment(horizontal="right")
            elif col_idx == 9:
                cell.value = value
                cell.alignment = Alignment(horizontal="center")
            else:
                cell.value = value
            cell.border = thin_border

    # Auto-fit column widths
    col_widths = {"A": 12, "B": 45, "C": 10, "D": 14, "E": 14,
                  "F": 12, "G": 18, "H": 22, "I": 8, "J": 16}
    for letter, width in col_widths.items():
        ws.column_dimensions[letter].width = width

    last_data_row = len(transactions) + 1  # last row in Bank sheet

    # ── Sheet 2: "Summary" — Opening/Closing Balance ──
    ws2 = wb.create_sheet("Summary")

    first_date = transactions[0]["Date"] if transactions else ""
    last_date = transactions[-1]["Date"] if transactions else ""

    # Row 1-2: Bank details
    ws2.cell(row=1, column=1, value="Bank Name").font = ob_font
    ws2.cell(row=1, column=1).border = thin_border
    ws2.cell(row=1, column=2, value=bank_label or bank_account_name).font = ob_font
    ws2.cell(row=1, column=2).border = thin_border
    ws2.cell(row=1, column=3).border = thin_border

    ws2.cell(row=2, column=1, value="Account Name").font = ob_font
    ws2.cell(row=2, column=1).border = thin_border
    ws2.cell(row=2, column=2, value=bank_account_name).font = ob_font
    ws2.cell(row=2, column=2).border = thin_border
    ws2.cell(row=2, column=3).border = thin_border

    # Row 4: Header
    summary_headers = ["", "Date", "Balance"]
    for col_idx, h in enumerate(summary_headers, 1):
        cell = ws2.cell(row=4, column=col_idx, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = thin_border

    # Row 5: Opening Balance
    ws2.cell(row=5, column=1, value="Opening Balance").font = ob_font
    ws2.cell(row=5, column=1).fill = ob_fill
    ws2.cell(row=5, column=1).border = thin_border
    ws2.cell(row=5, column=2, value=first_date).border = thin_border
    ob_c = ws2.cell(row=5, column=3, value=opening_balance)
    ob_c.number_format = "#,##0.00"
    ob_c.alignment = Alignment(horizontal="right")
    ob_c.font = ob_font
    ob_c.fill = ob_fill
    ob_c.border = thin_border

    # Row 6: Closing Balance (formula from last Running Balance)
    ws2.cell(row=6, column=1, value="Closing Balance").font = ob_font
    ws2.cell(row=6, column=1).fill = ob_fill
    ws2.cell(row=6, column=1).border = thin_border
    ws2.cell(row=6, column=2, value=last_date).border = thin_border
    cb_c = ws2.cell(row=6, column=3)
    cb_c.value = f"=Bank!J{last_data_row}"
    cb_c.number_format = "#,##0.00"
    cb_c.alignment = Alignment(horizontal="right")
    cb_c.font = ob_font
    cb_c.fill = ob_fill
    cb_c.border = thin_border

    # Row 8+: Summary totals (formula-driven)
    ws2.cell(row=8, column=1, value="Total Debits").font = ob_font
    ws2.cell(row=8, column=1).border = thin_border
    ws2.cell(row=8, column=3).value = "=SUMIF(Bank!C:C,\"Payment\",Bank!D:D)"
    ws2.cell(row=8, column=3).number_format = "#,##0.00"
    ws2.cell(row=8, column=3).border = thin_border

    ws2.cell(row=9, column=1, value="Total Credits").font = ob_font
    ws2.cell(row=9, column=1).border = thin_border
    ws2.cell(row=9, column=3).value = "=SUMIF(Bank!C:C,\"Receipt\",Bank!E:E)"
    ws2.cell(row=9, column=3).number_format = "#,##0.00"
    ws2.cell(row=9, column=3).border = thin_border

    ws2.cell(row=10, column=1, value="Dr Count").font = ob_font
    ws2.cell(row=10, column=1).border = thin_border
    ws2.cell(row=10, column=3).value = "=COUNTIF(Bank!C:C,\"Payment\")"
    ws2.cell(row=10, column=3).border = thin_border

    ws2.cell(row=11, column=1, value="Cr Count").font = ob_font
    ws2.cell(row=11, column=1).border = thin_border
    ws2.cell(row=11, column=3).value = "=COUNTIF(Bank!C:C,\"Receipt\")"
    ws2.cell(row=11, column=3).border = thin_border

    ws2.column_dimensions["A"].width = 18
    ws2.column_dimensions["B"].width = 14
    ws2.column_dimensions["C"].width = 18

    wb.save(output_path)
    return len(transactions)


# ── Bank Selection Dialog ────────────────────────────────────────────────────
