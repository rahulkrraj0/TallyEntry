import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ConnectorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class ConnectorUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=255)



class ConnectorResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    online: bool = False
    paired: bool = False
    last_seen_at: datetime | None = None
    revoked: bool = False
    # Latest heartbeat from the Bridge: Tally instances, the companies open in them (name + GUID, to put in the
    # Bridge's Companies setting), job counters. Visible to members of the owning organization only.
    device_info: dict | None = None


class PairingCodeIssued(BaseModel):
    """Shown exactly once. Only the hash is stored. The operator types this into the Bridge (PairingCode)."""

    connector_id: uuid.UUID
    pairing_code: str
    pairing_expires_at: datetime


class ConnectorCreated(ConnectorResponse):
    device_token: str  # shown once; kept for existing clients
    pairing_code: str
    pairing_expires_at: datetime


class PairRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    device_id: str = Field(min_length=1, max_length=64)
    device_name: str = Field(default="", max_length=255)
    machine_fingerprints: list[str] = Field(default_factory=list)


class PairResponse(BaseModel):
    connector_id: uuid.UUID
    device_token: str


class ConnectorTestResponse(BaseModel):
    success: bool
    tested_at: datetime
    company_count: int
    message: str


class ConnectorLogResponse(BaseModel):
    event: str
    occurred_at: datetime
    message: str | None = None
