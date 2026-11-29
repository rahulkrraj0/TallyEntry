"""Session issuing: short-lived access JWT cookie + rotating refresh token cookie."""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Request, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import AUTH_COOKIE_NAME
from app.core.security import create_access_token
from app.domains.auth.models import OrganizationMember, RefreshToken, User

REFRESH_COOKIE_NAME = "tallyentry_refresh"
RACE_GRACE_SECONDS = 10


class InvalidRefresh(Exception):
    pass


class RefreshRaced(Exception):
    """A concurrent request (e.g. another tab) just rotated this token; the caller should retry."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _cookie_kwargs() -> dict:
    s = get_settings()
    return dict(httponly=True, secure=s.cookie_secure, samesite=s.cookie_samesite, domain=s.cookie_domain)


def set_cookies(response: Response, *, access: str, refresh: str) -> None:
    s = get_settings()
    lifetime = s.refresh_expire_days * 86400
    # The access cookie outlives the JWT inside it, so the web middleware still sees "a session exists"
    # after the 15 minute JWT expires; the API answers 401 and the client refreshes.
    response.set_cookie(AUTH_COOKIE_NAME, access, max_age=lifetime, path="/", **_cookie_kwargs())
    response.set_cookie(REFRESH_COOKIE_NAME, refresh, max_age=lifetime, path=s.refresh_cookie_path, **_cookie_kwargs())


def clear_cookies(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(AUTH_COOKIE_NAME, path="/", domain=s.cookie_domain, secure=s.cookie_secure, httponly=True)
    response.delete_cookie(
        REFRESH_COOKIE_NAME, path=s.refresh_cookie_path, domain=s.cookie_domain, secure=s.cookie_secure, httponly=True
    )


def _new_refresh_row(user_id, org_id, family_id, request: Request) -> tuple[RefreshToken, str]:
    raw = secrets.token_urlsafe(48)
    row = RefreshToken(
        user_id=user_id,
        organization_id=org_id,
        family_id=family_id,
        token_hash=_hash(raw),
        user_agent=(request.headers.get("user-agent") or "")[:255] or None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=get_settings().refresh_expire_days),
    )
    return row, raw


async def revoke_family(session: AsyncSession, family_id: uuid.UUID) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc))
    )


async def revoke_all_for_user(session: AsyncSession, user_id: uuid.UUID, organization_id: uuid.UUID | None = None) -> None:
    stmt = update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
    if organization_id is not None:
        stmt = stmt.where(RefreshToken.organization_id == organization_id)
    await session.execute(stmt.values(revoked_at=datetime.now(timezone.utc)))


async def revoke_presented(session: AsyncSession, request: Request) -> None:
    """Revoke the family of the refresh cookie on this request (logout / org switch)."""
    raw = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw:
        return
    row = (await session.execute(select(RefreshToken).where(RefreshToken.token_hash == _hash(raw)))).scalar_one_or_none()
    if row is not None:
        await revoke_family(session, row.family_id)
        await session.commit()


async def issue_session(
    session: AsyncSession, request: Request, response: Response, user: User, org, member: OrganizationMember
) -> None:
    """Start a new session family for (user, org) and set both cookies."""
    row, raw = _new_refresh_row(user.id, org.id, uuid.uuid4(), request)
    session.add(row)
    await session.commit()
    set_cookies(response, access=create_access_token(str(user.id), str(org.id), member.role), refresh=raw)


async def rotate(session: AsyncSession, request: Request, response: Response) -> None:
    raw = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw:
        raise InvalidRefresh()
    row = (await session.execute(select(RefreshToken).where(RefreshToken.token_hash == _hash(raw)))).scalar_one_or_none()
    if row is None:
        raise InvalidRefresh()

    now = datetime.now(timezone.utc)
    if row.revoked_at is not None:
        if row.replaced_by is not None:
            if (now - row.revoked_at).total_seconds() <= RACE_GRACE_SECONDS:
                raise RefreshRaced()
            # An already-rotated token came back later: treat the family as stolen.
            await revoke_family(session, row.family_id)
            await session.commit()
        raise InvalidRefresh()
    if row.expires_at < now:
        raise InvalidRefresh()

    user = await session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise InvalidRefresh()
    if user.sessions_valid_after and row.created_at < user.sessions_valid_after:
        await revoke_family(session, row.family_id)
        await session.commit()
        raise InvalidRefresh()
    member = (
        await session.execute(
            select(OrganizationMember).where(
                OrganizationMember.user_id == row.user_id, OrganizationMember.organization_id == row.organization_id
            )
        )
    ).scalar_one_or_none()
    if member is None:
        await revoke_family(session, row.family_id)
        await session.commit()
        raise InvalidRefresh()

    successor, new_raw = _new_refresh_row(row.user_id, row.organization_id, row.family_id, request)
    session.add(successor)
    await session.flush()
    row.revoked_at = now
    row.replaced_by = successor.id
    await session.commit()
    set_cookies(
        response,
        access=create_access_token(str(row.user_id), str(row.organization_id), member.role),
        refresh=new_raw,
    )
