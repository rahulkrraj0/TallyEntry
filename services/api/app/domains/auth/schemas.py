import re
import uuid

from pydantic import BaseModel, Field, field_validator

from app.domains.auth.passwords import MAX_PASSWORD_LENGTH, password_problem

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_email(value: str) -> str:
    value = value.strip().lower()
    if len(value) > 320 or not _EMAIL_RE.match(value):
        raise ValueError("Enter a valid email address")
    return value


def _check_password(value: str) -> str:
    problem = password_problem(value)
    if problem:
        raise ValueError(problem)
    return value


class RegisterRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=255)
    organization_name: str = Field(min_length=1, max_length=255)
    email: str
    contact_phone: str = Field(min_length=10, max_length=20)
    password: str
    referral_code: str | None = Field(default=None, min_length=6, max_length=6, pattern=r"^[A-Za-z0-9]{6}$")

    _email = field_validator("email")(_clean_email)
    _password = field_validator("password")(_check_password)

    @field_validator("contact_phone")
    @classmethod
    def normalize_contact_phone(cls, value: str) -> str:
        digits = re.sub(r"\D", "", value)
        if not 10 <= len(digits) <= 15:
            raise ValueError("Enter a valid contact number with 10 to 15 digits")
        return digits

    @field_validator("referral_code")
    @classmethod
    def _referral_code(cls, value: str | None) -> str | None:
        return value.strip().upper() if value else None


    @field_validator("full_name", "organization_name")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field is required")
        return value


class LoginRequest(BaseModel):
    email: str
    # Length-capped only; strength rules apply when a password is set, not when it is checked.
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    organization_id: uuid.UUID | None = None

    _email = field_validator("email")(_clean_email)


class ForgotPasswordRequest(BaseModel):
    email: str

    _email = field_validator("email")(_clean_email)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str

    _password = field_validator("password")(_check_password)


class SwitchOrganizationRequest(BaseModel):
    organization_id: uuid.UUID


class UpdateProfileRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=20)

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Enter your name")
        return value

    @field_validator("contact_phone")
    @classmethod
    def normalize_contact_phone(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        digits = re.sub(r"\D", "", value)
        if not 10 <= len(digits) <= 15:
            raise ValueError("Enter a valid contact number")
        return digits


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    email_verified: bool = False
    mfa_enabled: bool = False
    is_platform_admin: bool = False
    contact_phone: str | None = None


class OrganizationOut(BaseModel):
    id: uuid.UUID
    name: str
    role: str


class SessionOut(BaseModel):
    """Who is signed in and which organization the session is scoped to."""

    user: UserOut
    organization: OrganizationOut
    organizations: list[OrganizationOut]


class LoginOut(BaseModel):
    """Either a finished session, or (mfa_required) a short-lived token to complete sign-in with a code."""

    mfa_required: bool = False
    mfa_token: str | None = None
    user: UserOut | None = None
    organization: OrganizationOut | None = None
    organizations: list[OrganizationOut] | None = None


class MfaVerifyRequest(BaseModel):
    mfa_token: str = Field(min_length=10, max_length=2000)
    code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=32)


class MfaSetupOut(BaseModel):
    secret: str
    otpauth_uri: str


class MfaCodeRequest(BaseModel):
    code: str = Field(min_length=6, max_length=16)


class MfaEnabledOut(BaseModel):
    recovery_codes: list[str]


class MfaDisableRequest(BaseModel):
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=32)


class TokenRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class InvitePreview(BaseModel):
    organization_name: str
    email: str
    role: str
    account_exists: bool


class AcceptInviteNewRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    full_name: str = Field(min_length=1, max_length=255)
    password: str

    _password = field_validator("password")(_check_password)


class MessageOut(BaseModel):
    message: str
