import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    company_id: uuid.UUID | None = None
    connector_id: uuid.UUID
    action: str
    status: str
    result_payload: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime
    finished_at: datetime | None = None


class ResolveJobRequest(BaseModel):
    status: str
    note: str | None = None

