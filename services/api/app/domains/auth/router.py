import uuid

import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.dependencies import get_current_user
from app.core.security import CurrentUser, create_mfa_token, decode_mfa_token
from app.domains.auth import service, sessions
from app.domains.auth.email import send_password_reset_email, send_verification_email
from app.domains.auth.passwords import verify_password
from app.domains.auth.ratelimit import (
    forgot_limiter,
    login_limiter,
    mfa_limiter,
    refresh_limiter,
    register_limiter,
    resend_limiter,
)
from app.domains.auth.schemas import (
    AcceptInviteNewRequest,
    ForgotPasswordRequest,
    InvitePreview,
    LoginOut,
    LoginRequest,
    MessageOut,
    MfaCodeRequest,
    MfaDisableRequest,
    MfaEnabledOut,
    MfaSetupOut,
    MfaVerifyRequest,
    OrganizationOut,
    RegisterRequest,
    ResetPasswordRequest,
    SessionOut,
    SwitchOrganizationRequest,
    UpdateProfileRequest,
    TokenRequest,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["Auth"])

TOO_MANY = HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts. Please wait a few minutes and try again.")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _user_out(user) -> UserOut:
    settings = service.get_settings()
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        email_verified=user.email_verified_at is not None,
        mfa_enabled=user.mfa_enabled_at is not None,
        is_platform_admin=(
            user.email.lower() in {email.lower() for email in settings.platform_admin_emails}
            and user.email_verified_at is not None
        ),
        contact_phone=user.contact_phone,
    )


def _session_out(user, org, member, pairs) -> SessionOut:
    return SessionOut(
        user=_user_out(user),
        organization=OrganizationOut(id=org.id, name=org.name, role=member.role),
        organizations=[OrganizationOut(id=o.id, name=o.name, role=m.role) for o, m in pairs],
    )


async def _login_out(session: AsyncSession, user, org, member) -> LoginOut:
    return LoginOut(**_session_out(user, org, member, await service.memberships(session, user.id)).model_dump())


