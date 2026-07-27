"""Password hashing, token issuance and second-factor primitives.

Design notes:

* **Argon2id** for passwords. It is memory-hard, so a GPU farm gains far less than it does
  against bcrypt. Parameters live in config so they can be raised as hardware improves;
  ``needs_rehash`` lets us transparently upgrade a user's hash on their next login.
* **JWT access tokens** are short-lived (15 min) and stateless. They carry a ``jti`` so an
  individual token can be denylisted for the remainder of its life.
* **Refresh tokens are opaque and stored hashed**, in a *family*. Every use rotates the
  token; presenting an already-consumed token means it leaked, so the whole family is
  revoked and the user is alerted. This is the standard reuse-detection mitigation.
* Comparisons of secrets use ``secrets.compare_digest`` to avoid timing oracles.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.config import settings
from app.core.exceptions import TokenExpired, TokenInvalid

TokenType = Literal["access", "refresh", "mfa", "reset", "verify", "bot", "ws"]

_hasher = PasswordHasher(
    time_cost=settings.ARGON2_TIME_COST,
    memory_cost=settings.ARGON2_MEMORY_COST,
    parallelism=settings.ARGON2_PARALLELISM,
    hash_len=32,
    salt_len=16,
)


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        return _hasher.verify(stored_hash, password)
    except (VerifyMismatchError, InvalidHashError, ValueError):
        return False


def password_needs_rehash(stored_hash: str) -> bool:
    """True when the hash was made with weaker parameters than we now require."""
    try:
        return _hasher.check_needs_rehash(stored_hash)
    except (InvalidHashError, ValueError):
        return True


def password_strength_errors(password: str) -> list[str]:
    """Length-first policy. Composition rules mostly teach users to write ``Password1!``."""
    errors: list[str] = []
    if len(password) < 10:
        errors.append("Password must be at least 10 characters long")
    if len(password) > 256:
        errors.append("Password must be at most 256 characters long")
    lowered = password.casefold()
    if lowered in _COMMON_PASSWORDS:
        errors.append("This password is too common")
    if password and len(set(password)) <= 2:
        errors.append("Password must not be a repeated character")
    return errors


_COMMON_PASSWORDS = frozenset(
    {
        "password",
        "password1",
        "password123",
        "12345678",
        "123456789",
        "1234567890",
        "qwertyuiop",
        "letmein123",
        "iloveyou1",
        "admin12345",
        "welcome123",
        "astrasocial",
    }
)


# ------------------------------------------------------------------ JWT
def _now() -> datetime:
    return datetime.now(tz=UTC)


def create_token(
    subject: str,
    token_type: TokenType,
    *,
    expires_delta: timedelta,
    extra_claims: dict[str, Any] | None = None,
) -> tuple[str, str, datetime]:
    """Return ``(encoded_jwt, jti, expires_at)``."""
    issued_at = _now()
    expires_at = issued_at + expires_delta
    jti = secrets.token_urlsafe(16)
    payload: dict[str, Any] = {
        "sub": subject,
        "typ": token_type,
        "jti": jti,
        "iat": int(issued_at.timestamp()),
        "nbf": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": settings.APP_NAME,
    }
    if extra_claims:
        payload.update(extra_claims)
    encoded = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return encoded, jti, expires_at


def create_access_token(
    user_id: str,
    session_id: str,
    *,
    scopes: list[str] | None = None,
) -> tuple[str, str, datetime]:
    return create_token(
        user_id,
        "access",
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_TTL_MINUTES),
        extra_claims={"sid": session_id, "scp": scopes or []},
    )


def create_mfa_challenge_token(user_id: str) -> str:
    """Short-lived proof that step one of login succeeded."""
    token, _, _ = create_token(user_id, "mfa", expires_delta=timedelta(minutes=5))
    return token


def decode_token(token: str, *, expected_type: TokenType | None = None) -> dict[str, Any]:
    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            issuer=settings.APP_NAME,
            options={"require": ["exp", "iat", "sub", "typ"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpired() from exc
    except jwt.InvalidTokenError as exc:
        raise TokenInvalid() from exc

    if expected_type is not None and payload.get("typ") != expected_type:
        raise TokenInvalid(f"Expected a {expected_type} token")
    return payload


# ------------------------------------------------------------------ opaque tokens
def generate_refresh_token() -> tuple[str, str]:
    """Return ``(plaintext, sha256_hex)``. Only the hash is ever persisted."""
    plaintext = secrets.token_urlsafe(48)
    return plaintext, hash_token(plaintext)


def hash_token(plaintext: str) -> str:
    """SHA-256 for high-entropy tokens.

    Deliberately *not* Argon2: these are 384-bit random values, so there is nothing to
    brute-force, and a per-request Argon2 verification would add ~50 ms to every refresh.
    """
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def constant_time_equals(left: str, right: str) -> bool:
    return secrets.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def generate_otp(digits: int = 6) -> str:
    """Numeric OTP drawn from a CSPRNG (``randbelow``, not ``random``)."""
    upper = 10**digits
    return str(secrets.randbelow(upper)).zfill(digits)


def generate_bot_token(bot_id: str) -> tuple[str, str]:
    """Telegram-shaped bot token ``<bot_id_prefix>:<secret>`` plus its stored hash."""
    secret = secrets.token_urlsafe(32)
    plaintext = f"{bot_id.replace('-', '')[:12]}:{secret}"
    return plaintext, hash_token(plaintext)


def generate_recovery_codes(count: int | None = None) -> list[str]:
    total = count or settings.RECOVERY_CODE_COUNT
    return [
        f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}"
        for _ in range(total)
    ]


# ------------------------------------------------------------------ TOTP
def generate_totp_secret() -> str:
    return pyotp.random_base32()


def totp_provisioning_uri(secret: str, account_name: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=account_name, issuer_name=settings.APP_NAME)


def verify_totp(secret: str, code: str) -> bool:
    """One step of clock drift in each direction — phones are rarely perfectly in sync."""
    if not code or not code.strip().isdigit():
        return False
    return pyotp.TOTP(secret).verify(code.strip(), valid_window=1)


# ------------------------------------------------------------------ signed URLs
def sign_media_path(path: str, expires_at: int) -> str:
    """HMAC signature for a media URL, so object keys cannot be guessed or replayed."""
    message = f"{path}:{expires_at}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()[:32]


def verify_media_signature(path: str, expires_at: int, signature: str) -> bool:
    if expires_at < int(_now().timestamp()):
        return False
    return constant_time_equals(sign_media_path(path, expires_at), signature)


def signed_media_url(path: str, ttl_seconds: int | None = None) -> str:
    ttl = ttl_seconds or settings.MEDIA_URL_SIGNING_TTL_SECONDS
    expires_at = int((_now() + timedelta(seconds=ttl)).timestamp())
    signature = sign_media_path(path, expires_at)
    return f"{settings.S3_PUBLIC_URL}/{settings.S3_BUCKET}/{path}?e={expires_at}&s={signature}"


def verify_webhook_signature(payload: bytes, signature: str, secret: str) -> bool:
    """Generic HMAC-SHA256 webhook verification (Stripe-compatible shape)."""
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return secrets.compare_digest(expected, signature)
