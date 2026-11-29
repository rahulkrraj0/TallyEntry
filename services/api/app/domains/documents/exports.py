"""Flatten report models into CSV rows. Text cells that a spreadsheet could execute as a formula are neutralised."""

import csv
import io
from decimal import Decimal
from typing import Any

from app.domains.shared.tally_values import Balance

_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def safe_text(value: Any) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_DANGEROUS) else text


def _bal(b: Balance | None) -> list[str]:
    return ["", ""] if b is None else [str(b.amount), b.side]


def _group_lines(section: str, lines) -> list[list[Any]]:
    out: list[list[Any]] = []
    for g in lines:
        out.append([section, g.group, "", str(g.amount)])
        out.extend([section, g.group, l.name, str(l.amount)] for l in g.ledgers)
    return out


def tabulate(report: str, data) -> tuple[list[str], list[list[Any]]]:
    """(header, rows). Numbers are written as plain decimal strings; text goes through safe_text() when written."""
    if report in ("daybook", "sales-register", "purchase-register"):
        return (["Date", "Voucher Type", "Number", "Reference", "Party", "Narration", "Amount", "Cancelled"],
                [[v.date, v.voucher_type, v.number, v.reference, v.party, v.narration, str(v.amount), "Yes" if v.is_cancelled else "No"] for v in data.items])
    if report == "trial-balance":
        rows = [[g.group, l.name, l.group, *_bal(l.opening), *_bal(l.closing)] for g in data.groups for l in g.ledgers]
        return ["Primary Group", "Ledger", "Group", "Opening", "Opening Dr/Cr", "Closing", "Closing Dr/Cr"], rows
    if report == "profit-loss":
        rows = (_group_lines("Direct income", data.direct_income) + _group_lines("Direct expense", data.direct_expense)
                + _group_lines("Indirect income", data.indirect_income) + _group_lines("Indirect expense", data.indirect_expense))
        rows += [["Stock", "Opening stock", "", str(data.opening_stock)], ["Stock", "Closing stock", "", str(data.closing_stock)],
                 ["Result", "Gross profit", "", str(data.gross_profit)], ["Result", "Net profit", "", str(data.net_profit)]]
        return ["Section", "Group", "Ledger", "Amount"], rows
    if report == "balance-sheet":
        rows = _group_lines("Liabilities", data.liabilities) + _group_lines("Assets", data.assets) + _group_lines("Unclassified", data.unclassified)
        rows += [["Total", "Liabilities", "", str(data.total_liabilities)], ["Total", "Assets", "", str(data.total_assets)], ["Total", "Difference", "", str(data.difference)]]
        return ["Section", "Group", "Ledger", "Amount"], rows
    if report == "ledger":
        rows = [["", "Opening balance", "", "", "", "", *_bal(data.opening)]]
        rows += [[l.date, l.voucher_type, l.voucher_number, l.particulars, str(l.debit), str(l.credit), *_bal(l.balance)] for l in data.lines]
        rows.append(["", "Closing balance", "", "", str(data.total_debit), str(data.total_credit), *_bal(data.closing)])
        return ["Date", "Voucher Type", "Number", "Particulars", "Debit", "Credit", "Balance", "Dr/Cr"], rows
    if report in ("receivables", "payables"):
        return (["Party", "Group", "Due", "Balance", "Dr/Cr"],
                [[p.name, p.group, str(p.due), str(p.outstanding.amount), p.outstanding.side] for p in data.parties])
    if report == "stock-summary":
        return (["Item", "Group", "Unit", "Closing Quantity", "Closing Rate", "Closing Value"],
                [[i.name, i.group, i.unit, str(i.closing.quantity), str(i.closing.rate), str(i.closing.value)] for i in data.items])
    if report == "stock-valuation":
        return (["Item", "Group", "Unit", "Opening Value", "Closing Quantity", "Closing Rate", "Closing Value", "Change", "Share %"],
                [[i.name, i.group, i.unit, str(i.opening_value), str(i.closing_quantity), str(i.closing_rate), str(i.closing_value), str(i.change), str(i.share_percent)] for i in data.items])
    raise ValueError(report)


def to_csv(header: list[str], rows: list[list[Any]]) -> bytes:
    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        # Strings go through safe_text; Decimal-as-text numbers (which may legitimately start with '-') are left alone.
        w.writerow([c if _is_number(c) else safe_text(c) for c in r])
    return buf.getvalue().encode("utf-8-sig")        # BOM so Excel opens it as UTF-8


def _is_number(value: Any) -> bool:
    if isinstance(value, (int, Decimal)):
        return True
    if isinstance(value, str):
        try:
            Decimal(value)
            return True
        except Exception:
            return False
    return False
