import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import generate_referral_code
from app.domains.auth import totp
from app.domains.auth.mfa_crypto import decrypt_secret, encrypt_secret
from app.domains.auth.models import (
    EmailVerificationToken,
    MfaRecoveryCode,
    Organization,
    OrganizationInvite,
    OrganizationMember,
    PasswordResetToken,
    User,
)
from app.domains.billing.models import OrganizationSubscription
from app.domains.auth.sessions import revoke_all_for_user
from app.domains.auth.passwords import (
    DUMMY_HASH,
    generate_reset_token,
    hash_password,
    hash_reset_token,
    verify_password,
)


class AuthError(Exception):
    """Base for errors the router turns into HTTP responses."""


class EmailTaken(AuthError):
    pass


class InvalidReferralCode(AuthError):
    pass


class SelfReferralCode(AuthError):
    pass


class InvalidCredentials(AuthError):
    pass


class UnknownEmail(AuthError):
    pass


class WrongPassword(AuthError):
    pass


class AccountDisabled(AuthError):
    pass


class InvalidResetToken(AuthError):
    pass


class NotAMember(AuthError):
    pass


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    return (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()


async def memberships(session: AsyncSession, user_id: uuid.UUID) -> list[tuple[Organization, OrganizationMember]]:
    rows = await session.execute(
        select(Organization, OrganizationMember)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(OrganizationMember.user_id == user_id)
        .order_by(OrganizationMember.created_at)
    )
    return [(org, member) for org, member in rows.all()]


async def register(
    session: AsyncSession, *, full_name: str, organization_name: str, email: str, password: str,
    contact_phone: str,
    referral_code: str | None = None,
):
    """Create a user plus their first organization (as owner). Returns (user, org, member)."""
    if await get_user_by_email(session, email):
        raise EmailTaken()
    referred_by = None
    if referral_code:
        referred_by = (
            await session.execute(
                select(OrganizationSubscription).where(
                    OrganizationSubscription.referral_code == referral_code.upper()
                )
            )
        ).scalar_one_or_none()
        if referred_by is None:
            raise InvalidReferralCode()
        referrer_owner = (
            await session.execute(
                select(User)
                .join(OrganizationMember, OrganizationMember.user_id == User.id)
                .where(
                    OrganizationMember.organization_id == referred_by.organization_id,
                    OrganizationMember.role == "owner",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if referrer_owner is not None and referrer_owner.email.lower() == email.lower():
            raise SelfReferralCode()
    user = User(email=email, password_hash=hash_password(password), full_name=full_name, contact_phone=contact_phone)
    org = Organization(name=organization_name)
    session.add_all([user, org])
    await session.flush()
    member = OrganizationMember(organization_id=org.id, user_id=user.id, role="owner")
    session.add_all([
        member,
        OrganizationSubscription(
            organization_id=org.id,
            referral_code=generate_referral_code(),
            referred_by_organization_id=referred_by.organization_id if referred_by else None,
            status="trial_pending",
        ),
    ])
    try:
        await session.commit()  # unique email also enforced by the database (race between two sign-ups)
    except IntegrityError:
        await session.rollback()
        raise EmailTaken()
    return user, org, member


async def authenticate(
    session: AsyncSession, *, email: str, password: str, organization_id: uuid.UUID | None
) -> tuple[User, Organization, OrganizationMember]:
    user = await get_user_by_email(session, email)
    # Always run one password verification so timing does not reveal whether the email exists.
    ok = verify_password(password, user.password_hash if user else DUMMY_HASH)
    if user is None:
        raise UnknownEmail()
    if not ok:
        raise WrongPassword()
    if not user.is_active:
        raise AccountDisabled()

    pairs = await memberships(session, user.id)
    if not pairs:
        raise InvalidCredentials()
    if organization_id is not None:
        pairs = [pair for pair in pairs if pair[0].id == organization_id]
        if not pairs:
            raise InvalidCredentials()
    org, member = pairs[0]
    return user, org, member


async def switch_organization(
    session: AsyncSession, *, user_id: uuid.UUID, organization_id: uuid.UUID
) -> tuple[Organization, OrganizationMember]:
    for org, member in await memberships(session, user_id):
        if org.id == organization_id:
            return org, member
    raise NotAMember()


async def create_reset_token(session: AsyncSession, user: User) -> str:
    token = generate_reset_token()
    session.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=hash_reset_token(token),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=get_settings().reset_token_ttl_minutes),
        )
    )
    await session.commit()
    return token


async def reset_password(session: AsyncSession, *, token: str, new_password: str) -> None:
    row = (
        await session.execute(select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_reset_token(token)))
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if row is None or row.used_at is not None or row.expires_at < now:
        raise InvalidResetToken()
    user = await session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise InvalidResetToken()

    user.password_hash = hash_password(new_password)
    user.sessions_valid_after = now  # signs out every existing access token
    if user.email_verified_at is None:
        user.email_verified_at = now  # they received mail at this address
    row.used_at = now
    await revoke_all_for_user(session, user.id)
    await session.commit()


class InvalidToken(AuthError):
    pass


class MfaError(AuthError):
    pass


class InviteError(AuthError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


# ---------------------------------------------------------------- email verification
async def create_verification_token(session: AsyncSession, user: User) -> str:
    token = generate_reset_token()
    session.add(
        EmailVerificationToken(
            user_id=user.id,
            token_hash=hash_reset_token(token),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=get_settings().verify_token_ttl_hours),
        )
    )
    await session.commit()
    return token


async def verify_email(session: AsyncSession, token: str) -> None:
    row = (
        await session.execute(
            select(EmailVerificationToken).where(EmailVerificationToken.token_hash == hash_reset_token(token))
        )
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if row is None or row.used_at is not None or row.expires_at < now:
        raise InvalidToken()
    user = await session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise InvalidToken()
    user.email_verified_at = user.email_verified_at or now
    row.used_at = now
    await session.commit()


# ---------------------------------------------------------------- MFA (TOTP)
async def begin_mfa_setup(session: AsyncSession, user: User) -> tuple[str, str]:
    if user.mfa_enabled_at is not None:
        raise MfaError("Two-factor authentication is already enabled")
    secret = totp.new_secret()
    user.totp_secret_enc = encrypt_secret(secret)  # pending until a code is confirmed
    await session.commit()
    return secret, totp.otpauth_uri(secret, user.email, get_settings().mfa_issuer)


async def enable_mfa(session: AsyncSession, user: User, code: str) -> list[str]:
    if user.mfa_enabled_at is not None or not user.totp_secret_enc:
        raise MfaError("Start setup first")
    secret = decrypt_secret(user.totp_secret_enc)
    step = totp.verify(secret, code) if secret else None
    if step is None:
        raise MfaError("That code is not correct")
    codes = totp.new_recovery_codes()
    await session.execute(MfaRecoveryCode.__table__.delete().where(MfaRecoveryCode.user_id == user.id))
    session.add_all([MfaRecoveryCode(user_id=user.id, code_hash=totp.hash_recovery_code(c)) for c in codes])
    user.mfa_enabled_at = datetime.now(timezone.utc)
    user.totp_last_step = step
    await session.commit()
    return codes


async def check_second_factor(session: AsyncSession, user: User, *, code: str | None, recovery_code: str | None) -> bool:
    """Accept a current TOTP code (once) or an unused recovery code (once)."""
    if code and user.totp_secret_enc:
        secret = decrypt_secret(user.totp_secret_enc)
        step = totp.verify(secret, code, user.totp_last_step) if secret else None
        if step is not None:
            user.totp_last_step = step
            await session.commit()
            return True
    if recovery_code:
        row = (
            await session.execute(
                select(MfaRecoveryCode).where(
                    MfaRecoveryCode.user_id == user.id,
                    MfaRecoveryCode.code_hash == totp.hash_recovery_code(recovery_code),
                    MfaRecoveryCode.used_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if row is not None:
            row.used_at = datetime.now(timezone.utc)
            await session.commit()
            return True
    return False


async def disable_mfa(session: AsyncSession, user: User) -> None:
    await session.execute(MfaRecoveryCode.__table__.delete().where(MfaRecoveryCode.user_id == user.id))
    user.totp_secret_enc = None
    user.mfa_enabled_at = None
    user.totp_last_step = None
    await session.commit()


# ---------------------------------------------------------------- invitations
from app.domains.auth.roles import ASSIGNABLE_ROLES, can_invite  # noqa: E402


async def create_invite(
    session: AsyncSession, *, organization_id: uuid.UUID, inviter: User, inviter_role: str, email: str, role: str
) -> tuple[OrganizationInvite, str]:
    if not can_invite(inviter_role, role):
        raise InviteError("You cannot invite someone with this role", 403)
    existing_user = await get_user_by_email(session, email)
    if existing_user is not None:
        already = await session.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id, OrganizationMember.user_id == existing_user.id
            )
        )
        if already.scalar_one_or_none() is not None:
            raise InviteError("This person is already a member", 409)

    now = datetime.now(timezone.utc)
    pending = await session.execute(
        select(OrganizationInvite).where(
            OrganizationInvite.organization_id == organization_id,
            OrganizationInvite.email == email,
            OrganizationInvite.accepted_at.is_(None),
            OrganizationInvite.revoked_at.is_(None),
        )
    )
    for old in pending.scalars():
        old.revoked_at = now  # a re-invite replaces the earlier link

    token = generate_reset_token()
    invite = OrganizationInvite(
        organization_id=organization_id,
        email=email,
        role=role,
        token_hash=hash_reset_token(token),
        invited_by=inviter.id,
        expires_at=now + timedelta(days=get_settings().invite_ttl_days),
    )
    session.add(invite)
    await session.commit()
    return invite, token


async def _live_invite(session: AsyncSession, token: str) -> OrganizationInvite:
    invite = (
        await session.execute(select(OrganizationInvite).where(OrganizationInvite.token_hash == hash_reset_token(token)))
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if invite is None or invite.accepted_at or invite.revoked_at or invite.expires_at < now:
        raise InvalidToken()
    return invite


async def preview_invite(session: AsyncSession, token: str) -> tuple[OrganizationInvite, Organization, bool]:
    invite = await _live_invite(session, token)
    org = await session.get(Organization, invite.organization_id)
    exists = await get_user_by_email(session, invite.email) is not None
    return invite, org, exists


async def accept_invite_new_account(
    session: AsyncSession, *, token: str, full_name: str, password: str
) -> tuple[User, Organization, OrganizationMember]:
    invite = await _live_invite(session, token)
    if await get_user_by_email(session, invite.email) is not None:
        raise InviteError("An account with this email already exists. Sign in to accept the invitation.", 409)
    now = datetime.now(timezone.utc)
    user = User(
        email=invite.email,
        password_hash=hash_password(password),
        full_name=full_name,
        email_verified_at=now,  # the invitation link proves control of this mailbox
    )
    session.add(user)
    await session.flush()
    member = OrganizationMember(organization_id=invite.organization_id, user_id=user.id, role=invite.role)
    session.add(member)
    invite.accepted_at = now
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise InviteError("An account with this email already exists. Sign in to accept the invitation.", 409)
    org = await session.get(Organization, invite.organization_id)
    return user, org, member


async def accept_invite_existing(
    session: AsyncSession, *, token: str, user: User
) -> tuple[Organization, OrganizationMember]:
    invite = await _live_invite(session, token)
    if invite.email != user.email:
        raise InviteError("This invitation was sent to a different email address", 403)
    now = datetime.now(timezone.utc)
    member = (
        await session.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == invite.organization_id, OrganizationMember.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if member is None:
        member = OrganizationMember(organization_id=invite.organization_id, user_id=user.id, role=invite.role)
        session.add(member)
    user.email_verified_at = user.email_verified_at or now
    invite.accepted_at = now
    await session.commit()
    org = await session.get(Organization, invite.organization_id)
    return org, member
