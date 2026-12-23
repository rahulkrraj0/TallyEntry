"""Translate backend commands to the TallyEntry Bridge's wire format and back.

`ConnectorAdapter` is the ONLY place that knows the Bridge's message shapes.
Everything else in the backend works with the normalized `Envelope` contract
from protocol.py. The wire format is documented in INTEGRATION.md.

Backend -> Bridge (JSON text frames, snake_case):
  {"type": "job",   "correlation_id", "job": {id, idempotency_key, operation, company_guid, ledger|voucher|...}}
  {"type": "query", "correlation_id", "query": "companies"|"ledgers"|"ledger", "company_guid", "name"}

Bridge -> backend:
  {"type": "register"|"heartbeat", ...}
  {"type": "job.event", "event", "job_id", "correlation_id", "status", "error_code", "error_message", ...}
  {"type": "query.result", "correlation_id", "query", "ok", ...}
"""

from __future__ import annotations

import re
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.config import get_settings
from app.websocket.manager import manager
from app.websocket.protocol import (
    ACTION_COMPANY_DISCOVER,
    ACTION_COST_CENTRE_CREATE,
    ACTION_COST_CENTRE_DELETE,
    ACTION_COST_CENTRE_UPDATE,
    ACTION_COST_CATEGORY_CREATE,
    ACTION_COST_CATEGORY_DELETE,
    ACTION_COST_CATEGORY_UPDATE,
    ACTION_GODOWN_CREATE,
    ACTION_GODOWN_DELETE,
    ACTION_GODOWN_UPDATE,
    ACTION_GROUP_CREATE,
    ACTION_GROUP_DELETE,
    ACTION_GROUP_UPDATE,
    ACTION_LEDGER_CREATE,
    ACTION_LEDGER_DELETE,
    ACTION_LEDGER_GROUPS,
    ACTION_LEDGER_GET,
    ACTION_LEDGER_LIST,
    ACTION_LEDGER_UPDATE,
    ACTION_MASTER_LIST,
    ACTION_STOCK_GROUP_CREATE,
    ACTION_STOCK_GROUP_DELETE,
    ACTION_STOCK_GROUP_UPDATE,
    ACTION_STOCK_ITEM_CREATE,
    ACTION_STOCK_ITEM_DELETE,
    ACTION_STOCK_ITEM_UPDATE,
    ACTION_STOCK_CATEGORY_CREATE,
    ACTION_UNIT_CREATE,
    ACTION_UNIT_DELETE,
    ACTION_UNIT_UPDATE,
    ACTION_VOUCHER_CANCEL,
    ACTION_VOUCHER_CREATE,
    ACTION_VOUCHER_UPDATE,
    ACTION_VOUCHER_LIST,
    COMMAND_COMPLETED,
    COMMAND_FAILED,
    CONNECTOR_HEARTBEAT,
    CONNECTOR_REGISTER,
    JOB_EVENT,
    PROTOCOL_VERSION,
)


