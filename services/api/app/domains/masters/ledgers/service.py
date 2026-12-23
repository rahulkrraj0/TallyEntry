from typing import Any

from app.core.dependencies import CompanyContext
from app.domains.jobs.models import SyncJob
from app.domains.jobs.service import run_command_job
from app.websocket.dispatcher import execute_connector_command
from app.websocket.protocol import (
    ACTION_LEDGER_CREATE,
    ACTION_LEDGER_DELETE,
    ACTION_LEDGER_GROUPS,
    ACTION_LEDGER_GET,
    ACTION_LEDGER_LIST,
    ACTION_LEDGER_UPDATE,
)


class LedgerService:
    """Thin layer over the connector. Reads go straight through; writes are jobs."""

    async def list_ledgers(self, ctx: CompanyContext) -> dict[str, Any]:
        response = await execute_connector_command(
            str(ctx.connector_id), str(ctx.company.id), ACTION_LEDGER_LIST, self._base(ctx)
        )
        return response.get("payload", {})

    async def list_groups(self, ctx: CompanyContext) -> dict[str, Any]:
        response = await execute_connector_command(
            str(ctx.connector_id), str(ctx.company.id), ACTION_LEDGER_GROUPS, self._base(ctx)
        )
        return response.get("payload", {})

    async def get_ledger(self, ctx: CompanyContext, ledger_id: str) -> dict[str, Any]:
        response = await execute_connector_command(
            str(ctx.connector_id),
            str(ctx.company.id),
            ACTION_LEDGER_GET,
            {**self._base(ctx), "ledger_id": ledger_id},
        )
        return response.get("payload", {})

    async def create_ledger(self, ctx: CompanyContext, data: dict[str, Any]) -> SyncJob:
        return await self._mutate(ctx, ACTION_LEDGER_CREATE, {**self._base(ctx), **data})

    async def update_ledger(self, ctx: CompanyContext, ledger_id: str, data: dict[str, Any]) -> SyncJob:
        return await self._mutate(ctx, ACTION_LEDGER_UPDATE, {**self._base(ctx), "ledger_id": ledger_id, **data})

    async def delete_ledger(self, ctx: CompanyContext, ledger_id: str) -> SyncJob:
        # Tally decides whether deletion is allowed (e.g. ledger has vouchers);
        # its refusal comes back as a FAILED job with Tally's message.
        return await self._mutate(ctx, ACTION_LEDGER_DELETE, {**self._base(ctx), "ledger_id": ledger_id})

    @staticmethod
    def _base(ctx: CompanyContext) -> dict[str, Any]:
        # Identify the Tally company explicitly so a command can never run
        # against whichever company happens to be open in Tally.
        return {"tally_company_guid": ctx.company.tally_guid, "tally_company_name": ctx.company.name}

    @staticmethod
    async def _mutate(ctx: CompanyContext, action: str, payload: dict[str, Any]) -> SyncJob:
        job = await run_command_job(
            ctx.session,
            user=ctx.user,
            connector_id=ctx.connector_id,
            company_id=ctx.company.id,
            action=action,
            payload=payload,
        )
        if job.status in ("SUCCEEDED", "UNCERTAIN"):
            from app.domains.documents.service import invalidate_tally_masters_cache

            invalidate_tally_masters_cache(ctx.company.id, "ledger")
        return job


ledger_service = LedgerService()
