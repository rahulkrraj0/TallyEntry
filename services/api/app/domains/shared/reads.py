"""Shared plumbing for read-only endpoints: translate connector errors to HTTP, and fetch masters / vouchers through the Bridge."""

import logging
import uuid
from datetime import date
from typing import Any

from fastapi import HTTPException, status

from app.core.dependencies import CompanyContext
from app.websocket.dispatcher import ActionNotSupported, PayloadNotSupported, execute_connector_command
from app.websocket.dispatcher import ConnectorCommandFailed
from app.websocket.manager import CommandUncertain, ConnectorOffline
from app.websocket.protocol import ACTION_MASTER_LIST, ACTION_VOUCHER_LIST

logger = logging.getLogger("tallyentry.reads")

# One frame must fit the connection's message limit; vouchers with their lines are the heavy part.
LINES_PAGE_SIZE = 200
SUMMARY_PAGE_SIZE = 500
MAX_VOUCHERS_PER_REPORT = 5000


async def connector_read(call):
    """Run a read and translate connector errors into HTTP errors (same mapping as the ledger endpoints)."""
    try:
        return await call
    except ConnectorOffline:
        logger.warning("connector_read failed: connector offline")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Connector is offline")
    except CommandUncertain as exc:
        logger.warning("connector_read timeout: %s", exc.reason)
        # Reads are safe to retry, so this is a plain gateway timeout.
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, f"Connector did not respond: {exc.reason}")
    except ConnectorCommandFailed as exc:
        logger.warning("connector_read failed: code=%s message=%s", exc.code, exc.message)
        if exc.code == "NOT_FOUND":
            raise HTTPException(status.HTTP_404_NOT_FOUND, exc.message)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, exc.message)
    except PayloadNotSupported as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    except ActionNotSupported as exc:
        raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, str(exc))


def base_payload(ctx: CompanyContext) -> dict[str, Any]:
    # Identify the Tally company explicitly so a command can never run against whichever company happens to be open.
    return {"tally_company_guid": ctx.company.tally_guid, "tally_company_name": ctx.company.name}


async def fetch_masters(
    ctx: CompanyContext, kind: str, *, start: date | None = None, end: date | None = None
) -> list[dict[str, str]]:
    payload = {**base_payload(ctx), "kind": kind}
    if start:
        payload["from"] = start.isoformat()
    if end:
        payload["to"] = end.isoformat()
    response = await connector_read(
        execute_connector_command(str(ctx.connector_id), str(ctx.company.id), ACTION_MASTER_LIST, payload)
    )
    return response.get("payload", {}).get("rows", [])


async def fetch_voucher_page(
    ctx: CompanyContext,
    *,
    start: date | None,
    end: date | None,
    types: list[str] | None = None,
    ledger: str | None = None,
    stock_item: str | None = None,
    guid: str | None = None,
    include_entries: bool = False,
    ledger_statement: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        **base_payload(ctx),
        "include_entries": include_entries,
        "ledger_statement": ledger_statement,
        "limit": limit,
        "offset": offset,
    }
    if start:
        payload["from"] = start.isoformat()
    if end:
        payload["to"] = end.isoformat()
    if types:
        payload["voucher_types"] = types
    for key, value in (("ledger", ledger), ("stock_item", stock_item), ("guid", guid)):
        if value:
            payload[key] = value
    response = await connector_read(
        execute_connector_command(str(ctx.connector_id), str(ctx.company.id), ACTION_VOUCHER_LIST, payload)
    )
    return response.get("payload", {})


async def fetch_all_vouchers(
    ctx: CompanyContext,
    *,
    start: date | None,
    end: date | None,
    types: list[str] | None = None,
    ledger: str | None = None,
    stock_item: str | None = None,
    include_entries: bool = True,
    ledger_statement: bool = False,
    max_vouchers: int = MAX_VOUCHERS_PER_REPORT,
) -> list[dict[str, Any]]:
    """Every voucher matching the filter, read page by page. Refuses (422) rather than silently truncating a report."""
    page_size = LINES_PAGE_SIZE if include_entries else SUMMARY_PAGE_SIZE
    collected: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = await fetch_voucher_page(
            ctx, start=start, end=end, types=types, ledger=ledger, stock_item=stock_item,
            include_entries=include_entries, ledger_statement=ledger_statement, limit=page_size, offset=offset,
        )
        if page.get("total", 0) > max_vouchers:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"The period holds {page['total']} vouchers; narrow the date range to at most {max_vouchers}.",
            )
        batch = page.get("vouchers", [])
        collected.extend(batch)
        offset += page_size
        if not batch or offset >= page.get("total", 0):
            return collected


def new_reference() -> str:
    """Bridge needs a Reference on every voucher (it is the key used to prove a posting after a lost response)."""
    return "WEB-" + uuid.uuid4().hex[:12].upper()
