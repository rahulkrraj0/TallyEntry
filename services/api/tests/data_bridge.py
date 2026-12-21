"""A fake Bridge that answers READS from seeded, Tally-shaped data using the same filter / order / paging rules as the real Bridge.

(The real Bridge's rules are proven in the Bridge smoke tests and in test_e2e_real_bridge.py; this double lets API tests
 seed whole books cheaply and assert on what the HTTP API makes of them.)  Writes are acknowledged like Tally accepting them.
"""

import asyncio
from typing import Any

from tests.fake_bridge import FakeBridge


def entry(ledger: str, amount: str, debit: bool) -> dict[str, Any]:
    return {"ledger": ledger, "amount": amount, "is_debit": debit}


def stock(
    item: str, qty: str, rate: str, amount: str, inward: bool, godown: str = "Main Location", unit: str = "Nos", batch_name: str = "",
) -> dict[str, Any]:
    return {
        "stock_item": item, "godown": godown, "batch_name": batch_name, "quantity": qty, "unit": unit,
        "rate": rate, "amount": amount, "is_inward": inward,
    }


def voucher(guid, vtype, number, day, entries, *, party="", narration="", reference="", cancelled=False, inventory=None, optional=False, remote_id=""):
    total = sum(__import__("decimal").Decimal(e["amount"]) for e in entries if e["is_debit"])
    return {
        "guid": guid, "master_id": guid[-3:], "remote_id": remote_id, "voucher_type": vtype, "number": number, "date": day, "reference": reference, "party": party,
        "narration": narration, "cancelled": cancelled, "optional": optional, "amount": format(total, "f"),
        "entries": entries, "inventory": inventory or [],
    }


class DataBridge:
    def __init__(self, ws_url: str, token: str, *, masters: dict[str, list[dict]] | None = None, vouchers: list[dict] | None = None,
                 job_status: str = "success"):
        self._bridge = FakeBridge(ws_url, token)
        self.masters = masters or {}
        self.vouchers = vouchers or []
        self.job_status = job_status
        self.commands: list[dict] = []
        self._task: asyncio.Task | None = None

    async def __aenter__(self):
        await self._bridge.__aenter__()
        self._task = asyncio.create_task(self._serve())
        return self

    async def __aexit__(self, *exc):
        self._task.cancel()
        try:
            await self._task
        except (asyncio.CancelledError, Exception):
            pass
        await self._bridge.__aexit__(*exc)

    def queries(self, kind: str | None = None) -> list[dict]:
        return [c for c in self.commands if c.get("type") == "query" and (kind is None or c["query"] == kind)]

    async def _serve(self):
        while True:
            cmd = await self._bridge.recv(timeout=120)
            self.commands.append(cmd)
            if cmd["type"] == "query":
                await self._bridge.send(self._answer(cmd))
            elif cmd["type"] == "job":
                if self.job_status == "silent":      # the reply is lost: the API must record UNCERTAIN, never FAILED
                    continue
                await self._bridge.event(cmd, "job.accepted", "accepted")
                if self.job_status == "success":
                    await self._bridge.event(cmd, "job.completed", "success", voucher_id="777")
                else:
                    await self._bridge.event(cmd, "job.failed", "failed", error_code="TALLY_VALIDATION_ERROR", error_message="Ledger 'X' does not exist")

    def _answer(self, cmd: dict) -> dict:
        base = {"type": "query.result", "correlation_id": cmd["correlation_id"], "query": cmd["query"], "ok": True}
        if cmd["query"] == "masters":
            rows = self.masters.get(cmd["kind"], [])
            # Simulate Tally evaluating closingbalance as of `to` when requested without `from`.
            if cmd["kind"] == "ledger" and cmd.get("to") and not cmd.get("from") and self.vouchers:
                earliest = min(v["date"] for v in self.vouchers)
                if cmd["to"] < earliest:
                    rows = [{**r, "closingbalance": r.get("openingbalance", "0")} for r in rows]
            return {**base, "kind": cmd["kind"], "rows": rows}
        if cmd["query"] == "vouchers":
            return {**base, **self._vouchers(cmd)}
        return {**base, "ledgers": [], "groups": []}

    def _vouchers(self, cmd: dict) -> dict:
        def eq(a, b):
            return (a or "").strip().lower() == (b or "").strip().lower()
        rows = list(self.vouchers)
        if cmd.get("from"):
            rows = [v for v in rows if v["date"] >= cmd["from"]]
        if cmd.get("to"):
            rows = [v for v in rows if v["date"] <= cmd["to"]]
        if cmd.get("voucher_types"):
            rows = [v for v in rows if any(eq(v["voucher_type"], t) for t in cmd["voucher_types"])]
        if cmd.get("ledger"):
            rows = [v for v in rows if any(eq(e["ledger"], cmd["ledger"]) for e in v["entries"]) or eq(v["party"], cmd["ledger"])]
        if cmd.get("stock_item"):
            rows = [v for v in rows if any(eq(i["stock_item"], cmd["stock_item"]) for i in v["inventory"])]
        if cmd.get("guid"):
            rows = [v for v in rows if eq(v["guid"], cmd["guid"])]
        rows.sort(key=lambda v: (v["date"], v["number"].lower()))
        limit, offset = cmd.get("limit", 100), cmd.get("offset", 0)
        page = rows[offset : offset + limit]
        if not cmd.get("include_entries"):
            page = [{**v, "entries": [], "inventory": []} for v in page]
        return {"total": len(rows), "limit": limit, "offset": offset, "vouchers": page}