# ------------------------------------------------------------------ sign up / in / out
@router.post("/register", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
async def register(
    data: RegisterRequest,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    ip = _client_ip(request)
    if register_limiter.blocked(ip):
        raise TOO_MANY
    register_limiter.record(ip)
    try:
        user, org, member = await service.register(
            session,
            full_name=data.full_name,
            organization_name=data.organization_name,
            email=data.email,
            contact_phone=data.contact_phone,
            referral_code=data.referral_code,
            password=data.password,
        )
    except service.EmailTaken:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")
    except service.InvalidReferralCode:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That referral code is not valid")
    except service.SelfReferralCode:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "You cannot use your own referral code")
    await sessions.issue_session(session, request, response, user, org, member)
    background.add_task(send_verification_email, user.email, await service.create_verification_token(session, user))
    return _session_out(user, org, member, [(org, member)])


@router.post("/login", response_model=LoginOut)
async def login(
    data: LoginRequest, request: Request, response: Response, session: AsyncSession = Depends(get_session)
):
    key = f"{_client_ip(request)}|{data.email}"
    if login_limiter.blocked(key):
        raise TOO_MANY
    try:
        user, org, member = await service.authenticate(
            session, email=data.email, password=data.password, organization_id=data.organization_id
        )
    except service.UnknownEmail:
        login_limiter.record(key)
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Email address is not registered")
    except service.WrongPassword:
        login_limiter.record(key)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong password")
    except service.AccountDisabled:
        login_limiter.record(key)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is disabled")
    except service.InvalidCredentials:
        login_limiter.record(key)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    login_limiter.reset(key)

    if user.mfa_enabled_at is not None:
        # Password was right; no session yet. The second factor completes sign-in.
        return LoginOut(mfa_required=True, mfa_token=create_mfa_token(str(user.id), str(org.id)))

    await sessions.issue_session(session, request, response, user, org, member)
    return await _login_out(session, user, org, member)


@router.post("/mfa/verify", response_model=LoginOut)
async def mfa_verify(
    data: MfaVerifyRequest, request: Request, response: Response, session: AsyncSession = Depends(get_session)
):
    try:
        user_id, org_id = decode_mfa_token(data.mfa_token)
        uid, oid = uuid.UUID(user_id), uuid.UUID(org_id)
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your sign-in expired. Please sign in again.")

    if mfa_limiter.blocked(user_id):
        raise TOO_MANY
    user = await session.get(service.User, uid)
    pairs = await service.memberships(session, uid) if user else []
    current = next(((o, m) for o, m in pairs if o.id == oid), None)
    if user is None or not user.is_active or user.mfa_enabled_at is None or current is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your sign-in expired. Please sign in again.")

    if not await service.check_second_factor(session, user, code=data.code, recovery_code=data.recovery_code):
        mfa_limiter.record(user_id)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That code is not correct")
    mfa_limiter.reset(user_id)

    org, member = current
    await sessions.issue_session(session, request, response, user, org, member)
    return await _login_out(session, user, org, member)


@router.post("/refresh", response_model=MessageOut)
async def refresh(request: Request, response: Response, session: AsyncSession = Depends(get_session)):
    ip = _client_ip(request)
    if refresh_limiter.blocked(ip):
        raise TOO_MANY
    refresh_limiter.record(ip)
    try:
        await sessions.rotate(session, request, response)
    except sessions.RefreshRaced:
        raise HTTPException(status.HTTP_409_CONFLICT, "Refresh in progress, retry")
    except sessions.InvalidRefresh:
        sessions.clear_cookies(response)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired. Please sign in again.")
    return MessageOut(message="Session refreshed")


@router.post("/logout", response_model=MessageOut)
async def logout(request: Request, response: Response, session: AsyncSession = Depends(get_session)):
    await sessions.revoke_presented(session, request)
    sessions.clear_cookies(response)
    return MessageOut(message="Signed out")


@router.get("/me", response_model=SessionOut)
async def me(user: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    db_user = await session.get(service.User, uuid.UUID(user.user_id))
    pairs = await service.memberships(session, uuid.UUID(user.user_id))
    current = next(((o, m) for o, m in pairs if str(o.id) == user.organization_id), None)
    if db_user is None or current is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    return _session_out(db_user, current[0], current[1], pairs)


@router.patch("/profile", response_model=SessionOut)
async def update_profile(
    data: UpdateProfileRequest,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    db_user = await session.get(service.User, uuid.UUID(user.user_id))
    pairs = await service.memberships(session, uuid.UUID(user.user_id))
    current = next(((org, member) for org, member in pairs if str(org.id) == user.organization_id), None)
    if db_user is None or current is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    db_user.full_name = data.full_name
    db_user.contact_phone = data.contact_phone
    await session.commit()
    await session.refresh(db_user)
    return _session_out(db_user, current[0], current[1], pairs)


@router.post("/switch-organization", response_model=SessionOut)
async def switch_organization(
    data: SwitchOrganizationRequest,
    request: Request,
    response: Response,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        org, member = await service.switch_organization(
            session, user_id=uuid.UUID(user.user_id), organization_id=data.organization_id
        )
    except service.NotAMember:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    db_user = await session.get(service.User, uuid.UUID(user.user_id))
    await sessions.revoke_presented(session, request)  # old family out, new family for the new organization
    await sessions.issue_session(session, request, response, db_user, org, member)
    return _session_out(db_user, org, member, await service.memberships(session, db_user.id))


# ------------------------------------------------------------------ password reset
@router.post("/forgot-password", response_model=MessageOut, status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    data: ForgotPasswordRequest,
    request: Request,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    ip = _client_ip(request)
    if forgot_limiter.blocked(ip):
        raise TOO_MANY
    forgot_limiter.record(ip)

    user = await service.get_user_by_email(session, data.email)
    if user is not None and user.is_active:
        token = await service.create_reset_token(session, user)
        background.add_task(send_password_reset_email, user.email, token)
    # Identical answer whether or not the account exists (no account enumeration).
    return MessageOut(message="If an account exists for that email, a reset link has been sent.")


@router.post("/reset-password", response_model=MessageOut)
async def reset_password(data: ResetPasswordRequest, session: AsyncSession = Depends(get_session)):
    try:
        await service.reset_password(session, token=data.token, new_password=data.password)
    except service.InvalidResetToken:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This reset link is invalid or has expired")
    return MessageOut(message="Password updated. You can now sign in.")


# ------------------------------------------------------------------ email verification
@router.post("/verify-email", response_model=MessageOut)
async def verify_email(data: TokenRequest, session: AsyncSession = Depends(get_session)):
    try:
        await service.verify_email(session, data.token)
    except service.InvalidToken:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This verification link is invalid or has expired")
    return MessageOut(message="Email verified")


@router.post("/resend-verification", response_model=MessageOut, status_code=status.HTTP_202_ACCEPTED)
async def resend_verification(
    background: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if user.email_verified:
        return MessageOut(message="Your email is already verified")
    if resend_limiter.blocked(user.user_id):
        raise TOO_MANY
    resend_limiter.record(user.user_id)
    db_user = await session.get(service.User, uuid.UUID(user.user_id))
    background.add_task(send_verification_email, db_user.email, await service.create_verification_token(session, db_user))
    return MessageOut(message="Verification email sent")


# ------------------------------------------------------------------ two-factor (TOTP)
@router.post("/mfa/setup", response_model=MfaSetupOut)
async def mfa_setup(user: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    db_user = await session.get(service.User, uuid.UUID(user.user_id))
    try:
        secret, uri = await service.begin_mfa_setup(session, db_user)
    except service.MfaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return MfaSetupOut(secret=secret, otpauth_uri=uri)


@router.post("/mfa/enable", response_model=MfaEnabledOut)
async def mfa_enable(
    data: MfaCodeRequest, user: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)
):
    if mfa_limiter.blocked(user.user_id):
        raise TOO_MANY
    db_user = await session.get(service.User, uuid.UUID(user.user_id))
    try:
        codes = await service.enable_mfa(session, db_user, data.code)
    except service.MfaError as exc:
        mfa_limiter.record(user.user_id)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    mfa_limiter.reset(user.user_id)
    return MfaEnabledOut(recovery_codes=codes)  # shown once; only hashes are stored


@router.post("/mfa/disable", response_model=MessageOut)
async def mfa_disable(
    data: MfaDisableRequest, user: CurrentUser = Depends(get_current_user), session: AsyncSession = Depends(get_session)
):
    if mfa_limiter.blocked(user.user_id):
        raise TOO_MANY
    db_user = await session.get(service.User, uuid.UUID(user.user_id))
    if db_user.mfa_enabled_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-factor authentication is not enabled")
    # Both the password and a second factor are required, so a stolen session alone cannot turn MFA off.
    ok = verify_password(data.password, db_user.password_hash) and await service.check_second_factor(
        session, db_user, code=data.code, recovery_code=data.recovery_code
    )
    if not ok:
        mfa_limiter.record(user.user_id)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Password or code is not correct")
    mfa_limiter.reset(user.user_id)
    await service.disable_mfa(session, db_user)
    return MessageOut(message="Two-factor authentication turned off")


# ------------------------------------------------------------------ invitations (public + accept)
def _invite_error(exc: service.InviteError) -> HTTPException:
    return HTTPException(exc.status, exc.message)


@router.get("/invites/preview", response_model=InvitePreview)
async def invite_preview(token: str, session: AsyncSession = Depends(get_session)):
    try:
        invite, org, exists = await service.preview_invite(session, token)
    except service.InvalidToken:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This invitation is invalid or has expired")
    return InvitePreview(organization_name=org.name, email=invite.email, role=invite.role, account_exists=exists)


@router.post("/accept-invite", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
async def accept_invite_new(
    data: AcceptInviteNewRequest, request: Request, response: Response, session: AsyncSession = Depends(get_session)
):
    """Accept an invitation by creating an account for the invited email."""
    try:
        user, org, member = await service.accept_invite_new_account(
            session, token=data.token, full_name=data.full_name.strip(), password=data.password
        )
    except service.InvalidToken:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This invitation is invalid or has expired")
    except service.InviteError as exc:
        raise _invite_error(exc)
    await sessions.issue_session(session, request, response, user, org, member)
    return _session_out(user, org, member, await service.memberships(session, user.id))


@router.post("/accept-invite/existing", response_model=SessionOut)
async def accept_invite_existing(
    data: TokenRequest,
    request: Request,
    response: Response,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Accept an invitation while signed in as the invited person."""
    db_user = await session.get(service.User, uuid.UUID(user.user_id))
    try:
        org, member = await service.accept_invite_existing(session, token=data.token, user=db_user)
    except service.InvalidToken:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This invitation is invalid or has expired")
    except service.InviteError as exc:
        raise _invite_error(exc)
    await sessions.revoke_presented(session, request)
    await sessions.issue_session(session, request, response, db_user, org, member)
    return _session_out(db_user, org, member, await service.memberships(session, db_user.id))
