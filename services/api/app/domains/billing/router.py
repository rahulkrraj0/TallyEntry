import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_session
from app.core.dependencies import get_current_user
from app.core.security import CurrentUser, generate_referral_code
from app.domains.auth.models import Organization, OrganizationMember, User
from app.domains.auth.sessions import revoke_all_for_user
from app.domains.billing.models import (
    OrganizationSubscription,
    PlatformAdminAudit,
    ReferralReward,
    SubscriptionPayment,
)
from app.domains.billing.constants import TRIAL_DAYS

router = APIRouter(prefix="/billing", tags=["Billing"])
admin_router = APIRouter(prefix="/billing/admin", tags=["Platform billing administration"])
SUBSCRIPTION_PRICE_PAISE = 110000
REFERRAL_REWARD_PAISE = 10000
SUBSCRIPTION_DAYS = 28


class PaymentSubmission(BaseModel):
    payment_reference: str = Field(min_length=6, max_length=128)

    @field_validator("payment_reference")
    @classmethod
    def normalize_reference(cls, value: str) -> str:
        return value.strip().upper()


class PaymentDecision(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class PaymentReject(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class AdminActionReason(BaseModel):
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Provide a reason of at least 3 characters")
        return value


class UserActivationUpdate(AdminActionReason):
    is_active: bool


class DeleteAccountRequest(AdminActionReason):
    pass


class PayoutDetails(BaseModel):
    payout_upi_id: str = Field(min_length=6, max_length=160)
    payout_contact_phone: str = Field(min_length=8, max_length=20)

    @field_validator("payout_upi_id")
    @classmethod
    def validate_upi(cls, value: str) -> str:
        import re
        value = value.strip().lower()
        if not re.match(r"^[A-Za-z0-9._-]{2,}@[A-Za-z0-9.-]{2,}$", value):
            raise ValueError("Enter a valid UPI ID")
        return value

    @field_validator("payout_contact_phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        import re
        digits = re.sub(r"\D", "", value)
        if not 10 <= len(digits) <= 15:
            raise ValueError("Enter a valid contact number")
        return digits



async def require_platform_admin(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> User:
    account = await session.get(User, uuid.UUID(user.user_id))
    allowed = {email.strip().lower() for email in get_settings().platform_admin_emails}
    if (
        account is None
        or account.email.lower() not in allowed
        or account.email_verified_at is None
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Verified platform administrator account required")
    return account


async def _get_or_create_subscription(
    session: AsyncSession, organization_id: uuid.UUID
) -> OrganizationSubscription:
    account = (
        await session.execute(
            select(OrganizationSubscription).where(
                OrganizationSubscription.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if account is not None:
        return account

    # Existing organizations keep their current access when billing is introduced.
    account = OrganizationSubscription(
        organization_id=organization_id,
        referral_code=generate_referral_code(),
        status="legacy",
    )
    session.add(account)
    await session.flush()
    return account


def _payment_out(payment: SubscriptionPayment) -> dict:
    return {
        "id": payment.id,
        "payment_reference": payment.payment_reference,
        "amount_paise": payment.amount_paise,
        "status": payment.status,
        "submitted_at": payment.submitted_at,
        "decided_at": payment.decided_at,
        "decision_note": payment.decision_note,
    }


@router.get("")
async def get_billing(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    org_id = uuid.UUID(user.organization_id)
    subscription = await _get_or_create_subscription(session, org_id)
    account = await session.get(User, uuid.UUID(user.user_id))
    payments = (
        await session.execute(
            select(SubscriptionPayment)
            .where(SubscriptionPayment.organization_id == org_id)
            .order_by(SubscriptionPayment.submitted_at.desc())
            .limit(20)
        )
    ).scalars().all()
    rewards = (
        await session.execute(
            select(
                func.coalesce(func.sum(ReferralReward.amount_paise), 0),
                func.coalesce(func.sum(ReferralReward.amount_paise).filter(
                    ReferralReward.status == "accrued"
                ), 0),
            ).where(ReferralReward.referrer_organization_id == org_id)
        )
    ).one()
    earned_paise, balance_paise = rewards
    await session.commit()
    now = datetime.now(timezone.utc)
    state = subscription.status
    if state == "active" and subscription.expires_at:
        expiry = subscription.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= now:
            state = "expired"
    elif state == "trial" and subscription.expires_at:
        expiry = subscription.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= now:
            state = "expired"
    return {
        "organization_id": org_id,
        "status": state,
        "starts_at": subscription.starts_at,
        "expires_at": subscription.expires_at,
        "price_paise": SUBSCRIPTION_PRICE_PAISE,
        "term_days": SUBSCRIPTION_DAYS,
        "trial_days": TRIAL_DAYS,
        "referral_code": subscription.referral_code if user.role == "owner" else None,
        "referral_rewards_paise": earned_paise,
        "referral_earned_paise": earned_paise,
        "referral_balance_paise": balance_paise,
        "payout_upi_id": subscription.payout_upi_id,
        "payout_contact_phone": account.contact_phone if account else None,
        "activation_count": subscription.activation_count,
        "payments": [_payment_out(payment) for payment in payments],
    }


@router.post("/payments", status_code=status.HTTP_201_CREATED)
async def submit_payment(
    data: PaymentSubmission,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if user.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the organization owner can submit subscription payments")
    reference = data.payment_reference.strip().upper()
    if len(reference) < 6:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter a valid payment reference")
    org_id = uuid.UUID(user.organization_id)
    pending = (
        await session.execute(
            select(SubscriptionPayment.id).where(
                SubscriptionPayment.organization_id == org_id,
                SubscriptionPayment.status == "pending",
            )
        )
    ).scalar_one_or_none()
    if pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "A payment is already waiting for review")
    payment = SubscriptionPayment(
        organization_id=org_id,
        payment_reference=reference,
        amount_paise=SUBSCRIPTION_PRICE_PAISE,
        status="pending",
    )
    session.add(payment)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "That payment reference has already been submitted")
    await session.refresh(payment)
    return _payment_out(payment)


@router.patch("/payout-details")
async def update_payout_details(
    data: PayoutDetails,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if user.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the organization owner can update referral payout details")
    subscription = await _get_or_create_subscription(session, uuid.UUID(user.organization_id))
    subscription.payout_upi_id = data.payout_upi_id
    account = await session.get(User, uuid.UUID(user.user_id))
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    account.contact_phone = data.payout_contact_phone
    subscription.updated_at = datetime.now(timezone.utc)
    await session.commit()
    return {
        "payout_upi_id": subscription.payout_upi_id,
        "payout_contact_phone": account.contact_phone,
    }


@admin_router.get("/overview")
async def admin_overview(
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    rows = (
        await session.execute(
            select(Organization, OrganizationSubscription)
            .outerjoin(
                OrganizationSubscription,
                OrganizationSubscription.organization_id == Organization.id,
            )
            .order_by(Organization.created_at.desc())
        )
    ).all()
    organizations = []
    for organization, subscription in rows:
        if subscription is None:
            subscription = await _get_or_create_subscription(session, organization.id)
        owner = (
            await session.execute(
                select(User)
                .join(OrganizationMember, OrganizationMember.user_id == User.id)
                .where(
                    OrganizationMember.organization_id == organization.id,
                    OrganizationMember.role == "owner",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        member_count = await session.scalar(
            select(func.count()).select_from(OrganizationMember).where(
                OrganizationMember.organization_id == organization.id
            )
        )
        organizations.append({
            "organization_id": organization.id,
            "organization_name": organization.name,
            "owner_email": owner.email if owner else None,
            "owner_name": owner.full_name if owner else None,
            "owner_contact_phone": owner.contact_phone if owner else None,
            "payout_upi_id": subscription.payout_upi_id,
            "member_count": member_count or 0,
            "referral_code": subscription.referral_code,
            "referred_by_organization_id": subscription.referred_by_organization_id,
            "subscription_status": subscription.status,
            "starts_at": subscription.starts_at,
            "expires_at": subscription.expires_at,
            "activation_count": subscription.activation_count,
        })
    payments = (
        await session.execute(
            select(SubscriptionPayment, Organization.name)
            .join(Organization, Organization.id == SubscriptionPayment.organization_id)
            .order_by(SubscriptionPayment.submitted_at.desc())
            .limit(200)
        )
    ).all()
    rewards = (
        await session.execute(
            select(ReferralReward, Organization.name)
            .join(Organization, Organization.id == ReferralReward.referrer_organization_id)
            .order_by(ReferralReward.created_at.desc())
            .limit(500)
        )
    ).all()
    payout_due_rows = (
        await session.execute(
            select(
                Organization.id,
                Organization.name,
                User.full_name,
                User.email,
                User.contact_phone,
                OrganizationSubscription.payout_upi_id,
                func.coalesce(func.sum(ReferralReward.amount_paise), 0),
            )
            .join(OrganizationSubscription, OrganizationSubscription.organization_id == ReferralReward.referrer_organization_id)
            .join(Organization, Organization.id == ReferralReward.referrer_organization_id)
            .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                ReferralReward.status == "accrued",
                OrganizationMember.role == "owner",
            )
            .group_by(
                Organization.id,
                Organization.name,
                User.full_name,
                User.email,
                User.contact_phone,
                OrganizationSubscription.payout_upi_id,
            )
        )
    ).all()
    users = (await session.execute(select(User).order_by(User.created_at.desc()))).scalars().all()
    membership_rows = (
        await session.execute(
            select(OrganizationMember.user_id, Organization.id, Organization.name, OrganizationMember.role)
            .join(Organization, Organization.id == OrganizationMember.organization_id)
        )
    ).all()
    memberships_by_user: dict[uuid.UUID, list[dict[str, object]]] = {}
    for user_id, organization_id, organization_name, role in membership_rows:
        memberships_by_user.setdefault(user_id, []).append({
            "id": organization_id,
            "name": organization_name,
            "role": role,
        })
    all_users = []
    for account in users:
        all_users.append({
            "user_id": account.id,
            "email": account.email,
            "full_name": account.full_name,
            "contact_phone": account.contact_phone,
            "is_active": account.is_active,
            "is_deleted": account.deleted_at is not None,
            "email_verified": account.email_verified_at is not None,
            "mfa_enabled": account.mfa_enabled_at is not None,
            "created_at": account.created_at,
            "organizations": memberships_by_user.get(account.id, []),
        })
    await session.commit()
    return {
        "organizations": organizations,
        "users": all_users,
        "payments": [
            {**_payment_out(payment), "organization_id": payment.organization_id, "organization_name": name}
            for payment, name in payments
        ],
        "referral_rewards": [
            {
                "id": reward.id,
                "referrer_organization_id": reward.referrer_organization_id,
                "referrer_organization_name": name,
                "referred_organization_id": reward.referred_organization_id,
                "payment_id": reward.payment_id,
                "amount_paise": reward.amount_paise,
                "status": reward.status,
                "created_at": reward.created_at,
                "paid_at": reward.paid_at,
            }
            for reward, name in rewards
        ],
        "payouts_due": [
            {
                "organization_id": org_id,
                "organization_name": org_name,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "owner_contact_phone": payout_phone,
                "payout_upi_id": payout_upi,
                "amount_paise": amount_paise,
            }
            for org_id, org_name, owner_name, owner_email, payout_phone, payout_upi, amount_paise in payout_due_rows
        ],
    }


@admin_router.get("/audit")
async def admin_audit(
    limit: int = Query(default=25, ge=1, le=25),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    total = await session.scalar(select(func.count()).select_from(PlatformAdminAudit)) or 0
    rows = (
        await session.execute(
            select(PlatformAdminAudit, User.email, Organization.name)
            .join(User, User.id == PlatformAdminAudit.actor_user_id)
            .outerjoin(Organization, Organization.id == PlatformAdminAudit.organization_id)
            .order_by(PlatformAdminAudit.created_at.desc(), PlatformAdminAudit.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return {
        "items": [
            {
                "id": entry.id,
                "actor_email": actor_email,
                "organization_name": organization_name,
                "target_user_id": entry.target_user_id,
                "payment_id": entry.payment_id,
                "action": entry.action,
                "reason": entry.reason,
                "created_at": entry.created_at,
            }
            for entry, actor_email, organization_name in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@admin_router.post("/organizations/{organization_id}/grant-28-days")
async def grant_subscription(
    organization_id: uuid.UUID,
    data: AdminActionReason,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    organization = await session.get(Organization, organization_id)
    if organization is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    subscription = await _get_or_create_subscription(session, organization_id)
    now = datetime.now(timezone.utc)
    expiry = subscription.expires_at
    if expiry and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    start = expiry if expiry and expiry > now else now
    subscription.starts_at = subscription.starts_at or start
    subscription.expires_at = start + timedelta(days=SUBSCRIPTION_DAYS)
    subscription.status = "active"
    subscription.updated_at = now
    session.add(PlatformAdminAudit(
        actor_user_id=admin.id,
        organization_id=organization_id,
        payment_id=None,
        action="subscription_granted",
        reason=data.reason,
    ))
    await session.commit()
    return {"message": "Subscription granted for 28 days", "expires_at": subscription.expires_at}


@admin_router.patch("/users/{user_id}/active")
async def update_user_access(
    user_id: uuid.UUID,
    data: UserActivationUpdate,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    if user_id == admin.id and not data.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot disable your own platform administrator account")
    target = await session.get(User, user_id, with_for_update=True)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if target.deleted_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This account was deleted and cannot be reactivated")
    allowed_admins = {email.strip().lower() for email in get_settings().platform_admin_emails}
    if not data.is_active and target.email.lower() in allowed_admins:
        active_admins = await session.scalar(
            select(func.count()).select_from(User).where(
                User.is_active.is_(True),
                User.email.in_(allowed_admins),
                User.email_verified_at.is_not(None),
            )
        )
        if (active_admins or 0) <= 1:
            raise HTTPException(status.HTTP_409_CONFLICT, "At least one active, verified platform administrator must remain")
    target.is_active = data.is_active
    if not data.is_active:
        target.sessions_valid_after = datetime.now(timezone.utc)
        await revoke_all_for_user(session, target.id)
    session.add(PlatformAdminAudit(
        actor_user_id=admin.id,
        organization_id=None,
        payment_id=None,
        target_user_id=target.id,
        action="user_activated" if data.is_active else "user_deactivated",
        reason=data.reason,
    ))
    await session.commit()
    return {"message": "User access updated", "is_active": target.is_active}


@admin_router.delete("/users/{user_id}")
async def delete_user_account(
    user_id: uuid.UUID,
    data: DeleteAccountRequest,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    if user_id == admin.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot delete your own platform administrator account")
    target = await session.get(User, user_id, with_for_update=True)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if target.deleted_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This account has already been deleted")

    owns_organization = await session.scalar(
        select(func.count()).select_from(OrganizationMember).where(
            OrganizationMember.user_id == target.id,
            OrganizationMember.role == "owner",
        )
    )
    if owns_organization:
        raise HTTPException(status.HTTP_409_CONFLICT, "Transfer organization ownership before deleting this account")

    allowed_admins = {email.strip().lower() for email in get_settings().platform_admin_emails}
    if target.email.strip().lower() in allowed_admins and target.email_verified_at is not None:
        remaining_admins = await session.scalar(
            select(func.count()).select_from(User).where(
                User.id != target.id,
                User.is_active.is_(True),
                User.deleted_at.is_(None),
                User.email.in_(allowed_admins),
                User.email_verified_at.is_not(None),
            )
        )
        if (remaining_admins or 0) < 1:
            raise HTTPException(status.HTTP_409_CONFLICT, "At least one active verified platform administrator must remain")

    now = datetime.now(timezone.utc)
    target.is_active = False
    target.deleted_at = now
    target.sessions_valid_after = now
    await revoke_all_for_user(session, target.id)
    session.add(PlatformAdminAudit(
        actor_user_id=admin.id,
        organization_id=None,
        payment_id=None,
        target_user_id=target.id,
        action="user_deleted",
        reason=data.reason,
    ))
    await session.commit()
    return {"message": "Account deleted. Organization and accounting records were retained."}


@admin_router.post("/payments/{payment_id}/approve")
async def approve_payment(
    payment_id: uuid.UUID,
    data: PaymentDecision,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    payment = await session.get(SubscriptionPayment, payment_id, with_for_update=True)
    if payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payment submission not found")
    if payment.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "This payment submission has already been reviewed")
    subscription = (
        await session.execute(
            select(OrganizationSubscription)
            .where(OrganizationSubscription.organization_id == payment.organization_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if subscription is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Organization subscription record is missing")

    now = datetime.now(timezone.utc)
    current_expiry = subscription.expires_at
    if current_expiry and current_expiry.tzinfo is None:
        current_expiry = current_expiry.replace(tzinfo=timezone.utc)
    start = current_expiry if current_expiry and current_expiry > now else now
    is_renewal = subscription.activation_count > 0
    subscription.starts_at = subscription.starts_at or start
    subscription.expires_at = start + timedelta(days=SUBSCRIPTION_DAYS)
    subscription.status = "active"
    subscription.activation_count += 1
    subscription.updated_at = now
    payment.status = "approved"
    payment.decided_at = now
    payment.decided_by_user_id = admin.id
    payment.decision_note = data.note.strip() if data.note else "Payment manually verified by administrator"
    session.add(PlatformAdminAudit(
        actor_user_id=admin.id,
        organization_id=payment.organization_id,
        payment_id=payment.id,
        action="payment_approved",
        reason=payment.decision_note,
    ))
    if is_renewal and subscription.referred_by_organization_id:
        session.add(ReferralReward(
            referrer_organization_id=subscription.referred_by_organization_id,
            referred_organization_id=payment.organization_id,
            payment_id=payment.id,
            amount_paise=REFERRAL_REWARD_PAISE,
            status="accrued",
        ))
    await session.commit()
    return {
        "message": "Payment approved and subscription activated for 28 days",
        "expires_at": subscription.expires_at,
        "referral_reward_paise": REFERRAL_REWARD_PAISE if is_renewal and subscription.referred_by_organization_id else 0,
    }


@admin_router.post("/payments/{payment_id}/reject")
async def reject_payment(
    payment_id: uuid.UUID,
    data: PaymentReject,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    payment = await session.get(SubscriptionPayment, payment_id, with_for_update=True)
    if payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payment submission not found")
    if payment.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "This payment submission has already been reviewed")
    payment.status = "rejected"
    payment.decided_at = datetime.now(timezone.utc)
    payment.decided_by_user_id = admin.id
    payment.decision_note = data.reason.strip()
    session.add(PlatformAdminAudit(
        actor_user_id=admin.id,
        organization_id=payment.organization_id,
        payment_id=payment.id,
        action="payment_rejected",
        reason=payment.decision_note,
    ))
    await session.commit()
    return {"message": "Payment submission rejected"}


@admin_router.post("/rewards/{reward_id}/mark-paid")
async def mark_referral_reward_paid(
    reward_id: uuid.UUID,
    data: PaymentDecision,
    admin: User = Depends(require_platform_admin),
    session: AsyncSession = Depends(get_session),
):
    reward = await session.get(ReferralReward, reward_id, with_for_update=True)
    if reward is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Referral reward not found")
    if reward.status != "accrued":
        raise HTTPException(status.HTTP_409_CONFLICT, "This referral reward has already been paid")
    now = datetime.now(timezone.utc)
    reward.status = "paid"
    reward.paid_at = now
    session.add(PlatformAdminAudit(
        actor_user_id=admin.id,
        organization_id=reward.referrer_organization_id,
        payment_id=None,
        action="referral_reward_marked_paid",
        reason=data.note.strip() if data.note else "Administrator confirmed manual referral reward payout",
    ))
    await session.commit()
    return {"message": "Referral reward marked as paid"}
