"""Authentication flows.

The interesting part is refresh-token rotation. A naive implementation hands out a long-lived
refresh token and accepts it repeatedly; if it is ever stolen, the attacker has an account for
30 days and nobody notices.

Here every refresh *consumes* the presented token and issues a new one in the same *family*.
Two properties follow:

1. A stolen token is only useful until the legitimate client refreshes once.
2. If a consumed token is presented again, exactly one of the two parties is an attacker — we
   cannot tell which — so the whole family is revoked and the user is notified. Both parties
   must log in again, which is a small cost for closing the theft window.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import (
    AccountLocked,
    BadRequest,
    Conflict,
    InvalidCredentials,
    NotFound,
    TokenInvalid,
    ValidationFailed,
)
from app.core.logging import get_logger
from app.core.rate_limit import clear_failed_logins, failed_login_count, register_failed_login
from app.core.redis_client import get_redis
from app.core.security import (
    constant_time_equals,
    create_access_token,
    generate_otp,
    generate_recovery_codes,
    generate_refresh_token,
    generate_totp_secret,
    hash_password,
    hash_token,
    password_needs_rehash,
    password_strength_errors,
    totp_provisioning_uri,
    verify_password,
    verify_totp,
)
from app.db.base import rows_affected, utcnow
from app.models import (
    AccountStatus,
    DeviceSession,
    RecoveryCode,
    User,
    VerificationChannel,
    VerificationCode,
)
from app.services import audit
from app.utils.ids import uuid7

logger = get_logger("auth")

RESERVED_USERNAMES = frozenset(
    {
        "admin",
        "administrator",
        "root",
        "system",
        "support",
        "help",
        "api",
        "www",
        "astrasocial",
        "astra",
        "official",
        "staff",
        "moderator",
        "security",
        "billing",
        "me",
        "you",
        "settings",
        "explore",
        "reels",
        "stories",
        "chats",
        "search",
        "login",
        "signup",
        "register",
        "logout",
        "about",
        "terms",
        "privacy",
        "null",
        "undefined",
    }
)


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    token_type: str
    expires_in: int
    session_id: uuid.UUID


@dataclass(frozen=True)
class DeviceInfo:
    user_agent: str = ""
    ip_address: str = ""
    device_name: str = "Unknown device"
    device_kind: str = "web"


# --------------------------------------------------------------------- validation
def validate_username(username: str) -> str:
    candidate = username.strip()
    if not 2 <= len(candidate) <= 30:
        raise ValidationFailed("Username must be between 2 and 30 characters")
    if not all(ch.isalnum() or ch in "._" for ch in candidate):
        raise ValidationFailed("Username may only contain letters, numbers, dots and underscores")
    if candidate.startswith(".") or candidate.endswith("."):
        raise ValidationFailed("Username may not start or end with a dot")
    if ".." in candidate:
        raise ValidationFailed("Username may not contain consecutive dots")
    if candidate.lower() in RESERVED_USERNAMES:
        raise ValidationFailed("This username is reserved")
    return candidate


def validate_password(password: str) -> None:
    errors = password_strength_errors(password)
    if errors:
        raise ValidationFailed("Password is not strong enough", detail={"reasons": errors})


# --------------------------------------------------------------------- registration
async def register_user(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    email: str | None = None,
    phone: str | None = None,
    display_name: str | None = None,
    locale: str = "en",
) -> tuple[User, str]:
    """Create an unverified account and return it with the plaintext OTP."""
    if not email and not phone:
        raise ValidationFailed("An email address or phone number is required")

    clean_username = validate_username(username)
    validate_password(password)

    conflict_clauses = [User.username_lower == clean_username.lower()]
    if email:
        conflict_clauses.append(User.email == email.lower())
    if phone:
        conflict_clauses.append(User.phone == phone)

    existing = await session.execute(select(User).where(or_(*conflict_clauses)).limit(1))
    if existing.scalar_one_or_none() is not None:
        # Deliberately vague: a precise message is an account-enumeration oracle.
        raise Conflict("An account with those details already exists")

    user = User(
        id=uuid7(),
        username=clean_username,
        username_lower=clean_username.lower(),
        email=email.lower() if email else None,
        phone=phone,
        password_hash=hash_password(password),
        display_name=(display_name or clean_username)[:64],
        status=AccountStatus.UNVERIFIED,
        locale=locale if locale in settings.SUPPORTED_LOCALES else settings.DEFAULT_LOCALE,
        password_changed_at=utcnow(),
    )
    session.add(user)
    await session.flush()

    channel = VerificationChannel.EMAIL if email else VerificationChannel.PHONE
    code = await issue_verification_code(session, user, channel=channel, purpose="verify")

    await audit.record(
        session, actor_id=user.id, action="auth.register", target_type="user", target_id=user.id
    )
    return user, code


async def issue_verification_code(
    session: AsyncSession,
    user: User,
    *,
    channel: VerificationChannel,
    purpose: str = "verify",
) -> str:
    """Invalidate outstanding codes for this purpose, then issue a fresh one."""
    await session.execute(
        update(VerificationCode)
        .where(
            VerificationCode.user_id == user.id,
            VerificationCode.purpose == purpose,
            VerificationCode.consumed_at.is_(None),
        )
        .values(consumed_at=utcnow())
    )

    code = generate_otp()
    ttl = (
        settings.PASSWORD_RESET_TTL_MINUTES
        if purpose == "password_reset"
        else settings.OTP_TTL_MINUTES
    )
    destination = (user.email if channel == VerificationChannel.EMAIL else user.phone) or ""
    session.add(
        VerificationCode(
            user_id=user.id,
            channel=channel,
            purpose=purpose,
            code_hash=hash_token(code),
            destination=destination,
            expires_at=utcnow() + timedelta(minutes=ttl),
        )
    )
    await session.flush()
    return code


async def consume_verification_code(
    session: AsyncSession, user: User, code: str, *, purpose: str = "verify"
) -> None:
    """Validate an OTP, counting attempts so a 6-digit code cannot be brute-forced."""
    result = await session.execute(
        select(VerificationCode)
        .where(
            VerificationCode.user_id == user.id,
            VerificationCode.purpose == purpose,
            VerificationCode.consumed_at.is_(None),
        )
        .order_by(VerificationCode.created_at.desc())
        .limit(1)
    )
    record = result.scalar_one_or_none()
    if record is None:
        raise BadRequest("No verification code is pending", code="no_pending_code")
    if not record.is_usable:
        raise BadRequest("Verification code has expired — request a new one", code="code_expired")

    record.attempt_count += 1
    if not constant_time_equals(record.code_hash, hash_token(code.strip())):
        await session.flush()
        raise BadRequest("Incorrect verification code", code="code_incorrect")

    record.consumed_at = utcnow()
    await session.flush()


async def verify_account(session: AsyncSession, user: User, code: str) -> User:
    await consume_verification_code(session, user, code, purpose="verify")
    now = utcnow()
    if user.email:
        user.email_verified_at = now
    if user.phone:
        user.phone_verified_at = now
    if user.status == AccountStatus.UNVERIFIED:
        user.status = AccountStatus.ACTIVE
    await audit.record(session, actor_id=user.id, action="auth.verify")
    return user


# --------------------------------------------------------------------- login
async def authenticate(session: AsyncSession, identifier: str, password: str) -> User:
    """Resolve an identifier (username, email or phone) and check the password.

    The lockout counter is keyed on the *identifier*, not the resolved user, so probing for
    which identifiers exist is itself rate-limited.
    """
    lookup = identifier.strip().lower()
    lock_key = f"id:{lookup}"

    if await failed_login_count(lock_key) >= settings.MAX_FAILED_LOGINS:
        raise AccountLocked(detail={"minutes": settings.ACCOUNT_LOCKOUT_MINUTES})

    result = await session.execute(
        select(User).where(
            or_(
                User.username_lower == lookup,
                User.email == lookup,
                User.phone == identifier.strip(),
            ),
            User.deleted_at.is_(None),
        )
    )
    user = result.scalar_one_or_none()

    if user is None or not user.password_hash:
        # Hash anyway so a missing account and a wrong password take the same time.
        hash_password(password)
        await register_failed_login(lock_key)
        raise InvalidCredentials()

    if not verify_password(password, user.password_hash):
        attempts = await register_failed_login(lock_key)
        logger.warning("login.failed", username=user.username, attempts=attempts)
        raise InvalidCredentials()

    if user.status == AccountStatus.SUSPENDED:
        raise InvalidCredentials("This account is not available")

    await clear_failed_logins(lock_key)

    # Transparently upgrade the hash if the cost parameters have been raised since signup.
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    return user


async def create_session(
    session: AsyncSession, user: User, device: DeviceInfo, *, family_id: uuid.UUID | None = None
) -> TokenPair:
    """Mint an access/refresh pair and persist the device session."""
    refresh_plain, refresh_hash = generate_refresh_token()
    session_id = uuid7()
    device_session = DeviceSession(
        id=session_id,
        user_id=user.id,
        family_id=family_id or session_id,
        refresh_token_hash=refresh_hash,
        device_name=device.device_name[:96],
        device_kind=device.device_kind[:24],
        user_agent=device.user_agent[:384],
        ip_address=device.ip_address[:64],
        expires_at=utcnow() + timedelta(days=settings.REFRESH_TOKEN_TTL_DAYS),
    )
    session.add(device_session)

    user.last_login_at = utcnow()
    user.last_login_ip = device.ip_address[:64]
    await session.flush()

    access_token, _, expires_at = create_access_token(
        str(user.id), str(session_id), scopes=["staff"] if user.is_staff else []
    )
    return TokenPair(
        access_token=access_token,
        refresh_token=refresh_plain,
        token_type="bearer",
        expires_in=int((expires_at - utcnow()).total_seconds()),
        session_id=session_id,
    )


async def rotate_refresh_token(
    session: AsyncSession, refresh_token: str, device: DeviceInfo
) -> TokenPair:
    """Exchange a refresh token for a new pair, detecting reuse."""
    token_hash = hash_token(refresh_token)
    result = await session.execute(
        select(DeviceSession).where(DeviceSession.refresh_token_hash == token_hash)
    )
    record = result.scalar_one_or_none()
    if record is None:
        raise TokenInvalid("Refresh token is not recognised")

    if record.consumed_at is not None or record.revoked_at is not None:
        # Reuse detected. We cannot distinguish the victim from the thief, so we assume the
        # worst and kill the family.
        await revoke_family(session, record.family_id, reason="refresh_reuse_detected")
        logger.warning(
            "auth.refresh_reuse", user_id=str(record.user_id), family=str(record.family_id)
        )
        await audit.record(
            session,
            actor_id=record.user_id,
            action="auth.refresh_reuse_detected",
            target_type="device_session",
            target_id=record.id,
        )
        raise TokenInvalid("Refresh token has already been used — all sessions revoked")

    if record.expires_at <= utcnow():
        raise TokenInvalid("Refresh token has expired")

    user = await session.get(User, record.user_id)
    if user is None or user.deleted_at is not None or not user.is_active:
        raise TokenInvalid("Account is not available")

    record.consumed_at = utcnow()
    record.last_used_at = utcnow()

    new_refresh_plain, new_refresh_hash = generate_refresh_token()
    new_session_id = uuid7()
    session.add(
        DeviceSession(
            id=new_session_id,
            user_id=user.id,
            family_id=record.family_id,
            parent_id=record.id,
            refresh_token_hash=new_refresh_hash,
            device_name=record.device_name,
            device_kind=record.device_kind,
            user_agent=device.user_agent[:384] or record.user_agent,
            ip_address=device.ip_address[:64] or record.ip_address,
            expires_at=utcnow() + timedelta(days=settings.REFRESH_TOKEN_TTL_DAYS),
        )
    )
    await session.flush()

    access_token, _, expires_at = create_access_token(
        str(user.id), str(new_session_id), scopes=["staff"] if user.is_staff else []
    )
    return TokenPair(
        access_token=access_token,
        refresh_token=new_refresh_plain,
        token_type="bearer",
        expires_in=int((expires_at - utcnow()).total_seconds()),
        session_id=new_session_id,
    )


async def revoke_family(session: AsyncSession, family_id: uuid.UUID, *, reason: str) -> int:
    result = await session.execute(
        update(DeviceSession)
        .where(DeviceSession.family_id == family_id, DeviceSession.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason=reason)
    )
    return rows_affected(result)


async def revoke_session(session: AsyncSession, user: User, session_id: uuid.UUID) -> None:
    record = await session.get(DeviceSession, session_id)
    if record is None or record.user_id != user.id:
        raise NotFound("Session not found")
    await revoke_family(session, record.family_id, reason="user_revoked")


async def revoke_all_sessions(
    session: AsyncSession, user: User, *, except_family: uuid.UUID | None = None
) -> int:
    query = update(DeviceSession).where(
        DeviceSession.user_id == user.id, DeviceSession.revoked_at.is_(None)
    )
    if except_family is not None:
        query = query.where(DeviceSession.family_id != except_family)
    result = await session.execute(query.values(revoked_at=utcnow(), revoked_reason="logout_all"))
    return rows_affected(result)


async def revoke_access_token(jti: str, ttl_seconds: int | None = None) -> None:
    """Add an access-token ``jti`` to the denylist for the rest of its life."""
    ttl = ttl_seconds or settings.ACCESS_TOKEN_TTL_MINUTES * 60
    try:
        await get_redis().setex(f"revoked_jti:{jti}", ttl, "1")
    except Exception:
        logger.warning("auth.revoke_jti_failed", jti=jti)


async def list_sessions(session: AsyncSession, user: User) -> list[DeviceSession]:
    """Active device sessions, newest first — one row per family (the current leaf)."""
    result = await session.execute(
        select(DeviceSession)
        .where(
            DeviceSession.user_id == user.id,
            DeviceSession.revoked_at.is_(None),
            DeviceSession.consumed_at.is_(None),
            DeviceSession.expires_at > utcnow(),
        )
        .order_by(DeviceSession.last_used_at.desc())
    )
    return list(result.scalars().all())


# --------------------------------------------------------------------- passwords
async def change_password(
    session: AsyncSession, user: User, current_password: str, new_password: str
) -> None:
    if not user.password_hash or not verify_password(current_password, user.password_hash):
        raise InvalidCredentials("Current password is incorrect")
    validate_password(new_password)
    user.password_hash = hash_password(new_password)
    user.password_changed_at = utcnow()
    await revoke_all_sessions(session, user)
    await audit.record(session, actor_id=user.id, action="auth.password_changed")


async def reset_password(session: AsyncSession, user: User, code: str, new_password: str) -> None:
    await consume_verification_code(session, user, code, purpose="password_reset")
    validate_password(new_password)
    user.password_hash = hash_password(new_password)
    user.password_changed_at = utcnow()
    await revoke_all_sessions(session, user)
    await audit.record(session, actor_id=user.id, action="auth.password_reset")


# --------------------------------------------------------------------- 2FA
async def begin_totp_setup(session: AsyncSession, user: User) -> tuple[str, str]:
    """Store a provisional secret and return ``(secret, provisioning_uri)``.

    The secret is written but ``totp_enabled`` stays false until a code is verified, so a
    half-finished setup cannot lock anyone out of their account.
    """
    secret = generate_totp_secret()
    user.totp_secret = secret
    await session.flush()
    account_label = user.email or user.username
    return secret, totp_provisioning_uri(secret, account_label)


async def enable_totp(session: AsyncSession, user: User, code: str) -> list[str]:
    if not user.totp_secret:
        raise BadRequest("Start two-factor setup first", code="totp_not_started")
    if not verify_totp(user.totp_secret, code):
        raise BadRequest("That code is not valid", code="totp_invalid")

    user.totp_enabled = True
    await session.execute(
        update(RecoveryCode).where(RecoveryCode.user_id == user.id).values(used_at=utcnow())
    )

    codes = generate_recovery_codes()
    for plain in codes:
        session.add(RecoveryCode(user_id=user.id, code_hash=hash_token(plain)))
    await session.flush()
    await audit.record(session, actor_id=user.id, action="auth.2fa_enabled")
    return codes


async def disable_totp(session: AsyncSession, user: User, password: str) -> None:
    if not user.password_hash or not verify_password(password, user.password_hash):
        raise InvalidCredentials("Password is incorrect")
    user.totp_enabled = False
    user.totp_secret = None
    await session.execute(
        update(RecoveryCode).where(RecoveryCode.user_id == user.id).values(used_at=utcnow())
    )
    await audit.record(session, actor_id=user.id, action="auth.2fa_disabled")


async def verify_second_factor(session: AsyncSession, user: User, code: str) -> None:
    """Accept a TOTP code or an unused recovery code."""
    cleaned = code.strip()
    if user.totp_secret and verify_totp(user.totp_secret, cleaned):
        return

    result = await session.execute(
        select(RecoveryCode).where(
            RecoveryCode.user_id == user.id,
            RecoveryCode.code_hash == hash_token(cleaned.lower()),
            RecoveryCode.used_at.is_(None),
        )
    )
    recovery = result.scalar_one_or_none()
    if recovery is None:
        raise BadRequest("Invalid two-factor code", code="mfa_invalid")

    recovery.used_at = utcnow()
    await session.flush()
    remaining = await session.execute(
        select(func.count())
        .select_from(RecoveryCode)
        .where(RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None))
    )
    logger.info(
        "auth.recovery_code_used",
        user_id=str(user.id),
        remaining=int(remaining.scalar() or 0),
    )
