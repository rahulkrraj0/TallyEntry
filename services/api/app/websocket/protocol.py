"""Backend-internal message contract (protocol_version 1.0).

These names are OUR normalized contract: the rest of the backend only ever sees
these envelopes. The TallyEntry Bridge speaks its own wire format (see
INTEGRATION.md); `ConnectorAdapter` in dispatcher.py is the single place where
the two are translated.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

PROTOCOL_VERSION = "1.0"

# Connector -> backend
CONNECTOR_REGISTER = "connector.register"
CONNECTOR_HEARTBEAT = "connector.heartbeat"
COMMAND_ACCEPTED = "command.accepted"
COMMAND_COMPLETED = "command.completed"
COMMAND_FAILED = "command.failed"
# Asynchronous job lifecycle event from the Bridge (accepted / completed / failed / uncertain).
# Unlike command.* it is matched to a SyncJob by job_id, so it still works after a timeout or reconnect.
JOB_EVENT = "job.event"

# Backend -> connector actions (sent with type="command")
ACTION_COMPANY_DISCOVER = "company.discover"
ACTION_LEDGER_LIST = "ledger.list"
ACTION_LEDGER_GROUPS = "ledger.groups"
ACTION_LEDGER_GET = "ledger.get"
ACTION_LEDGER_CREATE = "ledger.create"
ACTION_LEDGER_UPDATE = "ledger.update"
ACTION_LEDGER_DELETE = "ledger.delete"
ACTION_VOUCHER_CREATE = "voucher.create"
ACTION_VOUCHER_UPDATE = "voucher.update"
ACTION_VOUCHER_CANCEL = "voucher.cancel"
# Catalog master mutations (groups, stock items, units, godowns, cost centres)
ACTION_GROUP_CREATE = "group.create"
ACTION_GROUP_UPDATE = "group.update"
ACTION_GROUP_DELETE = "group.delete"
ACTION_STOCK_GROUP_CREATE = "stock_group.create"
ACTION_STOCK_GROUP_UPDATE = "stock_group.update"
ACTION_STOCK_GROUP_DELETE = "stock_group.delete"
ACTION_STOCK_ITEM_CREATE = "stock_item.create"
ACTION_STOCK_ITEM_UPDATE = "stock_item.update"
ACTION_STOCK_ITEM_DELETE = "stock_item.delete"
ACTION_STOCK_CATEGORY_CREATE = "stock_category.create"
ACTION_UNIT_CREATE = "unit.create"
ACTION_UNIT_UPDATE = "unit.update"
ACTION_UNIT_DELETE = "unit.delete"
ACTION_GODOWN_CREATE = "godown.create"
ACTION_GODOWN_UPDATE = "godown.update"
ACTION_GODOWN_DELETE = "godown.delete"
ACTION_COST_CENTRE_CREATE = "cost_centre.create"
ACTION_COST_CENTRE_UPDATE = "cost_centre.update"
ACTION_COST_CENTRE_DELETE = "cost_centre.delete"
ACTION_COST_CATEGORY_CREATE = "cost_category.create"
ACTION_COST_CATEGORY_UPDATE = "cost_category.update"
ACTION_COST_CATEGORY_DELETE = "cost_category.delete"
# Read-only generic queries (any master kind; vouchers with filters). Stateless, safe to repeat.
ACTION_MASTER_LIST = "master.list"
ACTION_VOUCHER_LIST = "voucher.list"

CONNECTOR_MESSAGE_TYPES = {
    CONNECTOR_REGISTER,
    CONNECTOR_HEARTBEAT,
    COMMAND_ACCEPTED,
    COMMAND_COMPLETED,
    COMMAND_FAILED,
    JOB_EVENT,
}

RESPONSE_TYPES = {COMMAND_COMPLETED, COMMAND_FAILED}


class Envelope(BaseModel):
    """Every message in either direction."""

    protocol_version: str = PROTOCOL_VERSION
    message_id: str
    correlation_id: str | None = None
    # SyncJob id. Doubles as the Bridge idempotency key, so a redelivered command can never post twice.
    job_id: str | None = None
    type: str
    action: str | None = None
    connector_id: str | None = None
    company_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    error: dict[str, Any] | None = None


class CommandError(BaseModel):
    code: str = "TALLY_ERROR"
    message: str = "Tally operation failed"


JobStatus = Literal["QUEUED", "SENT", "ACCEPTED", "SUCCEEDED", "FAILED", "UNCERTAIN"]
