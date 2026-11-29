"""Auth tests that need no database: hashing, validation, reset tokens, rate limiting."""

import pytest
from pydantic import ValidationError

from app.domains.auth.passwords import (
    DUMMY_HASH,
    MAX_PASSWORD_LENGTH,
    generate_reset_token,
    hash_password,
    hash_reset_token,
    password_problem,
    verify_password,
)
from app.domains.auth.ratelimit import AttemptLimiter
from app.domains.auth.schemas import LoginRequest, RegisterRequest, ResetPasswordRequest


def test_hash_roundtrip_and_salting():
    h1, h2 = hash_password("Correct-Horse-9"), hash_password("Correct-Horse-9")
    assert h1 != h2  # unique salt per hash
    assert h1.startswith("scrypt$")
    assert verify_password("Correct-Horse-9", h1)
    assert not verify_password("correct-horse-9", h1)
    assert "Correct-Horse-9" not in h1


def test_verify_rejects_garbage_and_oversized_input():
    assert not verify_password("x", "not-a-hash")
    assert not verify_password("x", "")
    assert not verify_password("a" * (MAX_PASSWORD_LENGTH + 1), hash_password("Aa1aaaaaaaa"))
    assert not verify_password("x", DUMMY_HASH)


@pytest.mark.parametrize(
    "pw,ok",
    [("short1A", False), ("alllowercase123", False), ("ALLUPPERCASE123", False), ("NoDigitsHereAtAll", False),
     ("Valid-Passw0rd", True), ("a" * 200, False)],
)
def test_password_rules(pw, ok):
    assert (password_problem(pw) is None) is ok


def test_register_normalizes_and_validates():
    r = RegisterRequest(full_name="  Asha Rao ", organization_name=" ABC Traders ", email="  Asha@Example.COM ", contact_phone="+91 9876543210", password="Valid-Passw0rd")
    assert r.email == "asha@example.com"
    assert r.full_name == "Asha Rao" and r.organization_name == "ABC Traders"
    assert r.contact_phone == "919876543210"
    for bad in ({"email": "nope"}, {"password": "weak"}, {"full_name": "   "}):
        data = dict(full_name="A", organization_name="O", email="a@b.co", contact_phone="9876543210", password="Valid-Passw0rd") | bad
        with pytest.raises(ValidationError):
            RegisterRequest(**data)


def test_login_does_not_apply_strength_rules():
    # An old, weaker password must still be checkable at login.
    assert LoginRequest(email="a@b.co", password="old").password == "old"
    with pytest.raises(ValidationError):
        LoginRequest(email="a@b.co", password="")


def test_reset_request_enforces_new_password_rules():
    with pytest.raises(ValidationError):
        ResetPasswordRequest(token="x" * 20, password="weak")
    assert ResetPasswordRequest(token="x" * 20, password="Valid-Passw0rd")


def test_reset_token_is_stored_hashed():
    token = generate_reset_token()
    assert len(token) >= 32
    assert hash_reset_token(token) != token and len(hash_reset_token(token)) == 64
    assert generate_reset_token() != token


def test_rate_limiter_blocks_then_expires():
    lim = AttemptLimiter(max_attempts=3, window_seconds=10)
    for _ in range(3):
        assert not lim.blocked("k", now=100.0)
        lim.record("k", now=100.0)
    assert lim.blocked("k", now=105.0)
    assert not lim.blocked("other", now=105.0)
    assert not lim.blocked("k", now=111.0)  # window passed
    lim.record("k", now=111.0)
    lim.reset("k")
    assert not lim.blocked("k", now=111.0)
