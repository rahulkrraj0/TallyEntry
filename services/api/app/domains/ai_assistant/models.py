import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, JsonType


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AISettings(Base):
    """Singleton platform configuration editable from Platform Admin -> AI & Credits."""

    __tablename__ = "ai_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    free_starter_credits: Mapped[int] = mapped_column(BigInteger, default=500)
    usd_to_inr_rate: Mapped[float] = mapped_column(Float, default=84.0)
    markup_multiplier: Mapped[float] = mapped_column(Float, default=3.0)
    credits_per_inr: Mapped[int] = mapped_column(Integer, default=100)  # 100 credits = ₹1 (1 credit = ₹0.01)
    default_text_model: Mapped[str] = mapped_column(String(160), default="google/gemini-2.0-flash-001")
    default_vision_model: Mapped[str] = mapped_column(String(160), default="google/gemini-2.0-flash-001")
    default_fallback_model: Mapped[str] = mapped_column(String(160), default="")
    data_collection_policy: Mapped[str] = mapped_column(String(16), default="deny")
    max_user_keys: Mapped[int] = mapped_column(Integer, default=5)
    max_vision_pages: Mapped[int] = mapped_column(Integer, default=5)
    byok_requires_active_subscription: Mapped[bool] = mapped_column(Boolean, default=False)
    upi_id: Mapped[str] = mapped_column(String(160), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AIAPIKey(Base):
    """Encrypted API key entry for either the platform fallback loop or an organization's BYOK chain."""

    __tablename__ = "ai_api_keys"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_type: Mapped[str] = mapped_column(String(16), index=True)  # "platform" | "organization"
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id"), nullable=True, index=True
    )
    created_by: Mapped[str] = mapped_column(String(64), default="")
    label: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(32), default="openrouter")  # "openrouter" | "openai_compatible"
    base_url: Mapped[str] = mapped_column(String(255), default="https://openrouter.ai/api/v1")
    api_key_encrypted: Mapped[str] = mapped_column(Text)
    key_hint: Mapped[str] = mapped_column(String(32))
    text_model: Mapped[str] = mapped_column(String(160), default="")
    vision_model: Mapped[str] = mapped_column(String(160), default="")
    priority: Mapped[int] = mapped_column(Integer, default=1, index=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(24), default="active")  # active | exhausted | rate_limited | invalid
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(String(300), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AIWallet(Base):
    """Prepaid AI credit wallet, scoped per organization to match OrganizationSubscription."""

    __tablename__ = "ai_wallets"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id"), unique=True, index=True
    )
    balance_credits: Mapped[int] = mapped_column(BigInteger, default=0)
    free_grant_claimed: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_platform_fallback_after_byok: Mapped[bool] = mapped_column(Boolean, default=True)
    lifetime_recharged_credits: Mapped[int] = mapped_column(BigInteger, default=0)
    lifetime_used_credits: Mapped[int] = mapped_column(BigInteger, default=0)
    low_balance_threshold: Mapped[int] = mapped_column(BigInteger, default=200)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AIWalletTransaction(Base):
    """Immutable append-only credit passbook."""

    __tablename__ = "ai_wallet_transactions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tx_type: Mapped[str] = mapped_column(String(24), index=True)
    # free_grant | recharge | reserve | settle_refund | usage_debit | full_refund | admin_adjustment
    credits_delta: Mapped[int] = mapped_column(BigInteger)
    balance_after: Mapped[int] = mapped_column(BigInteger)
    reference_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AIRechargePack(Base):
    """Admin-defined prepaid credit packs users can purchase via UPI."""

    __tablename__ = "ai_recharge_packs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(80))
    amount_paise: Mapped[int] = mapped_column(Integer)
    credits: Mapped[int] = mapped_column(BigInteger)
    bonus_credits: Mapped[int] = mapped_column(BigInteger, default=0)
    description: Mapped[str] = mapped_column(String(240), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AIRechargeRequest(Base):
    """UPI recharge submission reviewed manually by Platform Admin (mirrors SubscriptionPayment)."""

    __tablename__ = "ai_recharge_requests"
    __table_args__ = (
        UniqueConstraint("payment_reference", name="uq_ai_recharge_payment_reference"),
        Index(
            "uq_ai_recharge_pending_org",
            "organization_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    requested_by_user_id: Mapped[str] = mapped_column(String(64))
    pack_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_recharge_packs.id", ondelete="SET NULL"), nullable=True
    )
    pack_name: Mapped[str] = mapped_column(String(80))
    amount_paise: Mapped[int] = mapped_column(Integer)
    credits_to_add: Mapped[int] = mapped_column(BigInteger)
    payment_reference: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)  # pending | approved | rejected
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(500), nullable=True)


class AICache(Base):
    """Response cache keyed by (org, fingerprint/sha256, task, prompt_version) -> 0 tokens & 0 credits on retry."""

    __tablename__ = "ai_cache"
    __table_args__ = (
        UniqueConstraint("organization_id", "cache_key", "task", "prompt_version", name="uq_ai_cache_entry"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    cache_key: Mapped[str] = mapped_column(String(64), index=True)
    task: Mapped[str] = mapped_column(String(40))
    prompt_version: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(160))
    response_json: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AIUsageLog(Base):
    """Telemetry for cost tracking, net profit calculation, and debugging (never stores invoice/bank content)."""

    __tablename__ = "ai_usage_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    company_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    task: Mapped[str] = mapped_column(String(40), index=True)
    key_owner_type: Mapped[str] = mapped_column(String(16))  # byok | platform | env | cache
    key_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    model: Mapped[str] = mapped_column(String(160), default="")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    provider_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    credits_charged: Mapped[int] = mapped_column(BigInteger, default=0)
    cached: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), default="succeeded")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
