"""Authentication endpoints."""

from __future__ import annotations

import contextlib
import secrets
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from app.config import settings
from app.core.exceptions import BadRequest, NotFound, Unauthorized
from app.core.logging import get_logger
from app.core.rate_limit import RateLimiter, limit_auth
from app.core.security import create_mfa_challenge_token, decode_token
from app.deps import CurrentUser, SessionDep
from app.schemas.auth import (
    DeviceSessionOut,
    LoginRequest,
    LoginResponse,
    MFALoginRequest,
    OAuthStartResponse,
    PasswordChangeRequest,
    PasswordForgotRequest,
    PasswordResetRequest,
    RefreshRequest,
    RegisterRequest,
    ResendOtpRequest,
    TokenResponse,
    TotpDisableRequest,
    TotpEnableRequest,
    TotpEnableResponse,
    TotpSetupResponse,
    VerifyRequest,
)
from app.schemas.common import OkResponse
from app.schemas.user import UserPrivate
from app.services import auth as auth_service
from app.services.auth import DeviceInfo

logger = get_logger("api.auth")
router = APIRouter(prefix="/auth", tags=["auth"])

# Registration and OTP resend get their own tighter buckets: they send email/SMS, so abuse costs
# real money as well as reputation.
limit_register = RateLimiter("auth_register", "5/3600")
limit_otp = RateLimiter("auth_otp", "3/3600")


def device_from_request(request: Request, device_name: str | None = None) -> DeviceInfo:
    forwarded = request.headers.get("x-forwarded-for", "")
    ip = (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "")
    )
    user_agent = request.headers.get("user-agent", "")
    return DeviceInfo(
        user_agent=user_agent,
        ip_address=ip,
        device_name=device_name or _guess_device_name(user_agent),
        device_kind=_guess_device_kind(user_agent),
    )


def _guess_device_name(user_agent: str) -> str:
    lowered = user_agent.lower()
    for needle, label in (
        ("iphone", "iPhone"),
        ("ipad", "iPad"),
        ("macintosh", "Mac"),
        ("android", "Android device"),
        ("windows", "Windows PC"),
        ("linux", "Linux device"),
    ):
        if needle in lowered:
            return label
    return "Unknown device"


def _guess_device_kind(user_agent: str) -> str:
    lowered = user_agent.lower()
    if any(needle in lowered for needle in ("iphone", "android", "ipad", "mobile")):
        return "mobile"
    if "astrasocial" in lowered:
        return "app"
    return "web"


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    """Also set an HttpOnly cookie so the server-rendered legacy UI can refresh.

    ``SameSite=Lax`` blocks the cross-site request forgery vector while still working for
    top-level navigation, and the path restriction means the cookie is only sent to the one
    endpoint that needs it.
    """
    response.set_cookie(
        "astra_refresh",
        refresh_token,
        max_age=settings.REFRESH_TOKEN_TTL_DAYS * 86400,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/api/v1/auth",
    )


@router.post(
    "/register",
    response_model=UserPrivate,
    status_code=status.HTTP_201_CREATED,
    summary="Create an account",
    responses={409: {"description": "Username, email or phone already in use"}},
)
async def register(
    payload: RegisterRequest,
    session: SessionDep,
    _: Annotated[None, Depends(limit_register)],
) -> UserPrivate:
    user, code = await auth_service.register_user(
        session,
        username=payload.username,
        password=payload.password,
        email=payload.email,
        phone=payload.phone,
        display_name=payload.display_name,
        locale=payload.locale,
    )
    await session.commit()

    from app.workers.tasks import send_verification_email

    send_verification_email.delay(str(user.id), code)
    # Development convenience only: in any other environment the code goes out of band.
    if not settings.is_production:
        logger.info("auth.otp_issued", username=user.username, code=code)

    return UserPrivate.model_validate(user)


