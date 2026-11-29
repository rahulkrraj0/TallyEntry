"""Tally's group hierarchy: which primary group a ledger belongs to, and therefore what kind of account it is."""

from typing import Literal

Nature = Literal["asset", "liability", "income", "expense", "unknown"]

# Tally's built-in primary groups: lower-case name -> (nature, trading-account/"direct" item). Older Tally versions use the
# "Income (Direct)" style names, so both spellings are listed.
_STANDARD: dict[str, tuple[Nature, bool]] = {
    "capital account": ("liability", False),
    "loans (liability)": ("liability", False),
    "current liabilities": ("liability", False),
    "branch / divisions": ("liability", False),
    "suspense a/c": ("liability", False),
    "fixed assets": ("asset", False),
    "investments": ("asset", False),
    "current assets": ("asset", False),
    "misc. expenses (asset)": ("asset", False),
    "sales accounts": ("income", True),
    "direct incomes": ("income", True),
    "income (direct)": ("income", True),
    "indirect incomes": ("income", False),
    "income (indirect)": ("income", False),
    "purchase accounts": ("expense", True),
    "direct expenses": ("expense", True),
    "expenses (direct)": ("expense", True),
    "indirect expenses": ("expense", False),
    "expenses (indirect)": ("expense", False),
}
_YES = {"yes", "true", "1"}


def _key(name: str) -> str:
    return (name or "").strip().lower()


class GroupTree:
    def __init__(self, rows: list[dict[str, str]]):
        self._rows = {_key(r["name"]): r for r in rows if r.get("name")}

    def chain(self, name: str) -> list[str]:
        """[name, parent, grandparent, ..., primary group] in the spelling Tally uses. Cycle-safe; unknown groups end the chain."""
        out, seen, current = [], set(), (name or "").strip()
        while current and _key(current) not in seen:
            seen.add(_key(current))
            row = self._rows.get(_key(current))
            out.append(row["name"] if row else current)
            parent = (row.get("parent", "") if row else "").strip()
            current = "" if _key(parent) in ("", "primary", "&primary") else parent
        return out or [name]

    def primary(self, name: str) -> str:
        return self.chain(name)[-1]

    def is_under(self, name: str, ancestor: str) -> bool:
        return _key(ancestor) in {_key(n) for n in self.chain(name)}

    def nature(self, name: str) -> Nature:
        root = self.primary(name)
        std = _STANDARD.get(_key(root))
        if std:
            return std[0]
        row = self._rows.get(_key(root))
        if not row:
            return "unknown"
        deemed_positive = row.get("isdeemedpositive", "").strip().lower() in _YES
        revenue = row.get("isrevenue", "").strip().lower() in _YES
        if revenue:
            return "expense" if deemed_positive else "income"
        return "asset" if deemed_positive else "liability"

    def is_direct(self, name: str) -> bool:
        """True for trading-account items (sales, purchases, direct income/expense)."""
        root = self.primary(name)
        std = _STANDARD.get(_key(root))
        if std:
            return std[1]
        row = self._rows.get(_key(root))
        return bool(row) and row.get("affectsgrossprofit", "").strip().lower() in _YES
