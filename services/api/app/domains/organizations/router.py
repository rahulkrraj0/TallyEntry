"""Team management: members and invitations for the signed-in user's organization."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.dependencies import get_current_user, require_admin, require_verified_admin
from app.core.security import CurrentUser
from app.domains.auth import service, sessions
from app.domains.auth.email import send_invite_email
from app.domains.auth.models import Organization, OrganizationInvite, OrganizationMember, User
from app.domains.auth.ratelimit import invite_limiter
from app.domains.auth.schemas import _clean_email

router = APIRouter(prefix="/organizations", tags=["Team"])


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    email_verified: bool
    mfa_enabled: bool


class InviteOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    created_at: datetime
    expires_at: datetime


class InviteCreate(BaseModel):
    email: str
    role: str = "member"


class RoleUpdate(BaseModel):
    role: str


def _org_id(user: CurrentUser) -> uuid.UUID:
    return uuid.UUID(user.organization_id)


@router.get("/members", response_model=list[MemberOut])
async def list_members(user: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    rows = await session.execute(
        select(User, OrganizationMember)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(OrganizationMember.organization_id == _org_id(user))
        .order_by(OrganizationMember.created_at)
    )
    return [
        MemberOut(
            user_id=u.id,
            email=u.email,
            full_name=u.full_name,
            role=m.role,
            email_verified=u.email_verified_at is not None,
            mfa_enabled=u.mfa_enabled_at is not None,
        )
        for u, m in rows.all()
    ]


async def _member(session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> OrganizationMember:
    member = (
        await session.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    return member


@router.patch("/members/{user_id}", response_model=MemberOut)
async def change_role(
    user_id: uuid.UUID,
    data: RoleUpdate,
    user: CurrentUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Owners set roles. An owner's own role cannot be changed here (ownership transfer is not built)."""
    if user.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can change roles")
    if data.role not in service.ASSIGNABLE_ROLES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Role must be admin or member")
    member = await _member(session, _org_id(user), user_id)
    if member.role == "owner":
        raise HTTPException(status.HTTP_409_CONFLICT, "An owner's role cannot be changed")
    member.role = data.role
    await session.commit()
    target = await session.get(User, user_id)
    return MemberOut(
        user_id=target.id,
        email=target.email,
        full_name=target.full_name,
        role=member.role,
        email_verified=target.email_verified_at is not None,
        mfa_enabled=target.mfa_enabled_at is not None,
    )


@router.delete("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    user_id: uuid.UUID, user: CurrentUser = Depends(require_admin), session: AsyncSession = Depends(get_session)
):
    if str(user_id) == user.user_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot remove yourself")
    org_id = _org_id(user)
    member = await _member(session, org_id, user_id)
    if member.role == "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "An owner cannot be removed")
    if member.role == "admin" and user.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can remove an admin")
    await session.delete(member)
    await sessions.revoke_all_for_user(session, user_id, org_id)  # their refresh tokens for this org end now
    await session.commit()  # access tokens stop working immediately: membership is re-checked per request


@router.get("/invites", response_model=list[InviteOut])
async def list_invites(user: CurrentUser = Depends(require_admin), session: AsyncSession = Depends(get_session)):
    now = func.now()
    rows = await session.execute(
        select(OrganizationInvite)
        .where(
            OrganizationInvite.organization_id == _org_id(user),
            OrganizationInvite.accepted_at.is_(None),
            OrganizationInvite.revoked_at.is_(None),
            OrganizationInvite.expires_at > now,
        )
        .order_by(OrganizationInvite.created_at.desc())
    )
    return [InviteOut.model_validate(i, from_attributes=True) for i in rows.scalars()]


@router.post("/invites", response_model=InviteOut, status_code=status.HTTP_201_CREATED)
async def create_invite(
    data: InviteCreate,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_admin),
    session: AsyncSession = Depends(get_session),
):
    if invite_limiter.blocked(user.user_id):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many invitations. Try again later.")
    invite_limiter.record(user.user_id)
    try:
        email = _clean_email(data.email)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))

    inviter = await session.get(User, uuid.UUID(user.user_id))
    org = await session.get(Organization, _org_id(user))
    try:
        invite, token = await service.create_invite(
            session, organization_id=org.id, inviter=inviter, inviter_role=user.role, email=email, role=data.role
        )
    except service.InviteError as exc:
        raise HTTPException(exc.status, exc.message)
    background.add_task(
        send_invite_email, email, token, organization=org.name, inviter=inviter.full_name, role=invite.role
    )
    return InviteOut.model_validate(invite, from_attributes=True)


@router.delete("/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invite(
    invite_id: uuid.UUID, user: CurrentUser = Depends(require_admin), session: AsyncSession = Depends(get_session)
):
    invite = await session.get(OrganizationInvite, invite_id)
    if invite is None or invite.organization_id != _org_id(user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    if invite.accepted_at is None and invite.revoked_at is None:
        invite.revoked_at = datetime.now(timezone.utc)
        await session.commit()
