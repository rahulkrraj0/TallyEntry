import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.security import CurrentUser, decode_user_token
from app.domains.auth.models import OrganizationMember, User
from app.domains.billing.models import OrganizationSubscription
from app.domains.companies import service as companies_service
from app.domains.companies.models import TallyCompany
from app.domains.connectors.models import Connector
from app.websocket.manager import manager

AUTH_COOKIE_NAME = "tallyentry_token"


async def get_current_user(request: Request, session: AsyncSession = Depends(get_session)) -> CurrentUser:
    """Authenticate the browser user from the auth cookie (or a Bearer header).

    The JWT is only a pointer: the user, their active state, their membership in the token's
    organization and their role are re-read from the database on every request, so disabling a
    user, removing a member or resetting a password takes effect immediately.
    """
    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not token:
        token = request.cookies.get(AUTH_COOKIE_NAME, "")
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        claims = decode_user_token(token)
        user_id, org_id = uuid.UUID(claims.user_id), uuid.UUID(claims.organization_id)
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")

    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    if user.sessions_valid_after and claims.issued_at < user.sessions_valid_after.timestamp():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired. Please sign in again.")

    member = (
        await session.execute(
            select(OrganizationMember).where(
                OrganizationMember.user_id == user_id, OrganizationMember.organization_id == org_id
            )
        )
    ).scalar_one_or_none()
    if member is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")

    return CurrentUser(user_id=str(user_id), organization_id=str(org_id), role=member.role, issued_at=claims.issued_at,
                       email_verified=user.email_verified_at is not None)


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.role not in {"owner", "admin"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin role required")
    return user


def require_verified_admin(user: CurrentUser = Depends(require_admin)) -> CurrentUser:
    """Admin actions that affect other people or devices need a verified email address."""
    if not user.email_verified:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Verify your email address to do this")
    return user


@dataclass(frozen=True)
class CompanyContext:
    user: CurrentUser
    company: TallyCompany
    connector_id: uuid.UUID
    session: AsyncSession
    has_upload_subscription: bool = False


async def _check_active_subscription(
    session: AsyncSession, organization_id: uuid.UUID,
) -> bool:
    """Return True when the organization has a currently-valid, active subscription."""
    subscription = (
        await session.execute(
            select(OrganizationSubscription).where(
                OrganizationSubscription.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if subscription is None:
        return False
    if subscription.status == "legacy":
        return True  # legacy orgs keep full access
    if subscription.status not in {"active", "trial"} or subscription.expires_at is None:
        return False
    expiry = subscription.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return expiry > datetime.now(timezone.utc)


async def _check_upload_subscription(
    session: AsyncSession, organization_id: uuid.UUID,
) -> bool:
    """Uploads require a paid active plan; trial and pending plans remain read-only."""
    subscription = (
        await session.execute(
            select(OrganizationSubscription).where(
                OrganizationSubscription.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    if subscription is None:
        return False
    if subscription.status == "legacy":
        return True
    if subscription.status != "active" or subscription.expires_at is None:
        return False
    expiry = subscription.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return expiry > datetime.now(timezone.utc)


async def get_company_access(
    company_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> CompanyContext:
    """Authorize access to one company and resolve its connector, WITHOUT requiring the connector to be online.

    For work that only touches our own database (reviewing a bank statement import, listing results).
    - The company must belong to the user's organization (404 otherwise, so the
      existence of other organizations' companies is not revealed).
    - The assigned connector must belong to the same organization and not be revoked.
    """
    company = await session.get(TallyCompany, company_id)
    if company is None or str(company.organization_id) != user.organization_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")

    connector = await session.get(Connector, company.connector_id)
    if (
        connector is None
        or connector.organization_id != company.organization_id
        or connector.revoked_at is not None
    ):
        connector = await companies_service.get_only_active_connector(session, company.organization_id)
        if connector is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "No authorized connector assigned to this company")
        company.connector_id = connector.id
        await session.commit()

    has_upload_subscription = await _check_upload_subscription(session, company.organization_id)

    return CompanyContext(
        user=user,
        company=company,
        connector_id=connector.id,
        session=session,
        has_upload_subscription=has_upload_subscription,
    )


async def get_company_upload_access(
    ctx: CompanyContext = Depends(get_company_access),
) -> CompanyContext:
    """Reject uploads during trials and whenever there is no currently paid active subscription."""
    if not ctx.has_upload_subscription:
        raise HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            "An active subscription is required to upload files. Open Billing & Subscription to renew.",
        )
    return ctx


async def get_company_context(ctx: CompanyContext = Depends(get_company_access)) -> CompanyContext:
    """Like get_company_access, plus: the connector must be online; otherwise 503 and nothing is queued."""
    if not manager.is_online(str(ctx.connector_id)):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Connector is offline")
    return ctx
