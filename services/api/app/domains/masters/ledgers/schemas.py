from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class LedgerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    parent_group: str = Field(min_length=1)
    opening_balance: Decimal = Decimal("0")
    narration: str | None = None
    bank_account_number: str | None = Field(default=None, min_length=6, max_length=20, pattern=r"^\d+$")


class LedgerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    parent_group: str | None = None
    opening_balance: Decimal | None = None
    narration: str | None = None


class LedgerResponse(BaseModel):
    tally_id: str | None = None
    name: str
    parent_group: str
    opening_balance: Decimal = Decimal("0")


class MutationResult(BaseModel):
    """Result of a create/update/delete.

    status is SUCCEEDED, FAILED or UNCERTAIN. UNCERTAIN means the request may
    have been applied in Tally; check the job / refresh before retrying.
    """

    job_id: str
    status: str
    result: dict[str, Any] | None = None
    error: str | None = None
