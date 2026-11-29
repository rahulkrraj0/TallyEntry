from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.dependencies import CompanyContext, get_company_context
from app.domains.jobs.models import SyncJob
from app.domains.masters.ledgers.schemas import LedgerCreate, LedgerUpdate, MutationResult
from app.domains.masters.ledgers.service import ledger_service
from app.websocket.dispatcher import ConnectorCommandFailed
from app.websocket.manager import CommandUncertain, ConnectorOffline

router = APIRouter(prefix="/companies", tags=["Ledgers"])


async def _read(call):
    """Run a read and translate connector errors into HTTP errors."""
    try:
        return await call
    except ConnectorOffline:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Connector is offline")
    except CommandUncertain as exc:
        # Reads are safe to retry, so this is a plain gateway timeout.
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, f"Connector did not respond: {exc.reason}")
    except ConnectorCommandFailed as exc:
        if exc.code == "NOT_FOUND":
            raise HTTPException(status.HTTP_404_NOT_FOUND, exc.message)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, exc.message)


def _mutation_response(job: SyncJob, response: Response) -> MutationResult:
    # SUCCEEDED -> 200, FAILED -> 422, UNCERTAIN -> 202 (outcome unknown; reconcile).
    if job.status == "FAILED":
        response.status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    elif job.status == "UNCERTAIN":
        response.status_code = status.HTTP_202_ACCEPTED
    return MutationResult(job_id=str(job.id), status=job.status, result=job.result_payload, error=job.error)


@router.get("/{company_id}/ledgers")
async def list_ledgers(ctx: CompanyContext = Depends(get_company_context)):
    return await _read(ledger_service.list_ledgers(ctx))

@router.get("/{company_id}/ledger-groups")
async def list_ledger_groups(ctx: CompanyContext = Depends(get_company_context)):
    return await _read(ledger_service.list_groups(ctx))


@router.post("/{company_id}/ledgers", response_model=MutationResult)
async def create_ledger(
    data: LedgerCreate,
    response: Response,
    ctx: CompanyContext = Depends(get_company_context),
):
    job = await ledger_service.create_ledger(ctx, data.model_dump(mode="json"))
    return _mutation_response(job, response)


@router.get("/{company_id}/ledgers/{ledger_id}")
async def get_ledger(ledger_id: str, ctx: CompanyContext = Depends(get_company_context)):
    return await _read(ledger_service.get_ledger(ctx, ledger_id))


@router.patch("/{company_id}/ledgers/{ledger_id}", response_model=MutationResult)
async def update_ledger(
    ledger_id: str,
    data: LedgerUpdate,
    response: Response,
    ctx: CompanyContext = Depends(get_company_context),
):
    changes = data.model_dump(mode="json", exclude_unset=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No fields to update")
    job = await ledger_service.update_ledger(ctx, ledger_id, changes)
    return _mutation_response(job, response)


@router.delete("/{company_id}/ledgers/{ledger_id}", response_model=MutationResult)
async def delete_ledger(
    ledger_id: str,
    response: Response,
    ctx: CompanyContext = Depends(get_company_context),
):
    job = await ledger_service.delete_ledger(ctx, ledger_id)
    return _mutation_response(job, response)
