"""FastAPI routers for AI keys, prepaid credit wallet, recharges, AI document actions, and Platform Admin AI console."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.dependencies import (
    CompanyContext,
    _check_active_subscription,
    get_company_access,
    get_current_user,
    require_verified_admin,
)
from app.core.security import CurrentUser
from app.domains.ai_assistant import schemas as s
from app.domains.ai_assistant import service
from app.domains.ai_assistant.models import AIRechargePack, AIRechargeRequest, AIWalletTransaction
from app.domains.ai_assistant.wallet import claim_free_starter_credits, ensure_default_packs, ensure_settings
from app.domains.auth.models import Organization, User
from app.domains.auth.ratelimit import AttemptLimiter
from app.domains.billing.models import PlatformAdminAudit
from app.domains.billing.router import require_platform_admin

_key_test_limiter = AttemptLimiter(max_attempts=10, window_seconds=300)
_key_write_limiter = AttemptLimiter(max_attempts=20, window_seconds=300)
_ai_action_limiter = AttemptLimiter(max_attempts=30, window_seconds=300)
_recharge_limiter = AttemptLimiter(max_attempts=5, window_seconds=900)


async def _audit_admin(session: AsyncSession, admin: User, action: str, reason: str) -> None:
    session.add(
        PlatformAdminAudit(
            actor_user_id=uuid.UUID(str(admin.id)),
            organization_id=None,
            action=action[:32],
            reason=reason[:500],
        )
    )
    await session.commit()

router = APIRouter(prefix="/ai", tags=["AI & Credits"])
company_router = APIRouter(prefix="/companies/{company_id}", tags=["AI Document Actions"])
admin_router = APIRouter(prefix="/admin/ai", tags=["Platform Admin AI"])


# ===================================================================== user / org settings


@router.get("/wallet", response_model=s.AIWalletOut)
async def get_wallet(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return await service.get_wallet_out(session, uuid.UUID(user.organization_id))


@router.patch("/wallet", response_model=s.AIWalletOut)
async def update_wallet(
    body: s.AIWalletPreferencesUpdate,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.update_wallet_preferences(session, uuid.UUID(user.organization_id), body)


@router.post("/wallet/claim-starter")
async def claim_starter(
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    ok, granted, msg = await claim_free_starter_credits(
        session,
        organization_id=uuid.UUID(user.organization_id),
        user_id=user.user_id,
        email_verified=user.email_verified,
    )
    if not ok:
        raise HTTPException(status.HTTP_409_CONFLICT, msg)
    wallet = await service.get_wallet_out(session, uuid.UUID(user.organization_id))
    return {"granted_credits": granted, "message": msg, "wallet": wallet}


@router.get("/wallet/transactions", response_model=list[s.AIWalletTransactionOut])
async def list_wallet_transactions(
    limit: int = Query(50, ge=1, le=200),
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    rows = (
        await session.execute(
            select(AIWalletTransaction)
            .where(AIWalletTransaction.organization_id == uuid.UUID(user.organization_id))
            .order_by(AIWalletTransaction.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return [s.AIWalletTransactionOut.model_validate(r) for r in rows]


@router.get("/recharge-packs", response_model=list[s.AIRechargePackOut])
async def list_recharge_packs(
    _: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    packs = await ensure_default_packs(session)
    return [s.AIRechargePackOut.model_validate(p) for p in packs if p.is_active]


@router.get("/recharges", response_model=list[s.AIRechargeOut])
async def list_my_recharges(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    org_id = uuid.UUID(user.organization_id)
    rows = (
        await session.execute(
            select(AIRechargeRequest)
            .where(AIRechargeRequest.organization_id == org_id)
            .order_by(AIRechargeRequest.submitted_at.desc())
            .limit(50)
        )
    ).scalars().all()
    return [
        s.AIRechargeOut(
            id=r.id,
            organization_id=r.organization_id,
            requested_by_user_id=r.requested_by_user_id,
            pack_id=r.pack_id,
            pack_name=r.pack_name,
            amount_paise=r.amount_paise,
            credits_to_add=r.credits_to_add,
            payment_reference=r.payment_reference,
            status=r.status,
            submitted_at=r.submitted_at,
            decided_at=r.decided_at,
            decision_note=r.decision_note,
        )
        for r in rows
    ]


@router.post("/recharges", response_model=s.AIRechargeOut, status_code=status.HTTP_201_CREATED)
async def submit_recharge(
    body: s.AIRechargeSubmit,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    if _recharge_limiter.blocked(user.organization_id):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many recharge submissions. Please wait a few minutes.")
    _recharge_limiter.record(user.organization_id)
    return await service.submit_recharge(
        session,
        organization_id=uuid.UUID(user.organization_id),
        user_id=user.user_id,
        body=body,
    )


@router.get("/keys", response_model=list[s.AIKeyOut])
async def list_org_keys(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return await service.list_keys(session, owner_type="organization", organization_id=uuid.UUID(user.organization_id))


@router.post("/keys", response_model=s.AIKeyOut, status_code=status.HTTP_201_CREATED)
async def create_org_key(
    body: s.AIKeyCreate,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    if _key_write_limiter.blocked(user.organization_id):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many API key changes. Please wait a few minutes.")
    _key_write_limiter.record(user.organization_id)
    org_id = uuid.UUID(user.organization_id)
    has_sub = await _check_active_subscription(session, org_id)
    return await service.create_key(
        session,
        owner_type="organization",
        organization_id=org_id,
        actor_user_id=user.user_id,
        body=body,
        has_active_subscription=has_sub,
    )


@router.patch("/keys/reorder", response_model=list[s.AIKeyOut])
async def reorder_org_keys(
    body: s.AIKeyReorder,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.reorder_keys(
        session,
        owner_type="organization",
        organization_id=uuid.UUID(user.organization_id),
        key_ids=body.key_ids,
    )


@router.patch("/keys/{key_id}", response_model=s.AIKeyOut)
async def update_org_key(
    key_id: uuid.UUID,
    body: s.AIKeyUpdate,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    if _key_write_limiter.blocked(user.organization_id):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many API key changes. Please wait a few minutes.")
    _key_write_limiter.record(user.organization_id)
    return await service.update_key(
        session,
        key_id=key_id,
        owner_type="organization",
        organization_id=uuid.UUID(user.organization_id),
        body=body,
    )


@router.delete("/keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_org_key(
    key_id: uuid.UUID,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    await service.delete_key(
        session,
        key_id=key_id,
        owner_type="organization",
        organization_id=uuid.UUID(user.organization_id),
    )


@router.post("/keys/{key_id}/test", response_model=s.AIKeyTestOut)
async def test_org_key(
    key_id: uuid.UUID,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    if _key_test_limiter.blocked(user.organization_id):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many key tests. Please wait a few minutes.")
    _key_test_limiter.record(user.organization_id)
    return await service.test_key(
        session,
        key_id=key_id,
        owner_type="organization",
        organization_id=uuid.UUID(user.organization_id),
    )


@router.post("/keys/{key_id}/reset", response_model=s.AIKeyOut)
async def reset_org_key(
    key_id: uuid.UUID,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.reset_key_status(
        session,
        key_id=key_id,
        owner_type="organization",
        organization_id=uuid.UUID(user.organization_id),
    )


# ===================================================================== company AI actions


@company_router.post("/ai/suggest-template", response_model=s.SuggestTemplateOut)
async def suggest_template_endpoint(
    body: s.SuggestTemplateRequest,
    ctx: CompanyContext = Depends(get_company_access),
):
    org_key = str(ctx.company.organization_id)
    if _ai_action_limiter.blocked(org_key):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many AI requests. Please wait a moment and try again.")
    _ai_action_limiter.record(org_key)
    return await service.suggest_template(ctx, body)


@company_router.post("/documents/{document_id}/ai/ocr", response_model=s.AIOcrOut)
async def ai_ocr_document(
    document_id: uuid.UUID,
    body: s.AIOcrRequest,
    ctx: CompanyContext = Depends(get_company_access),
):
    org_key = str(ctx.company.organization_id)
    if _ai_action_limiter.blocked(org_key):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many AI requests. Please wait a moment and try again.")
    _ai_action_limiter.record(org_key)
    return await service.transcribe_handwritten_document(ctx, document_id, body)


@company_router.post("/documents/{document_id}/ai/extract-drafts", response_model=s.AIDraftExtractOut)
async def ai_extract_drafts(
    document_id: uuid.UUID,
    body: s.AIDraftExtractRequest,
    ctx: CompanyContext = Depends(get_company_access),
):
    org_key = str(ctx.company.organization_id)
    if _ai_action_limiter.blocked(org_key):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many AI requests. Please wait a moment and try again.")
    _ai_action_limiter.record(org_key)
    return await service.extract_document_drafts(ctx, document_id, body)


# ===================================================================== platform admin


@admin_router.get("/settings", response_model=s.AISettingsOut)
async def admin_get_settings(
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    row = await ensure_settings(session)
    await session.commit()
    return s.AISettingsOut.model_validate(row)


@admin_router.patch("/settings", response_model=s.AISettingsOut)
async def admin_update_settings(
    body: s.AISettingsUpdate,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    row = await ensure_settings(session)
    changed = body.model_dump(exclude_unset=True)
    for field, val in changed.items():
        setattr(row, field, val)
    await session.commit()
    await session.refresh(row)
    await _audit_admin(session, admin, "ai_settings_update", f"Updated fields: {', '.join(sorted(changed.keys()))}")
    return s.AISettingsOut.model_validate(row)


@admin_router.get("/analytics", response_model=s.AIAdminAnalyticsOut)
async def admin_get_analytics(
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.admin_analytics(session)


@admin_router.get("/keys", response_model=list[s.AIKeyOut])
async def admin_list_keys(
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.list_keys(session, owner_type="platform")


@admin_router.post("/keys", response_model=s.AIKeyOut, status_code=status.HTTP_201_CREATED)
async def admin_create_key(
    body: s.AIKeyCreate,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    out = await service.create_key(
        session,
        owner_type="platform",
        organization_id=None,
        actor_user_id=str(admin.id),
        body=body,
    )
    await _audit_admin(session, admin, "ai_platform_key_add", f"Added platform key '{out.label}' ({out.key_hint})")
    return out


@admin_router.patch("/keys/reorder", response_model=list[s.AIKeyOut])
async def admin_reorder_keys(
    body: s.AIKeyReorder,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    out = await service.reorder_keys(session, owner_type="platform", organization_id=None, key_ids=body.key_ids)
    await _audit_admin(session, admin, "ai_platform_key_reorder", f"Reordered {len(out)} platform keys")
    return out


@admin_router.patch("/keys/{key_id}", response_model=s.AIKeyOut)
async def admin_update_key(
    key_id: uuid.UUID,
    body: s.AIKeyUpdate,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    out = await service.update_key(session, key_id=key_id, owner_type="platform", organization_id=None, body=body)
    await _audit_admin(session, admin, "ai_platform_key_update", f"Updated platform key '{out.label}' ({out.key_hint})")
    return out


@admin_router.delete("/keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_key(
    key_id: uuid.UUID,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    await service.delete_key(session, key_id=key_id, owner_type="platform", organization_id=None)
    await _audit_admin(session, admin, "ai_platform_key_delete", f"Deleted platform key {key_id}")


@admin_router.post("/keys/{key_id}/test", response_model=s.AIKeyTestOut)
async def admin_test_key(
    key_id: uuid.UUID,
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.test_key(session, key_id=key_id, owner_type="platform", organization_id=None)


@admin_router.post("/keys/{key_id}/reset", response_model=s.AIKeyOut)
async def admin_reset_key(
    key_id: uuid.UUID,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    out = await service.reset_key_status(session, key_id=key_id, owner_type="platform", organization_id=None)
    await _audit_admin(session, admin, "ai_platform_key_reset", f"Reset cooldown on '{out.label}' ({out.key_hint})")
    return out


@admin_router.get("/recharge-packs", response_model=list[s.AIRechargePackOut])
async def admin_list_packs(
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    packs = await ensure_default_packs(session)
    return [s.AIRechargePackOut.model_validate(p) for p in packs]


@admin_router.post("/recharge-packs", response_model=s.AIRechargePackOut, status_code=status.HTTP_201_CREATED)
async def admin_create_pack(
    body: s.AIRechargePackCreate,
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    pack = AIRechargePack(**body.model_dump())
    session.add(pack)
    await session.commit()
    await session.refresh(pack)
    return s.AIRechargePackOut.model_validate(pack)


@admin_router.patch("/recharge-packs/{pack_id}", response_model=s.AIRechargePackOut)
async def admin_update_pack(
    pack_id: uuid.UUID,
    body: s.AIRechargePackUpdate,
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    pack = await session.get(AIRechargePack, pack_id)
    if pack is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recharge pack not found.")
    for field, val in body.model_dump(exclude_unset=True).items():
        setattr(pack, field, val)
    await session.commit()
    await session.refresh(pack)
    return s.AIRechargePackOut.model_validate(pack)


@admin_router.get("/recharges", response_model=list[s.AIRechargeOut])
async def admin_list_recharges(
    status_filter: Literal["pending", "approved", "rejected", "all"] = Query(default="pending", alias="status"),
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    q = select(AIRechargeRequest, Organization.name).outerjoin(
        Organization, Organization.id == AIRechargeRequest.organization_id
    )
    if status_filter != "all":
        q = q.where(AIRechargeRequest.status == status_filter)
    rows = (await session.execute(q.order_by(AIRechargeRequest.submitted_at.desc()).limit(200))).all()
    return [
        s.AIRechargeOut(
            id=r.id,
            organization_id=r.organization_id,
            organization_name=org_name,
            requested_by_user_id=r.requested_by_user_id,
            pack_id=r.pack_id,
            pack_name=r.pack_name,
            amount_paise=r.amount_paise,
            credits_to_add=r.credits_to_add,
            payment_reference=r.payment_reference,
            status=r.status,
            submitted_at=r.submitted_at,
            decided_at=r.decided_at,
            decision_note=r.decision_note,
        )
        for r, org_name in rows
    ]


@admin_router.patch("/recharges/{recharge_id}", response_model=s.AIRechargeOut)
async def admin_decide_recharge(
    recharge_id: uuid.UUID,
    body: s.AIRechargeDecision,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.decide_recharge(session, recharge_id=recharge_id, admin=admin, body=body)


@admin_router.post("/wallets/{organization_id}/adjust", response_model=s.AIWalletOut)
async def admin_adjust_wallet(
    organization_id: uuid.UUID,
    body: s.AIWalletAdjust,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    return await service.adjust_wallet_admin(session, organization_id=organization_id, admin=admin, body=body)
