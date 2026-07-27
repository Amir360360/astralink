"""Shared FastAPI dependencies: authentication, pagination and feature flags."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Header, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import (
    AccountNotVerified,
    AccountSuspended,
    PermissionDenied,
    TokenInvalid,
    Unauthorized,
)
from app.core.logging import bind_request
from app.core.pagination import PageRequest, make_page_request
from app.core.redis_client import get_redis
from app.core.security import decode_token, hash_token
from app.db.base import utcnow
from app.db.session import get_read_session, get_session
from app.models import AccountStatus, Bot, User

bearer_scheme = HTTPBearer(auto_error=False, description="JWT access token")

SessionDep = Annotated[AsyncSession, Depends(get_session)]
ReadSessionDep = Annotated[AsyncSession, Depends(get_read_session)]


# --------------------------------------------------------------------- token plumbing
async def _is_token_revoked(jti: str) -> bool:
    """Access tokens are stateless, so revocation is a short-lived denylist.

    A revoked ``jti`` only needs to be remembered for the token's remaining lifetime — at most
    15 minutes — so the denylist stays tiny.
    """
    try:
        return bool(await get_redis().exists(f"revoked_jti:{jti}"))
    except Exception:
        return False


async def _extract_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> str | None:
    if credentials is not None and credentials.scheme.lower() == "bearer":
        return credentials.credentials
    # Cookie flow for the server-rendered legacy UI. Only honoured for safe methods unless
    # the CSRF header matches, which is enforced by the CSRF middleware.
    cookie_token = request.cookies.get("astra_access")
    return cookie_token or None


async def get_optional_user(
    request: Request,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> User | None:
    """Resolve the caller if a valid token is present; return ``None`` otherwise.

    Used by endpoints that are public but personalise when signed in.
    """
    token = await _extract_token(request, credentials)
    if not token:
        return None
    try:
        payload = decode_token(token, expected_type="access")
    except Unauthorized:
        return None

    jti = payload.get("jti", "")
    if jti and await _is_token_revoked(jti):
        return None

    try:
        user_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError):
        return None

    user = await session.get(User, user_id)
    if user is None or user.deleted_at is not None:
        return None

    request.state.user_id = str(user.id)
    request.state.session_id = payload.get("sid")
    bind_request(getattr(request.state, "request_id", "-"), str(user.id))
    return user


async def get_current_user(
    request: Request,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> User:
    """Require an authenticated, usable account."""
    token = await _extract_token(request, credentials)
    if not token:
        raise Unauthorized()

    payload = decode_token(token, expected_type="access")
    jti = payload.get("jti", "")
    if jti and await _is_token_revoked(jti):
        raise TokenInvalid("Token has been revoked")

    try:
        user_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError) as exc:
        raise TokenInvalid() from exc

    user = await session.get(User, user_id)
    if user is None or user.deleted_at is not None:
        raise TokenInvalid("Account no longer exists")

    if user.status == AccountStatus.SUSPENDED:
        if user.suspended_until is None or user.suspended_until > utcnow():
            raise AccountSuspended(detail={"until": user.suspended_until})
        # Suspension elapsed — restore on first request rather than needing a cron job.
        user.status = AccountStatus.ACTIVE
        user.suspended_until = None
        await session.commit()

    if user.status == AccountStatus.DEACTIVATED:
        raise AccountSuspended("Account is deactivated", code="account_deactivated")

    request.state.user_id = str(user.id)
    request.state.session_id = payload.get("sid")
    bind_request(getattr(request.state, "request_id", "-"), str(user.id))
    return user


async def get_verified_user(user: Annotated[User, Depends(get_current_user)]) -> User:
    """Require a *verified* account — used by every write endpoint.

    Reads are allowed while unverified so a new account is not a dead end, but nothing that
    creates content or contacts other people is.
    """
    if user.status == AccountStatus.UNVERIFIED:
        raise AccountNotVerified()
    return user


async def get_staff_user(user: Annotated[User, Depends(get_current_user)]) -> User:
    if not user.is_staff:
        raise PermissionDenied("Staff access required")
    return user


async def get_current_bot(
    session: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
) -> Bot:
    """Authenticate a bot via ``Authorization: Bot <token>``."""
    if not authorization or not authorization.lower().startswith("bot "):
        raise Unauthorized("Bot token required")
    token = authorization[4:].strip()
    result = await session.execute(select(Bot).where(Bot.token_hash == hash_token(token)))
    bot = result.scalar_one_or_none()
    if bot is None or not bot.is_active:
        raise TokenInvalid("Invalid bot token")
    return bot


CurrentUser = Annotated[User, Depends(get_current_user)]
VerifiedUser = Annotated[User, Depends(get_verified_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
StaffUser = Annotated[User, Depends(get_staff_user)]
CurrentBot = Annotated[Bot, Depends(get_current_bot)]


# --------------------------------------------------------------------- pagination
async def pagination(
    limit: Annotated[
        int | None,
        Query(ge=1, le=settings.MAX_PAGE_SIZE, description="Items per page"),
    ] = None,
    cursor: Annotated[str | None, Query(description="Opaque cursor from a previous page")] = None,
) -> PageRequest:
    return make_page_request(limit, cursor)


Pagination = Annotated[PageRequest, Depends(pagination)]


# --------------------------------------------------------------------- locale
async def request_locale(
    user: OptionalUser = None,
    accept_language: Annotated[str | None, Header()] = None,
) -> str:
    """The user's stored preference wins; otherwise negotiate ``Accept-Language``."""
    if user is not None and user.locale in settings.SUPPORTED_LOCALES:
        return user.locale
    if accept_language:
        for chunk in accept_language.split(","):
            tag = chunk.split(";")[0].strip().lower()
            if tag in settings.SUPPORTED_LOCALES:
                return tag
            base = tag.split("-")[0]
            if base in settings.SUPPORTED_LOCALES:
                return base
    return settings.DEFAULT_LOCALE


Locale = Annotated[str, Depends(request_locale)]


# --------------------------------------------------------------------- misc
async def db_session_scope() -> AsyncIterator[AsyncSession]:
    async for session in get_session():
        yield session
