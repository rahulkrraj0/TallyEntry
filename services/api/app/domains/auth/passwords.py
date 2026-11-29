"""Password hashing with scrypt from the standard library (no extra dependency).

Stored format: scrypt$<n>$<r>$<p>$<salt_b64>$<hash_b64>. Parameters are stored per hash so they
can be raised later and old hashes still verify.
"""

import base64
import hashlib
import hmac
import secrets

N, R, P = 2**15, 8, 1
KEY_LEN = 32
MAX_PASSWORD_LENGTH = 128  # bound the work an attacker can force per request
_MAXMEM = 128 * N * R * 2


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=KEY_LEN, maxmem=_MAXMEM * 2)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${N}${R}${P}${_b64(salt)}${_b64(_derive(password, salt, N, R, P))}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt" or len(password) > MAX_PASSWORD_LENGTH:
            return False
        expected = base64.b64decode(hash_b64)
        actual = _derive(password, base64.b64decode(salt_b64), int(n), int(r), int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Verified against when the email is unknown, so "no such user" and "wrong password" take the same time.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def generate_reset_token() -> str:
    return secrets.token_urlsafe(32)


def hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


MIN_PASSWORD_LENGTH = 10


def password_problem(password: str) -> str | None:
    """Return why a password is unacceptable, or None. Mirrors the frontend rules."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Password must be at most {MAX_PASSWORD_LENGTH} characters"
    if password.lower() == password or password.upper() == password or not any(c.isdigit() for c in password):
        return "Password must include upper and lower case letters and a number"
    return None
