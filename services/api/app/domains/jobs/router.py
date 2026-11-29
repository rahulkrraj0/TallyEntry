import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.dependencies import get_current_user
from app.core.security import CurrentUser
from app.domains.jobs import service
from app.domains.jobs.schemas import JobResponse, ResolveJobRequest

router = APIRouter(prefix="/jobs", tags=["Jobs"])


@router.get("", response_model=list[JobResponse])
async def list_jobs(
    status: str | None = Query(None, description="Filter by status (QUEUED, SENT, SUCCEEDED, FAILED, UNCERTAIN)"),
    action: str | None = Query(None, description="Filter by action name substring"),
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return await service.list_jobs(
        session,
        uuid.UUID(user.organization_id),
        status=status,
        action=action,
        from_date=from_date,
        to_date=to_date,
        limit=limit,
        offset=offset,
    )


@router.post("/{job_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_job(
    job_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    await service.cancel_queued_job(session, uuid.UUID(user.organization_id), job_id)


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(
    job_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    job = await service.get_job(session, uuid.UUID(user.organization_id), job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


@router.post("/{job_id}/retry", response_model=JobResponse)
async def retry_job(
    job_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return await service.retry_job(session, uuid.UUID(user.organization_id), job_id)


@router.post("/{job_id}/resolve", response_model=JobResponse)
async def resolve_job(
    job_id: uuid.UUID,
    data: ResolveJobRequest,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return await service.resolve_job(
        session,
        uuid.UUID(user.organization_id),
        job_id,
        target_status=data.status,
        note=data.note,
    )


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job(
    job_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    deleted = await service.delete_job(session, uuid.UUID(user.organization_id), job_id)
    if not deleted:
        raise HTTPException(404, "Job not found")
