"""Prepaid credit wallet: singleton settings, default packs, free starter grant, and atomic reserve/settle/refund."""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domains.ai_assistant.models import AIRechargePack, AISettings, AIWallet, AIWalletTransaction
from app.domains.billing.models import TrialDevice

DEFAULT_PACKS = (
    ("Starter Pack", 9900, 9900, 0, "Great for trying AI templates and handwritten bills.", 1),
    ("Growth Pack", 29900, 29900, 2100, "Most popular — includes +7% bonus credits.", 2),
    ("CA Firm Pack", 99900, 99900, 15100, "Best value — includes +15% bonus credits.", 3),
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def ensure_settings(session: AsyncSession) -> AISettings:
    settings_row = await session.get(AISettings, 1)
    if settings_row is not None:
        return settings_row
    cfg = get_settings()
    settings_row = AISettings(
        id=1,
        free_starter_credits=500,
        usd_to_inr_rate=84.0,
        markup_multiplier=3.0,
        credits_per_inr=100,
        default_text_model=cfg.openrouter_text_model,
        default_vision_model=cfg.openrouter_vision_model,
        default_fallback_model=cfg.openrouter_fallback_model,
        data_collection_policy=cfg.openrouter_data_collection if cfg.openrouter_data_collection in {"deny", "allow"} else "deny",
        max_user_keys=5,
        max_vision_pages=cfg.ai_max_vision_pages,
        byok_requires_active_subscription=False,
        upi_id="rahulkrraj0@axl",
    )
    session.add(settings_row)
    await session.flush()
    return settings_row


async def ensure_default_packs(session: AsyncSession) -> list[AIRechargePack]:
    existing = (await session.execute(select(AIRechargePack).order_by(AIRechargePack.sort_order, AIRechargePack.amount_paise))).scalars().all()
    if existing:
        return list(existing)
    created = []
    for name, amount_paise, credits, bonus, description, order in DEFAULT_PACKS:
        pack = AIRechargePack(
            name=name,
            amount_paise=amount_paise,
            credits=credits,
            bonus_credits=bonus,
            description=description,
            is_active=True,
            sort_order=order,
        )
        session.add(pack)
        created.append(pack)
    await session.commit()
    return created


async def ensure_wallet(session: AsyncSession, organization_id: uuid.UUID) -> AIWallet:
    wallet = (
        await session.execute(select(AIWallet).where(AIWallet.organization_id == organization_id))
    ).scalar_one_or_none()
    if wallet is not None:
        return wallet
    wallet = AIWallet(
        organization_id=organization_id,
        balance_credits=0,
        free_grant_claimed=False,
        allow_platform_fallback_after_byok=True,
        lifetime_recharged_credits=0,
        lifetime_used_credits=0,
        low_balance_threshold=200,
    )
    session.add(wallet)
    await session.flush()
    return wallet


async def _device_blocks_free_grant(session: AsyncSession, organization_id: uuid.UUID) -> bool:
    """Reuse TrialDevice anti-abuse: block if another org already registered a device linked to this org's fingerprint."""
    org_hashes = (
        await session.execute(
            select(TrialDevice.fingerprint_hash).where(TrialDevice.organization_id == organization_id)
        )
    ).scalars().all()
    if not org_hashes:
        return False
    other_claimed = (
        await session.execute(
            select(func.count(AIWallet.id))
            .join(TrialDevice, TrialDevice.organization_id == AIWallet.organization_id)
            .where(
                TrialDevice.fingerprint_hash.in_(org_hashes),
                AIWallet.organization_id != organization_id,
                AIWallet.free_grant_claimed.is_(True),
            )
        )
    ).scalar_one()
    return bool(other_claimed)


async def claim_free_starter_credits(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    user_id: str,
    email_verified: bool,
) -> tuple[bool, int, str]:
    """Grant free starter credits once per verified org (anti-abuse via TrialDevice)."""
    if not email_verified:
        return False, 0, "Verify your email address to claim free starter AI credits."
    settings_row = await ensure_settings(session)
    grant = int(settings_row.free_starter_credits)
    if grant <= 0:
        return False, 0, "Free starter credits are currently disabled."
    wallet = await ensure_wallet(session, organization_id)
    if wallet.free_grant_claimed:
        return False, 0, "Free starter credits have already been claimed for this organization."
    if await _device_blocks_free_grant(session, organization_id):
        return False, 0, "Free starter credits were already claimed from this device."

    result = await session.execute(
        update(AIWallet)
        .where(AIWallet.organization_id == organization_id, AIWallet.free_grant_claimed.is_(False))
        .values(
            balance_credits=AIWallet.balance_credits + grant,
            free_grant_claimed=True,
            updated_at=utcnow(),
        )
    )
    if not result.rowcount:
        await session.rollback()
        return False, 0, "Free starter credits have already been claimed."
    await session.refresh(wallet)
    session.add(
        AIWalletTransaction(
            organization_id=organization_id,
            user_id=user_id,
            tx_type="free_grant",
            credits_delta=grant,
            balance_after=int(wallet.balance_credits),
            note=f"Free starter AI credits ({grant} credits)",
        )
    )
    await session.commit()
    return True, grant, f"Added {grant} free starter AI credits."


def credits_for_usage(settings_row: AISettings, *, provider_cost_usd: float) -> int:
    """Convert raw OpenRouter USD cost to integer platform credits (minimum 1 credit when cost > 0)."""
    if provider_cost_usd <= 0:
        return 0
    inr = provider_cost_usd * float(settings_row.usd_to_inr_rate) * float(settings_row.markup_multiplier)
    return max(1, int(math.ceil(inr * int(settings_row.credits_per_inr))))


async def reserve_credits(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    user_id: str | None,
    amount: int,
    reference_id: str,
    note: str,
) -> bool:
    """Atomically reserve credits before calling a platform API key."""
    if amount <= 0:
        return True
    await ensure_wallet(session, organization_id)
    await session.commit()
    res = await session.execute(
        update(AIWallet)
        .where(AIWallet.organization_id == organization_id, AIWallet.balance_credits >= amount)
        .values(balance_credits=AIWallet.balance_credits - amount, updated_at=utcnow())
    )
    if not res.rowcount:
        await session.rollback()
        return False
    wallet = (
        await session.execute(select(AIWallet).where(AIWallet.organization_id == organization_id))
    ).scalar_one()
    session.add(
        AIWalletTransaction(
            organization_id=organization_id,
            user_id=user_id,
            tx_type="reserve",
            credits_delta=-amount,
            balance_after=int(wallet.balance_credits),
            reference_id=reference_id,
            note=note[:300],
        )
    )
    await session.commit()
    return True


async def settle_reserved_credits(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    user_id: str | None,
    reserved: int,
    actual: int,
    reference_id: str,
    note: str,
) -> int:
    """Settle a prior reservation: refund unused amount or debit small overage safely (floor at 0)."""
    diff = reserved - actual  # > 0 means refund; < 0 means extra debit
    wallet = await ensure_wallet(session, organization_id)
    if diff > 0:
        await session.execute(
            update(AIWallet)
            .where(AIWallet.organization_id == organization_id)
            .values(
                balance_credits=AIWallet.balance_credits + diff,
                lifetime_used_credits=AIWallet.lifetime_used_credits + actual,
                updated_at=utcnow(),
            )
        )
        await session.refresh(wallet)
        session.add(
            AIWalletTransaction(
                organization_id=organization_id,
                user_id=user_id,
                tx_type="settle_refund",
                credits_delta=diff,
                balance_after=int(wallet.balance_credits),
                reference_id=reference_id,
                note=f"Unused reserve refunded ({note})"[:300],
            )
        )
    elif diff < 0:
        extra = abs(diff)
        # Never go negative if balance is lower than overage; charge what's left.
        to_charge = min(extra, max(0, int(wallet.balance_credits)))
        actual_total = reserved + to_charge
        await session.execute(
            update(AIWallet)
            .where(AIWallet.organization_id == organization_id)
            .values(
                balance_credits=AIWallet.balance_credits - to_charge,
                lifetime_used_credits=AIWallet.lifetime_used_credits + actual_total,
                updated_at=utcnow(),
            )
        )
        await session.refresh(wallet)
        if to_charge > 0:
            session.add(
                AIWalletTransaction(
                    organization_id=organization_id,
                    user_id=user_id,
                    tx_type="usage_debit",
                    credits_delta=-to_charge,
                    balance_after=int(wallet.balance_credits),
                    reference_id=reference_id,
                    note=f"Actual usage adjustment ({note})"[:300],
                )
            )
        actual = actual_total
    else:
        await session.execute(
            update(AIWallet)
            .where(AIWallet.organization_id == organization_id)
            .values(
                lifetime_used_credits=AIWallet.lifetime_used_credits + actual,
                updated_at=utcnow(),
            )
        )
    await session.commit()
    return actual


async def refund_reservation(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    user_id: str | None,
    reserved: int,
    reference_id: str,
    note: str,
) -> None:
    if reserved <= 0:
        return
    await session.execute(
        update(AIWallet)
        .where(AIWallet.organization_id == organization_id)
        .values(balance_credits=AIWallet.balance_credits + reserved, updated_at=utcnow())
    )
    wallet = await ensure_wallet(session, organization_id)
    await session.refresh(wallet)
    session.add(
        AIWalletTransaction(
            organization_id=organization_id,
            user_id=user_id,
            tx_type="full_refund",
            credits_delta=reserved,
            balance_after=int(wallet.balance_credits),
            reference_id=reference_id,
            note=note[:300],
        )
    )
    await session.commit()


async def credit_wallet(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    user_id: str | None,
    tx_type: str,
    credits_delta: int,
    reference_id: str | None,
    note: str,
    is_recharge: bool = False,
) -> AIWallet:
    wallet = await ensure_wallet(session, organization_id)
    if credits_delta < 0 and int(wallet.balance_credits) + credits_delta < 0:
        raise ValueError("Adjustment would make the wallet balance negative.")
    values: dict = {
        "balance_credits": AIWallet.balance_credits + credits_delta,
        "updated_at": utcnow(),
    }
    if is_recharge and credits_delta > 0:
        values["lifetime_recharged_credits"] = AIWallet.lifetime_recharged_credits + credits_delta
    await session.execute(update(AIWallet).where(AIWallet.organization_id == organization_id).values(**values))
    await session.refresh(wallet)
    session.add(
        AIWalletTransaction(
            organization_id=organization_id,
            user_id=user_id,
            tx_type=tx_type,
            credits_delta=credits_delta,
            balance_after=int(wallet.balance_credits),
            reference_id=reference_id,
            note=note[:300],
        )
    )
    return wallet
