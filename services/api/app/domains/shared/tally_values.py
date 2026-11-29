"""Parsing of the text values Tally puts in its exports. Money is always Decimal, never float.

Tally's own sign convention (kept wherever a value is called "tally-signed"): DEBIT is NEGATIVE, CREDIT is POSITIVE.
Everything the API shows to people uses `Balance` (an amount and an explicit Dr/Cr side) instead of a bare sign.
"""

import re
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel

ZERO = Decimal("0")
_NUMBER = re.compile(r"-?\d[\d,]*\.?\d*|-?\.\d+")


def parse_amount(text: object) -> Decimal:
    """'-1,000.50' -> -1000.50 (Dr). '1000.50 Dr' -> -1000.50. '1000.50 Cr' -> 1000.50. '' -> 0. Unparseable -> 0."""
    raw = str(text or "").strip()
    if not raw:
        return ZERO
    match = _NUMBER.search(raw)
    if not match:
        return ZERO
    try:
        value = Decimal(match.group(0).replace(",", ""))
    except InvalidOperation:
        return ZERO
    tail = raw[match.end():].strip().lower()
    if tail.startswith("dr"):
        return -abs(value)
    if tail.startswith("cr"):
        return abs(value)
    return value


def parse_quantity(text: object) -> tuple[Decimal, str]:
    """'40 Nos' -> (40, 'Nos'); ' 12.500 Kg' -> (12.5, 'Kg'); '' -> (0, '')."""
    raw = str(text or "").strip()
    match = _NUMBER.match(raw)
    if not match:
        return ZERO, ""
    return parse_amount(match.group(0)), raw[match.end():].strip()


def parse_rate(text: object) -> Decimal:
    """'100.00/Nos' -> 100.00."""
    return parse_amount(_NUMBER.match(str(text or "").strip()).group(0)) if _NUMBER.match(str(text or "").strip()) else ZERO


def parse_bool(text: object, default: bool = False) -> bool:
    raw = str(text or "").strip().lower()
    if raw in ("yes", "true", "1"):
        return True
    if raw in ("no", "false", "0"):
        return False
    return default


def parse_int(text: object) -> int | None:
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


class Balance(BaseModel):
    """An amount with an explicit side, so no client ever has to guess what a minus sign means."""

    amount: Decimal = ZERO
    side: Literal["Dr", "Cr", ""] = ""


def balance_from_tally(tally_signed: Decimal) -> Balance:
    if tally_signed < 0:
        return Balance(amount=-tally_signed, side="Dr")
    if tally_signed > 0:
        return Balance(amount=tally_signed, side="Cr")
    return Balance()


def dr_positive(tally_signed: Decimal) -> Decimal:
    """Debit-positive view used for arithmetic in reports (assets/expenses > 0)."""
    return -tally_signed


def balance_from_dr_positive(value: Decimal) -> Balance:
    return balance_from_tally(-value)
