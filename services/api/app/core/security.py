import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import get_settings


@dataclass(frozen=True)
class CurrentUser:
    user_id: str
    organization_id: str
    role: str = "member"
    issued_at: float = 0.0  # JWT iat (epoch seconds)
    email_verified: bool = False


def generate_device_token() -> str:
    """Raw token is shown to the operator once; only its hash is stored."""
    return secrets.token_urlsafe(48)


def generate_referral_code() -> str:
    """Generate a six-character, case-insensitive referral code."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


def hash_device_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def tokens_match(token: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_device_token(token), stored_hash)


# No 0/O/1/I so a code read off a screen and typed into a config file is unambiguous. 12 chars of a 32-letter
# alphabet = 60 bits; with a 15 minute life, single use and attempt limits, guessing is not a realistic attack.
_PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_pairing_code() -> str:
    raw = "".join(secrets.choice(_PAIRING_ALPHABET) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def normalize_pairing_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def hash_pairing_code(code: str) -> str:
    return hashlib.sha256(normalize_pairing_code(code).encode()).hexdigest()


def create_access_token(user_id: str, organization_id: str, role: str) -> str:
    """Session JWT carried in an HttpOnly cookie."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    claims = {
        "sub": user_id,
        "org": organization_id,
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_user_token(token: str) -> CurrentUser:
    """Decode a browser JWT. Expected claims: sub, org, optional role."""
    settings = get_settings()
    claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    if claims.get("typ") is not None:
        raise jwt.InvalidTokenError("not a session token")
    return CurrentUser(
        user_id=str(claims["sub"]),
        organization_id=str(claims["org"]),
        role=str(claims.get("role", "member")),
        issued_at=float(claims.get("iat", 0)),
    )


MFA_TOKEN_TTL_SECONDS = 300


def create_mfa_token(user_id: str, organization_id: str) -> str:
    """Proof that the password step passed. Deliberately has no `sub`/`org` claims, so it can never be
    accepted as a session token by `decode_user_token`."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    claims = {
        "typ": "mfa",
        "uid": user_id,
        "oid": organization_id,
        "iat": now,
        "exp": now + timedelta(seconds=MFA_TOKEN_TTL_SECONDS),
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_mfa_token(token: str) -> tuple[str, str]:
    """Return (user_id, organization_id) or raise jwt.PyJWTError / KeyError."""
    settings = get_settings()
    claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    if claims.get("typ") != "mfa":
        raise jwt.InvalidTokenError("not an MFA token")
    return str(claims["uid"]), str(claims["oid"])
