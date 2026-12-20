from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domains.ai_assistant.security import validate_model_id


KeyProvider = Literal["openrouter", "openai_compatible"]
KeyStatus = Literal["active", "exhausted", "rate_limited", "invalid"]
TemplateKind = Literal["bank_statement", "invoice"]


class AIKeyCreate(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    provider: KeyProvider = "openrouter"
    base_url: str = Field(default="https://openrouter.ai/api/v1", max_length=255)
    api_key: str = Field(min_length=8, max_length=512)
    text_model: str = Field(default="", max_length=160)
    vision_model: str = Field(default="", max_length=160)
    is_enabled: bool = True

    @field_validator("text_model", "vision_model")
    @classmethod
    def check_model_id(cls, value: str) -> str:
        return validate_model_id(value)


class AIKeyUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=100)
    base_url: str | None = Field(default=None, max_length=255)
    api_key: str | None = Field(default=None, min_length=8, max_length=512)
    text_model: str | None = Field(default=None, max_length=160)
    vision_model: str | None = Field(default=None, max_length=160)
    is_enabled: bool | None = None

    @field_validator("text_model", "vision_model")
    @classmethod
    def check_model_id(cls, value: str | None) -> str | None:
        return None if value is None else validate_model_id(value)


class AIKeyReorder(BaseModel):
    key_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)


class AIKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_type: str
    label: str
    provider: str
    base_url: str
    key_hint: str
    text_model: str
    vision_model: str
    priority: int
    is_enabled: bool
    status: str
    cooldown_until: datetime | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    last_used_at: datetime | None = None
    created_at: datetime


class AIKeyTestOut(BaseModel):
    ok: bool
    status: str
    message: str
    latency_ms: int
    key: AIKeyOut


class AIWalletOut(BaseModel):
    organization_id: uuid.UUID
    balance_credits: int
    balance_inr: float
    credits_per_inr: int
    free_grant_claimed: bool
    free_starter_credits: int
    allow_platform_fallback_after_byok: bool
    lifetime_recharged_credits: int
    lifetime_used_credits: int
    low_balance_threshold: int
    is_low_balance: bool
    upi_id: str
    byok_requires_active_subscription: bool
    has_active_subscription: bool
    max_user_keys: int
    platform_available: bool
    default_text_model: str
    default_vision_model: str


class AIWalletPreferencesUpdate(BaseModel):
    allow_platform_fallback_after_byok: bool | None = None
    low_balance_threshold: int | None = Field(default=None, ge=0, le=1_000_000)


class AIWalletTransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tx_type: str
    credits_delta: int
    balance_after: int
    reference_id: str | None = None
    note: str
    created_at: datetime


class AIRechargePackCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    amount_paise: int = Field(ge=100, le=100_000_000)
    credits: int = Field(ge=1, le=100_000_000)
    bonus_credits: int = Field(default=0, ge=0, le=100_000_000)
    description: str = Field(default="", max_length=240)
    is_active: bool = True
    sort_order: int = 0


class AIRechargePackUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    amount_paise: int | None = Field(default=None, ge=100, le=100_000_000)
    credits: int | None = Field(default=None, ge=1, le=100_000_000)
    bonus_credits: int | None = Field(default=None, ge=0, le=100_000_000)
    description: str | None = Field(default=None, max_length=240)
    is_active: bool | None = None
    sort_order: int | None = None


class AIRechargePackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    amount_paise: int
    credits: int
    bonus_credits: int
    description: str
    is_active: bool
    sort_order: int


class AIRechargeSubmit(BaseModel):
    pack_id: uuid.UUID
    payment_reference: str = Field(min_length=4, max_length=128)


class AIRechargeOut(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str | None = None
    requested_by_user_id: str
    pack_id: uuid.UUID | None = None
    pack_name: str
    amount_paise: int
    credits_to_add: int
    payment_reference: str
    status: str
    submitted_at: datetime
    decided_at: datetime | None = None
    decision_note: str | None = None


class AIRechargeDecision(BaseModel):
    action: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=500)


class AIWalletAdjust(BaseModel):
    credits_delta: int = Field(ge=-10_000_000, le=10_000_000)
    reason: str = Field(min_length=3, max_length=300)


class AISettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    free_starter_credits: int
    usd_to_inr_rate: float
    markup_multiplier: float
    credits_per_inr: int
    default_text_model: str
    default_vision_model: str
    default_fallback_model: str
    data_collection_policy: str
    max_user_keys: int
    max_vision_pages: int
    byok_requires_active_subscription: bool
    upi_id: str
    updated_at: datetime


class AISettingsUpdate(BaseModel):
    free_starter_credits: int | None = Field(default=None, ge=0, le=10_000_000)
    usd_to_inr_rate: float | None = Field(default=None, ge=1.0, le=500.0)
    markup_multiplier: float | None = Field(default=None, ge=1.0, le=20.0)
    credits_per_inr: int | None = Field(default=None, ge=1, le=10_000)
    default_text_model: str | None = Field(default=None, min_length=1, max_length=160)
    default_vision_model: str | None = Field(default=None, min_length=1, max_length=160)
    default_fallback_model: str | None = Field(default=None, max_length=160)
    data_collection_policy: Literal["deny", "allow"] | None = None
    max_user_keys: int | None = Field(default=None, ge=1, le=20)
    max_vision_pages: int | None = Field(default=None, ge=1, le=20)
    byok_requires_active_subscription: bool | None = None
    upi_id: str | None = Field(default=None, max_length=160)

    @field_validator("default_text_model", "default_vision_model", "default_fallback_model")
    @classmethod
    def check_default_model_id(cls, value: str | None) -> str | None:
        return None if value is None else validate_model_id(value)


class AIUsageSummary(BaseModel):
    model: str = ""
    key_owner_type: str = "cache"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    credits_charged: int = 0
    cached: bool = False
    latency_ms: int = 0


class SuggestTemplateRequest(BaseModel):
    kind: TemplateKind
    file_format: Literal["spreadsheet", "pdf"]
    columns: list[str] = Field(default_factory=list, max_length=120)
    sample_rows: list[list[str]] = Field(default_factory=list, max_length=10)
    text_lines: list[str] = Field(default_factory=list, max_length=250)
    document_id: uuid.UUID | None = None


class SuggestTemplateOut(BaseModel):
    suggested_name: str
    mapping: dict[str, str]
    warnings: list[str] = Field(default_factory=list)
    dry_run_valid: bool = False
    dry_run_errors: list[str] = Field(default_factory=list)
    auto_saved: bool = False
    saved_template_id: uuid.UUID | None = None
    saved_template_name: str | None = None
    usage: AIUsageSummary


class AIOcrRequest(BaseModel):
    images: list[str] = Field(default_factory=list, max_length=20)
    max_pages: int = Field(default=20, ge=1, le=20)
    page_offset: int = Field(default=0, ge=0, le=19)
    append: bool = False


class AIOcrOut(BaseModel):
    document_id: uuid.UUID
    pages: list[str]
    is_handwritten: bool
    usage: AIUsageSummary


class AIDraftExtractRequest(BaseModel):
    voucher_type: str | None = Field(default=None, max_length=64)
    text_override: str | None = Field(default=None, max_length=60_000)


class AIDraftLine(BaseModel):
    ledger: str
    amount: str
    side: Literal["Dr", "Cr"]
    is_party: bool = False


class AIDraftVoucher(BaseModel):
    index: int
    voucher_type: str
    date: str | None = None
    reference: str = ""
    narration: str = ""
    party: str = ""
    gstin: str = ""
    invoice_total: str | None = None
    lines: list[AIDraftLine] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class AIDraftExtractOut(BaseModel):
    document_id: uuid.UUID
    vouchers: list[AIDraftVoucher]
    warnings: list[str] = Field(default_factory=list)
    usage: AIUsageSummary


class AIAdminAnalyticsOut(BaseModel):
    recharge_revenue_inr: float
    openrouter_spend_inr: float
    openrouter_spend_usd: float
    free_starter_credits_granted: int
    free_starter_estimated_inr: float
    net_profit_inr: float
    total_calls: int
    cached_calls: int
    byok_calls: int
    platform_calls: int
    failed_calls: int
    total_prompt_tokens: int
    total_completion_tokens: int
    pending_recharges: int
    active_platform_keys: int
    exhausted_platform_keys: int
    recent_usage: list[dict[str, Any]] = Field(default_factory=list)