@router.post("/verify", response_model=OkResponse, summary="Confirm email or phone")
async def verify(
    payload: VerifyRequest,
    session: SessionDep,
    _: Annotated[None, Depends(limit_auth)],
) -> OkResponse:
    from sqlalchemy import or_, select

    from app.models import User

    lookup = payload.identifier.strip().lower()
    result = await session.execute(
        select(User).where(
            or_(
                User.username_lower == lookup,
                User.email == lookup,
                User.phone == payload.identifier.strip(),
            )
        )
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise NotFound("Account not found")

    await auth_service.verify_account(session, user, payload.code)
    await session.commit()
    return OkResponse(message="Your account is verified")


@router.post("/resend-otp", response_model=OkResponse, summary="Re-send a verification code")
async def resend_otp(
    payload: ResendOtpRequest,
    session: SessionDep,
    _: Annotated[None, Depends(limit_otp)],
) -> OkResponse:
    from sqlalchemy import or_, select

    from app.models import User, VerificationChannel

    lookup = payload.identifier.strip().lower()
    result = await session.execute(
        select(User).where(or_(User.username_lower == lookup, User.email == lookup))
    )
    user = result.scalar_one_or_none()
    # Always answer the same way: differing responses would confirm which accounts exist.
    if user is not None:
        code = await auth_service.issue_verification_code(
            session,
            user,
            channel=VerificationChannel.EMAIL if user.email else VerificationChannel.PHONE,
        )
        await session.commit()
        from app.workers.tasks import send_verification_email

        send_verification_email.delay(str(user.id), code)
        if not settings.is_production:
            logger.info("auth.otp_resent", username=user.username, code=code)
    return OkResponse(message="If that account exists, a new code is on its way")


@router.post("/login", response_model=LoginResponse, summary="Sign in")
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    _: Annotated[None, Depends(limit_auth)],
) -> LoginResponse:
    user = await auth_service.authenticate(session, payload.identifier, payload.password)

    if user.totp_enabled:
        await session.commit()
        return LoginResponse(
            mfa_required=True,
            mfa_token=create_mfa_challenge_token(str(user.id)),
        )

    tokens = await auth_service.create_session(
        session, user, device_from_request(request, payload.device_name)
    )
    await session.commit()
    _set_refresh_cookie(response, tokens.refresh_token)
    return LoginResponse(tokens=TokenResponse(**tokens.__dict__))


@router.post("/login/mfa", response_model=LoginResponse, summary="Complete two-factor sign-in")
async def login_mfa(
    payload: MFALoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    _: Annotated[None, Depends(limit_auth)],
) -> LoginResponse:
    from app.models import User

    claims = decode_token(payload.mfa_token, expected_type="mfa")
    user = await session.get(User, uuid.UUID(claims["sub"]))
    if user is None or user.deleted_at is not None:
        raise Unauthorized("Account not found")

    await auth_service.verify_second_factor(session, user, payload.code)
    tokens = await auth_service.create_session(
        session, user, device_from_request(request, payload.device_name)
    )
    await session.commit()
    _set_refresh_cookie(response, tokens.refresh_token)
    return LoginResponse(tokens=TokenResponse(**tokens.__dict__))


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Rotate the refresh token",
    responses={401: {"description": "Token invalid, expired, or reused (family revoked)"}},
)
async def refresh(
    request: Request,
    response: Response,
    session: SessionDep,
    payload: RefreshRequest | None = None,
) -> TokenResponse:
    token = (payload.refresh_token if payload else None) or request.cookies.get("astra_refresh")
    if not token:
        raise Unauthorized("A refresh token is required")

    tokens = await auth_service.rotate_refresh_token(session, token, device_from_request(request))
    await session.commit()
    _set_refresh_cookie(response, tokens.refresh_token)
    return TokenResponse(**tokens.__dict__)


@router.post("/logout", response_model=OkResponse, summary="Sign out of this device")
async def logout(
    request: Request,
    response: Response,
    session: SessionDep,
    user: CurrentUser,
) -> OkResponse:
    session_id = getattr(request.state, "session_id", None)
    if session_id:
        # Already-revoked sessions are fine: logout is idempotent.
        with contextlib.suppress(NotFound):
            await auth_service.revoke_session(session, user, uuid.UUID(session_id))

    # Deny-list the presented access token so it dies now rather than in 15 minutes.
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        try:
            claims = decode_token(authorization[7:], expected_type="access")
            await auth_service.revoke_access_token(claims.get("jti", ""))
        except Unauthorized:
            pass

    await session.commit()
    response.delete_cookie("astra_refresh", path="/api/v1/auth")
    return OkResponse(message="Signed out")


@router.post("/logout-all", response_model=OkResponse, summary="Sign out everywhere")
async def logout_all(response: Response, session: SessionDep, user: CurrentUser) -> OkResponse:
    revoked = await auth_service.revoke_all_sessions(session, user)
    await session.commit()
    response.delete_cookie("astra_refresh", path="/api/v1/auth")
    return OkResponse(message=f"Signed out of {revoked} session(s)")


