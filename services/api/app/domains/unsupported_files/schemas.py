import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class UnsupportedFileOut(BaseModel):
    id: uuid.UUID
    source: str
    organization_id: uuid.UUID
    organization_name: str | None = None
    company_id: uuid.UUID | None = None
    company_name: str | None = None
    reported_by: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    error_message: str
    status: str
    occurrences: int
    created_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None = None
    resolved_by: str | None = None


class UnsupportedFileStatusUpdate(BaseModel):
    status: Literal["open", "resolved"]
