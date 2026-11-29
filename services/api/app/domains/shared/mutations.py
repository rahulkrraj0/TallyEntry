from fastapi import Response, status
from pydantic import BaseModel
from typing import Any

from app.domains.jobs.models import SyncJob


class MutationResult(BaseModel):
    """status is SUCCEEDED, FAILED or UNCERTAIN. UNCERTAIN means the request may have been applied in Tally: check before retrying."""

    job_id: str
    status: str
    result: dict[str, Any] | None = None
    error: str | None = None


def mutation_response(job: SyncJob, response: Response) -> MutationResult:
    # SUCCEEDED -> 200, FAILED -> 422, UNCERTAIN -> 202 (outcome unknown; reconcile). Same contract as the ledger endpoints.
    if job.status == "FAILED":
        response.status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    elif job.status == "UNCERTAIN":
        response.status_code = status.HTTP_202_ACCEPTED
    return MutationResult(job_id=str(job.id), status=job.status, result=job.result_payload, error=job.error)