@router.post("/password/forgot", response_model=OkResponse, summary="Request a password reset")
async def password_forgot(
    payload: PasswordForgotRequest,
    session: SessionDep,
    _: Annotated[None, Depends(limit_otp)],
) -> OkResponse:
    from sqlalchemy import or_, select

    from app.models import User, VerificationChannel

    lookup = payload.identifier.strip().lower()
    result = await session.execute(
        select(User).where(or_(User.username_lower == lookup, User.email == lookup))
    )
    user = result.scalar_one_or_none()
    if user is not None:
        code = await auth_service.issue_verification_code(
            session,
            user,
            channel=VerificationChannel.EMAIL if user.email else VerificationChannel.PHONE,
            purpose="password_reset",
        )
        await session.commit()
        from app.workers.tasks import send_password_reset_email

        send_password_reset_email.delay(str(user.id), code)
        if not settings.is_production:
            logger.info("auth.reset_code_issued", username=user.username, code=code)
    return OkResponse(message="If that account exists, a reset code is on its way")


@router.post("/password/reset", response_model=OkResponse, summary="Set a new password")
async def password_reset(
    payload: PasswordResetRequest,
    session: SessionDep,
    _: Annotated[None, Depends(limit_auth)],
) -> OkResponse:
    from sqlalchemy import or_, select

    from app.models import User

    lookup = payload.identifier.strip().lower()
    result = await session.execute(
        select(User).where(or_(User.username_lower == lookup, User.email == lookup))
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise BadRequest("Invalid reset request", code="invalid_reset")

    await auth_service.reset_password(session, user, payload.code, payload.new_password)
    await session.commit()
    return OkResponse(message="Password updated — sign in again")


@router.post("/password/change", response_model=OkResponse, summary="Change your password")
async def password_change(
    payload: PasswordChangeRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    await auth_service.change_password(
        session, user, payload.current_password, payload.new_password
    )
    await session.commit()
    return OkResponse(message="Password changed — other sessions have been signed out")


@router.post("/2fa/setup", response_model=TotpSetupResponse, summary="Begin 2FA setup")
async def totp_setup(session: SessionDep, user: CurrentUser) -> TotpSetupResponse:
    secret, uri = await auth_service.begin_totp_setup(session, user)
    await session.commit()
    return TotpSetupResponse(secret=secret, provisioning_uri=uri)


@router.post("/2fa/enable", response_model=TotpEnableResponse, summary="Finish 2FA setup")
async def totp_enable(
    payload: TotpEnableRequest, session: SessionDep, user: CurrentUser
) -> TotpEnableResponse:
    codes = await auth_service.enable_totp(session, user, payload.code)
    await session.commit()
    return TotpEnableResponse(recovery_codes=codes)


@router.post("/2fa/disable", response_model=OkResponse, summary="Turn off 2FA")
async def totp_disable(
    payload: TotpDisableRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    await auth_service.disable_totp(session, user, payload.password)
    await session.commit()
    return OkResponse(message="Two-factor authentication disabled")


@router.get(
    "/sessions", response_model=list[DeviceSessionOut], summary="List your signed-in devices"
)
async def list_sessions(
    request: Request, session: SessionDep, user: CurrentUser
) -> list[DeviceSessionOut]:
    current_id = getattr(request.state, "session_id", None)
    records = await auth_service.list_sessions(session, user)
    return [
        DeviceSessionOut(
            id=record.id,
            device_name=record.device_name,
            device_kind=record.device_kind,
            user_agent=record.user_agent,
            ip_address=record.ip_address,
            approx_location=record.approx_location,
            created_at=record.created_at,
            last_used_at=record.last_used_at,
            is_current=str(record.id) == str(current_id),
        )
        for record in records
    ]


@router.delete(
    "/sessions/{session_id}", response_model=OkResponse, summary="Revoke one device session"
)
async def revoke_session(
    session_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> OkResponse:
    await auth_service.revoke_session(session, user, session_id)
    await session.commit()
    return OkResponse(message="Session revoked")


# --------------------------------------------------------------------- OAuth
@router.get(
    "/oauth/{provider}/start",
    response_model=OAuthStartResponse,
    summary="Begin an OAuth sign-in",
    description=(
        "Returns the provider authorization URL and a CSRF `state` value. "
        "Requires the provider's client credentials to be configured."
    ),
)
async def oauth_start(provider: str) -> OAuthStartResponse:
    from app.services.oauth import authorization_url

    state = secrets.token_urlsafe(24)
    return OAuthStartResponse(authorization_url=authorization_url(provider, state), state=state)


@router.get(
    "/oauth/{provider}/callback",
    response_model=LoginResponse,
    summary="Complete an OAuth sign-in",
)
async def oauth_callback(
    provider: str,
    code: str,
    request: Request,
    response: Response,
    session: SessionDep,
    state: str | None = None,
) -> LoginResponse:
    from app.services.oauth import complete_oauth

    user = await complete_oauth(session, provider, code)
    tokens = await auth_service.create_session(session, user, device_from_request(request))
    await session.commit()
    _set_refresh_cookie(response, tokens.refresh_token)
    return LoginResponse(tokens=TokenResponse(**tokens.__dict__))
