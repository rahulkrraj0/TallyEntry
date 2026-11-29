"""TOTP, recovery codes, token separation, MFA secret encryption, invite role rules."""

import base64

import jwt
import pytest

from app.core.security import create_access_token, create_mfa_token, decode_mfa_token, decode_user_token
from app.domains.auth import totp
from app.domains.auth.mfa_crypto import decrypt_secret, encrypt_secret
from app.domains.auth.roles import can_invite

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode().rstrip("=")


def test_totp_matches_rfc6238_vectors():
    # RFC 6238 appendix B (SHA-1), last six digits of the 8-digit values.
    for t, expected in [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")]:
        assert totp.code_for_step(RFC_SECRET, t // 30) == expected


def test_totp_window_and_replay():
    now = 1_700_000_000
    step = totp.current_step(now)
    code = totp.code_for_step(RFC_SECRET, step)
    assert totp.verify(RFC_SECRET, code, now=now) == step
    assert totp.verify(RFC_SECRET, code, now=now + 30) == step  # one step of drift allowed
    assert totp.verify(RFC_SECRET, code, now=now + 120) is None  # too old
    assert totp.verify(RFC_SECRET, code, last_step=step, now=now) is None  # same code cannot be reused
    assert totp.verify(RFC_SECRET, "000000", now=now) is None
    assert totp.verify(RFC_SECRET, "12ab56", now=now) is None
    assert totp.verify(RFC_SECRET, f" {code[:3]} {code[3:]} ", now=now) == step  # spaces from copy/paste


def test_otpauth_uri_and_secret():
    secret = totp.new_secret()
    assert len(secret) >= 32 and secret.isalnum()
    uri = totp.otpauth_uri(secret, "a@b.co", "TallyEntry")
    assert uri.startswith("otpauth://totp/TallyEntry:a%40b.co?secret=") and "issuer=TallyEntry" in uri


def test_recovery_codes():
    codes = totp.new_recovery_codes()
    assert len(codes) == 10 and len(set(codes)) == 10
    code = codes[0]
    assert totp.hash_recovery_code(code) == totp.hash_recovery_code(code.upper().replace("-", " "))
    assert totp.hash_recovery_code(code) != totp.hash_recovery_code(codes[1])
    assert code not in totp.hash_recovery_code(code)


def test_mfa_token_is_not_a_session_and_vice_versa():
    mfa = create_mfa_token("11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222")
    assert decode_mfa_token(mfa) == ("11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222")
    with pytest.raises((jwt.PyJWTError, KeyError)):
        decode_user_token(mfa)  # password-only proof must never act as a session
    access = create_access_token("u1", "o1", "admin")
    assert decode_user_token(access).role == "admin"
    with pytest.raises((jwt.PyJWTError, KeyError)):
        decode_mfa_token(access)


def test_mfa_secret_encryption_roundtrip():
    secret = totp.new_secret()
    enc = encrypt_secret(secret)
    assert secret not in enc and decrypt_secret(enc) == secret
    assert decrypt_secret("garbage") is None


@pytest.mark.parametrize(
    "inviter,target,ok",
    [("owner", "admin", True), ("owner", "member", True), ("admin", "member", True), ("admin", "admin", False),
     ("owner", "owner", False), ("member", "member", False), ("admin", "bogus", False)],
)
def test_invite_role_rules(inviter, target, ok):
    assert can_invite(inviter, target) is ok