class ConnectorCommandFailed(Exception):
    """The connector executed the command and reported a definitive failure."""

    def __init__(self, message: str, code: str = "TALLY_ERROR", details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class ActionNotSupported(Exception):
    """The Bridge has no implementation of this action. Nothing is persisted or sent. -> HTTP 501."""


class PayloadNotSupported(Exception):
    """The action exists but this payload asks for something the Bridge cannot do. Nothing is sent. -> HTTP 422."""


class ConnectorProtocolError(ValueError):
    """A message from the connector did not have the expected shape. It is dropped, the socket stays up."""


# backend action -> Bridge job operation (writes are persisted as SyncJobs and are idempotent)
_WRITE_OPERATIONS = {
    ACTION_LEDGER_CREATE: "create_ledger",
    ACTION_LEDGER_UPDATE: "update_ledger",
    ACTION_LEDGER_DELETE: "delete_ledger",
    ACTION_VOUCHER_CREATE: "create_voucher",
    ACTION_VOUCHER_UPDATE: "update_voucher",
    ACTION_VOUCHER_CANCEL: "cancel_voucher",
    ACTION_GROUP_CREATE: "create_group",
    ACTION_GROUP_UPDATE: "update_group",
    ACTION_GROUP_DELETE: "delete_group",
    ACTION_STOCK_GROUP_CREATE: "create_stock_group",
    ACTION_STOCK_GROUP_UPDATE: "update_stock_group",
    ACTION_STOCK_GROUP_DELETE: "delete_stock_group",
    ACTION_STOCK_ITEM_CREATE: "create_stock_item",
    ACTION_STOCK_ITEM_UPDATE: "update_stock_item",
    ACTION_STOCK_ITEM_DELETE: "delete_stock_item",
    ACTION_STOCK_CATEGORY_CREATE: "create_stock_category",
    ACTION_UNIT_CREATE: "create_unit",
    ACTION_UNIT_UPDATE: "update_unit",
    ACTION_UNIT_DELETE: "delete_unit",
    ACTION_GODOWN_CREATE: "create_godown",
    ACTION_GODOWN_UPDATE: "update_godown",
    ACTION_GODOWN_DELETE: "delete_godown",
    ACTION_COST_CENTRE_CREATE: "create_cost_centre",
    ACTION_COST_CENTRE_UPDATE: "update_cost_centre",
    ACTION_COST_CENTRE_DELETE: "delete_cost_centre",
    ACTION_COST_CATEGORY_CREATE: "create_cost_category",
    ACTION_COST_CATEGORY_UPDATE: "update_cost_category",
    ACTION_COST_CATEGORY_DELETE: "delete_cost_category",
}
# backend action -> Bridge query kind (reads are stateless and safe to repeat)
_QUERIES = {
    ACTION_COMPANY_DISCOVER: "companies",
    ACTION_LEDGER_LIST: "ledgers",
    ACTION_LEDGER_GROUPS: "ledger_groups",
    ACTION_LEDGER_GET: "ledger",
    ACTION_MASTER_LIST: "masters",
    ACTION_VOUCHER_LIST: "vouchers",
}

# Master kinds the Bridge can read (MasterKinds.All in the Bridge). Anything else is refused before it is sent.
MASTER_KINDS = frozenset(
    {"group", "ledger", "stock_group", "stock_item", "stock_category", "unit", "godown", "cost_centre", "cost_category", "voucher_type"}
)
MAX_VOUCHER_PAGE = 500
def _require(payload: dict[str, Any], *keys: str) -> None:
    missing = [k for k in keys if payload.get(k) in (None, "")]
    if missing:
        raise PayloadNotSupported(f"Missing required field(s): {', '.join(missing)}")


def _decimal_str(value: Any, field: str) -> str:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise PayloadNotSupported(f"{field} is not a valid decimal amount")
    if not d.is_finite():
        raise PayloadNotSupported(f"{field} is not a valid decimal amount")
    return format(d, "f")  # never scientific notation, never float rounding


class ConnectorAdapter:
    """Maps our normalized envelope <-> the TallyEntry Bridge wire format."""

    # ---- capability checks (called BEFORE anything is persisted or sent) ----

    def supports(self, action: str) -> bool:
        return action in _WRITE_OPERATIONS or action in _QUERIES

    def validate(self, action: str, payload: dict[str, Any]) -> None:
        """Raise ActionNotSupported / PayloadNotSupported if the Bridge cannot honour this command."""
        # Building the wire form performs every check; the result is discarded.
        self._build(action, payload)

    # ---- backend -> Bridge ----

    def to_connector(self, command: dict[str, Any]) -> dict[str, Any]:
        action = command.get("action") or ""
        wire = self._build(action, command.get("payload") or {}, job_id=command.get("job_id"))
        wire["correlation_id"] = command["correlation_id"]
        return wire

    def _build(self, action: str, payload: dict[str, Any], job_id: str | None = None) -> dict[str, Any]:
        if action in _QUERIES:
            kind = _QUERIES[action]
            wire: dict[str, Any] = {"type": "query", "query": kind}
            if kind in ("ledgers", "ledger", "ledger_groups"):
                _require(payload, "tally_company_guid")
                wire["company_guid"] = payload["tally_company_guid"]
            if kind == "ledger":
                _require(payload, "ledger_id")
                wire["name"] = payload["ledger_id"]  # the Bridge has no ledger ids: a ledger is identified by its name
            if kind == "masters":
                _require(payload, "tally_company_guid", "kind")
                if payload["kind"] not in MASTER_KINDS:
                    raise PayloadNotSupported(f"Unknown master kind '{payload['kind']}'")
                wire["company_guid"] = payload["tally_company_guid"]
                wire["kind"] = payload["kind"]
                self._period(payload, wire)
            if kind == "vouchers":
                _require(payload, "tally_company_guid")
                wire["company_guid"] = payload["tally_company_guid"]
                self._period(payload, wire)
                types = payload.get("voucher_types")
                if types:
                    if not isinstance(types, list) or not all(isinstance(t, str) and t for t in types) or len(types) > 50:
                        raise PayloadNotSupported("voucher_types must be a list of up to 50 names")
                    wire["voucher_types"] = types
                for key in ("ledger", "stock_item", "guid"):
                    if payload.get(key):
                        wire[key] = str(payload[key])
                wire["include_entries"] = bool(payload.get("include_entries", False))
                wire["ledger_statement"] = bool(payload.get("ledger_statement", False))
                limit, offset = int(payload.get("limit", 100)), int(payload.get("offset", 0))
                if not 1 <= limit <= MAX_VOUCHER_PAGE or offset < 0:
                    raise PayloadNotSupported(f"limit must be 1..{MAX_VOUCHER_PAGE} and offset >= 0")
                wire["limit"], wire["offset"] = limit, offset
            return wire

        if action in _WRITE_OPERATIONS:
            _require(payload, "tally_company_guid")
            key = job_id or str(uuid.uuid4())
            job: dict[str, Any] = {
                "id": key,
                "idempotency_key": key,
                "operation": _WRITE_OPERATIONS[action],
                "company_guid": payload["tally_company_guid"],
                # Lets the Bridge refuse the job if the company was renamed since discovery.
                "company_name": payload.get("tally_company_name"),
            }
            if action == ACTION_LEDGER_CREATE:
                job["ledger"] = self._ledger(payload)
            elif action == ACTION_LEDGER_UPDATE:
                job["ledger_update"] = self._ledger_update(payload)
            elif action == ACTION_LEDGER_DELETE:
                _require(payload, "ledger_id")
                job["ledger_name"] = payload["ledger_id"]
            elif action == ACTION_VOUCHER_CREATE:
                job["voucher"] = self._voucher(payload)
            elif action == ACTION_VOUCHER_UPDATE:
                _require(payload, "voucher_guid")
                job["voucher"] = self._voucher(payload)
                job["voucher_guid"] = payload["voucher_guid"]
            elif action == ACTION_VOUCHER_CANCEL:
                _require(payload, "voucher_type", "voucher_guid")
                job["voucher_type"] = payload["voucher_type"]
                job["voucher_guid"] = payload["voucher_guid"]
            elif action in (ACTION_GROUP_CREATE, ACTION_STOCK_GROUP_CREATE, ACTION_GODOWN_CREATE):
                _require(payload, "name")
                job_key = "group" if action == ACTION_GROUP_CREATE else "stock_group" if action == ACTION_STOCK_GROUP_CREATE else "godown"
                job[job_key] = {"name": payload["name"], "parent": payload.get("parent") or ""}
            elif action in (ACTION_GROUP_UPDATE, ACTION_STOCK_GROUP_UPDATE, ACTION_GODOWN_UPDATE):
                _require(payload, "target_name")
                job_key = "group_update" if action == ACTION_GROUP_UPDATE else "stock_group_update" if action == ACTION_STOCK_GROUP_UPDATE else "godown_update"
                job[job_key] = {"target_name": payload["target_name"], "name": payload.get("name", payload["target_name"]), "parent": payload.get("parent", "")}
            elif action in (ACTION_GROUP_DELETE, ACTION_STOCK_GROUP_DELETE, ACTION_GODOWN_DELETE):
                _require(payload, "target_name")
                job["target_name"] = payload["target_name"]
            elif action == ACTION_STOCK_ITEM_CREATE:
                _require(payload, "name")
                job["stock_item"] = {
                    "name": payload["name"],
                    "parent": payload.get("parent") or "",
                    "unit": payload.get("unit") or "",
                    "category": payload.get("category") or "",
                    "product_code": payload.get("product_code") or "",
                    "hsn_code": payload.get("hsn_code") or "",
                    "opening_balance": _decimal_str(payload.get("opening_balance") or 0, "opening_balance") if payload.get("opening_balance") is not None else "0",
                    "opening_rate": _decimal_str(payload.get("opening_rate") or 0, "opening_rate") if payload.get("opening_rate") is not None else "0",
                }
            elif action == ACTION_STOCK_ITEM_UPDATE:
                _require(payload, "target_name")
                update = {"target_name": payload["target_name"]}
                for k in ("name", "parent", "unit", "category", "product_code", "hsn_code"):
                    if k in payload and payload[k] is not None:
                        update[k] = payload[k]
                job["stock_item_update"] = update
            elif action == ACTION_STOCK_ITEM_DELETE:
                _require(payload, "target_name")
                job["stock_item_name"] = payload["target_name"]
            elif action == ACTION_STOCK_CATEGORY_CREATE:
                _require(payload, "name")
                job["stock_category"] = {"name": payload["name"], "parent": payload.get("parent") or ""}
            elif action == ACTION_UNIT_CREATE:
                _require(payload, "name")
                unit = {
                    "name": payload["name"],
                    "is_simple": payload.get("is_simple", True),
                    "original_name": payload.get("original_name") or "",
                    "decimal_places": payload.get("decimal_places", 0),
                }
                for key in ("base_unit", "additional_unit"):
                    if payload.get(key):
                        unit[key] = payload[key]
                if payload.get("conversion") is not None:
                    unit["conversion"] = _decimal_str(payload["conversion"], "conversion")
                job["unit"] = unit
            elif action == ACTION_UNIT_UPDATE:
                _require(payload, "target_name")
                update = {"target_name": payload["target_name"]}
                for k in ("name", "is_simple", "base_unit", "original_name", "additional_unit", "conversion", "decimal_places"):
                    if k in payload and payload[k] is not None:
                        update[k] = _decimal_str(payload[k], k) if k == "conversion" else payload[k]
                job["unit_update"] = update
            elif action == ACTION_UNIT_DELETE:
                _require(payload, "target_name")
                job["unit_name"] = payload["target_name"]
            elif action == ACTION_COST_CENTRE_CREATE:
                _require(payload, "name")
                job["cost_centre"] = {"name": payload["name"], "parent": payload.get("parent") or "", "category": payload.get("category") or ""}
            elif action == ACTION_COST_CENTRE_UPDATE:
                _require(payload, "target_name")
                update = {"target_name": payload["target_name"]}
                for k in ("name", "parent", "category"):
                    if k in payload and payload[k] is not None:
                        update[k] = payload[k]
                job["cost_centre_update"] = update
            elif action == ACTION_COST_CENTRE_DELETE:
                _require(payload, "target_name")
                job["cost_centre_name"] = payload["target_name"]
            elif action == ACTION_COST_CATEGORY_CREATE:
                _require(payload, "name")
                job["cost_category"] = {
                    "name": payload["name"],
                    "allocate_revenue": payload.get("allocate_revenue", True),
                    "allocate_non_revenue": payload.get("allocate_non_revenue", False),
                }
            elif action == ACTION_COST_CATEGORY_UPDATE:
                _require(payload, "target_name")
                update = {"target_name": payload["target_name"]}
                for k in ("name", "allocate_revenue", "allocate_non_revenue"):
                    if k in payload and payload[k] is not None:
                        update[k] = payload[k]
                job["cost_category_update"] = update
            elif action == ACTION_COST_CATEGORY_DELETE:
                _require(payload, "target_name")
                job["cost_category_name"] = payload["target_name"]
            return {"type": "job", "job": job}

        raise ActionNotSupported(f"Unknown action '{action}'")

    @staticmethod
    def _period(payload: dict[str, Any], wire: dict[str, Any]) -> None:
        """Optional ISO dates (the Bridge parses yyyy-MM-dd and nothing else)."""
        for src, dst in (("from", "from"), ("to", "to")):
            value = payload.get(src)
            if value in (None, ""):
                continue
            text = str(value)
            try:
                date.fromisoformat(text)
            except ValueError:
                raise PayloadNotSupported(f"'{src}' must be a date formatted YYYY-MM-DD")
            wire[dst] = text
        if "from" in wire and "to" in wire and wire["from"] > wire["to"]:
            raise PayloadNotSupported("'from' must not be after 'to'")

    @staticmethod
    def _ledger(payload: dict[str, Any]) -> dict[str, Any]:
        _require(payload, "name", "parent_group")
        if (payload.get("narration") or "").strip():
            raise PayloadNotSupported("The TallyEntry Bridge cannot set a narration on a ledger.")
        ledger = {
            "name": payload["name"],
            "parent": payload["parent_group"],
            "opening_balance": _decimal_str(payload.get("opening_balance") or 0, "opening_balance"),
        }
        account_number = payload.get("bank_account_number")
        if account_number is not None:
            if not isinstance(account_number, str) or not re.fullmatch(r"\d{6,20}", account_number):
                raise PayloadNotSupported("Bank account number must contain 6 to 20 digits.")
            ledger["bank_account_number"] = account_number
        return ledger

    @staticmethod
    def _ledger_update(payload: dict[str, Any]) -> dict[str, Any]:
        _require(payload, "ledger_id")
        if (payload.get("narration") or "").strip():
            raise PayloadNotSupported("The TallyEntry Bridge cannot set a narration on a ledger.")
        update: dict[str, Any] = {"target_name": payload["ledger_id"]}
        if "name" in payload:
            _require(payload, "name")
            update["name"] = payload["name"]
        if "parent_group" in payload:
            _require(payload, "parent_group")
            update["parent"] = payload["parent_group"]
        if "opening_balance" in payload:
            update["opening_balance"] = _decimal_str(payload["opening_balance"], "opening_balance")
        if len(update) == 1:
            raise PayloadNotSupported("At least one ledger field must be changed.")
        return update

    @staticmethod
    def _voucher(payload: dict[str, Any]) -> dict[str, Any]:
        _require(payload, "voucher_type", "date", "reference", "lines")
        lines = []
        for i, line in enumerate(payload["lines"]):
            if not isinstance(line, dict):
                raise PayloadNotSupported(f"lines[{i}] is not an object")
            _require(line, "ledger", "amount")
            lines.append(
                {
                    "ledger": line["ledger"],
                    "amount": _decimal_str(line["amount"], f"lines[{i}].amount"),
                    "is_debit": bool(line.get("is_debit")),
                    "is_party": bool(line.get("is_party", False)),
                    "bill_ref": line.get("bill_ref"),
                    **({"is_inventory_accounting": True} if line.get("is_inventory_accounting") else {}),
                    **(
                        {
                            "bill_allocations": [
                                {
                                    "name": allocation["name"],
                                    "bill_type": allocation["bill_type"],
                                    "amount": _decimal_str(allocation["amount"], f"lines[{i}].bill_allocations.amount"),
                                }
                                for allocation in line["bill_allocations"]
                            ]
                        }
                        if line.get("bill_allocations")
                        else {}
                    ),
                }
            )
        inventory = []
        for i, line in enumerate(payload.get("inventory", [])):
            if not isinstance(line, dict):
                raise PayloadNotSupported(f"inventory[{i}] is not an object")
            _require(line, "stock_item", "quantity", "rate", "amount", "direction")
            if line["direction"] not in ("in", "out"):
                raise PayloadNotSupported(f"inventory[{i}].direction must be 'in' or 'out'")
            inventory.append(
                {
                    "stock_item": line["stock_item"],
                    "godown": line.get("godown") or "",
                    "batch_name": line.get("batch_name") or "",
                    "quantity": _decimal_str(line["quantity"], f"inventory[{i}].quantity"),
                    "unit": line.get("unit") or "",
                    "rate": _decimal_str(line["rate"], f"inventory[{i}].rate"),
                    "amount": _decimal_str(line["amount"], f"inventory[{i}].amount"),
                    "direction": line["direction"],
                    **({"accounting_ledger": line["accounting_ledger"]} if line.get("accounting_ledger") else {}),
                }
            )
        return {
            "voucher_type": payload["voucher_type"],
            "date": str(payload["date"]),
            "reference": payload["reference"],
            "voucher_number": payload.get("voucher_number"),
            "supplier_reference": payload.get("supplier_reference"),
            "narration": payload.get("narration") or "",
            "auto_number": bool(payload.get("auto_number", False)),
            "lines": lines,
            "inventory": inventory,
        }

    # ---- Bridge -> backend ----

    def from_connector(self, message: Any) -> dict[str, Any]:
        """Normalize one Bridge message into an Envelope-shaped dict.

        Called exactly ONCE per inbound message, in the WebSocket endpoint. The normalized result is what
        manager.resolve() hands back to the waiting caller, so callers must not normalize it again.
        Raises ConnectorProtocolError (a ValueError) / TypeError / KeyError if the message is malformed.
        """
        if not isinstance(message, dict):
            raise ConnectorProtocolError("message is not a JSON object")
        kind = message.get("type")
        corr = message.get("correlation_id")
        body = {k: v for k, v in message.items() if k not in ("type", "correlation_id")}

        if kind == "register":
            return self._env(CONNECTOR_REGISTER, payload=body)
        if kind == "heartbeat":
            return self._env(CONNECTOR_HEARTBEAT, payload=body)

        if kind == "job.event":
            job_id = message.get("job_id")
            if not isinstance(job_id, str) or not job_id:
                raise ConnectorProtocolError("job.event without job_id")
            event = message.get("event")
            if event not in ("job.accepted", "job.completed", "job.failed", "job.uncertain"):
                raise ConnectorProtocolError(f"unknown job event {event!r}")
            return self._env(JOB_EVENT, correlation_id=corr, job_id=job_id, payload={**body, "event": event})

        if kind == "query.result":
            if corr is None:
                raise ConnectorProtocolError("query.result without correlation_id")
            if message.get("ok") is not True:
                return self._env(
                    COMMAND_FAILED,
                    correlation_id=corr,
                    error={
                        "code": str(message.get("error_code") or "TALLY_ERROR"),
                        "message": str(message.get("error_message") or "Tally operation failed"),
                    },
                )
            return self._env(COMMAND_COMPLETED, correlation_id=corr, payload=self._query_payload(message))

        raise ConnectorProtocolError(f"unknown message type {kind!r}")

    @staticmethod
    def _env(type_: str, **fields: Any) -> dict[str, Any]:
        return {"protocol_version": PROTOCOL_VERSION, "message_id": str(uuid.uuid4()), "type": type_, **fields}

    @staticmethod
    def _query_payload(message: dict[str, Any]) -> dict[str, Any]:
        kind = message.get("query")
        if kind == "companies":
            return {
                "companies": [
                    {"tally_guid": str(c["guid"]), "name": str(c["name"]), "tally_version": c.get("version")}
                    for c in message["companies"]
                ]
            }
        if kind == "ledgers":
            return {
                "ledgers": [
                    {"name": str(x["name"]), "parent_group": str(x["parent"]), "opening_balance": str(x.get("opening_balance", "0")), "tally_id": None}
                    for x in message["ledgers"]
                ]
            }
        if kind == "ledger_groups":
            return {"groups": [str(group) for group in message["groups"]]}
        if kind == "ledger":
            x = message["ledger"]
            return {"name": str(x["name"]), "parent_group": str(x["parent"]), "opening_balance": str(x.get("opening_balance", "0")), "tally_id": None}
        if kind == "masters":
            return {
                "kind": str(message["kind"]),
                "rows": [{str(k): "" if v is None else str(v) for k, v in row.items()} for row in message["rows"]],
            }
        if kind == "vouchers":
            return {
                "total": int(message["total"]),
                "limit": int(message["limit"]),
                "offset": int(message["offset"]),
                "vouchers": [ConnectorAdapter._voucher_read(v) for v in message["vouchers"]],
            }
        raise ConnectorProtocolError(f"unknown query kind {kind!r}")

    @staticmethod
    def _voucher_read(v: dict[str, Any]) -> dict[str, Any]:
        """One voucher as the Bridge reports it. Amounts stay decimal STRINGS all the way to the response model."""
        return {
            "guid": str(v["guid"]),
            "master_id": str(v.get("master_id") or ""),
            "remote_id": str(v.get("remote_id") or ""),
            "voucher_type": str(v["voucher_type"]),
            "number": str(v.get("number") or ""),
            "date": str(v["date"]),
            "reference": str(v.get("reference") or ""),
            "party": str(v.get("party") or ""),
            "narration": str(v.get("narration") or ""),
            "cancelled": bool(v.get("cancelled")),
            "optional": bool(v.get("optional")),
            "amount": str(v.get("amount", "0")),
            "entries": [
                {
                    "ledger": str(e["ledger"]),
                    "amount": str(e["amount"]),
                    "is_debit": bool(e["is_debit"]),
                    "has_bill_allocation": bool(e.get("has_bill_allocation")),
                    "bill_allocations": [
                        {
                            "name": str(a["name"]),
                            "bill_type": str(a["bill_type"]),
                            "amount": str(a["amount"]),
                        }
                        for a in e.get("bill_allocations", [])
                    ],
                }
                for e in v.get("entries", [])
            ],
            "inventory": [
                {
                    "stock_item": str(i["stock_item"]),
                    "godown": str(i.get("godown") or ""),
                    "batch_name": str(i.get("batch_name") or ""),
                    "accounting_ledger": str(i.get("accounting_ledger") or ""),
                    "quantity": str(i["quantity"]),
                    "unit": str(i.get("unit") or ""),
                    "rate": str(i.get("rate", "0")),
                    "amount": str(i["amount"]),
                    "is_inward": bool(i["is_inward"]),
                }
                for i in v.get("inventory", [])
            ],
        }


adapter = ConnectorAdapter()


def build_command(
    connector_id: str,
    company_id: str,
    action: str,
    payload: dict[str, Any],
    *,
    job_id: str | None = None,
) -> dict[str, Any]:
    return {
        "protocol_version": PROTOCOL_VERSION,
        "message_id": str(uuid.uuid4()),
        "correlation_id": str(uuid.uuid4()),
        "job_id": job_id,
        "type": "command",
        "action": action,
        "connector_id": connector_id,
        "company_id": company_id,
        "payload": payload,
    }


async def execute_connector_command(
    connector_id: str,
    company_id: str,
    action: str,
    payload: dict[str, Any],
    *,
    command: dict[str, Any] | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Send one command and return the normalized successful response.

    Raises:
      ActionNotSupported / PayloadNotSupported - the Bridge cannot do this; nothing was sent
      ConnectorOffline       - nothing was sent
      CommandUncertain       - timeout/disconnect; outcome unknown (record UNCERTAIN)
      ConnectorCommandFailed - connector reported a definitive failure

    Pass a prebuilt `command` when the caller needs the message/correlation ids
    up front (e.g. to persist a job before sending).
    """
    command = command or build_command(connector_id, company_id, action, payload)
    wire = adapter.to_connector(command)  # may raise ActionNotSupported / PayloadNotSupported before anything is sent
    # The response was already normalized by the WebSocket endpoint (adapter.from_connector, once).
    response = await manager.send_command(
        connector_id,
        wire,
        timeout=timeout or get_settings().command_timeout_seconds,
    )

    if response.get("type") == COMMAND_FAILED:
        err = response.get("error") or {}
        raise ConnectorCommandFailed(
            err.get("message", "Tally operation failed"),
            code=err.get("code", "TALLY_ERROR"),
            details=err,
        )
    return response
