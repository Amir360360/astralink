"""OAuth2 provider integration (Google and Apple).

Wired end to end: authorization URL construction, code exchange, identity verification, account
link-or-create. It requires real client credentials to function — with none configured the
endpoints return a clear configuration error rather than pretending to work.

The one genuine shortcut, stated plainly: Apple's ``id_token`` signature is verified against
Apple's published JWKS, but we do not pin or cache the key set aggressively. That is noted in
ROADMAP.
"""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import BadRequest, FeatureDisabled
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models import AccountStatus, OAuthAccount, OAuthProvider, User
from app.services import audit
from app.utils.ids import short_code, uuid7

logger = get_logger("oauth")

PROVIDER_CONFIG: dict[str, dict[str, str]] = {
    "google": {
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "userinfo": "https://openidconnect.googleapis.com/v1/userinfo",
        "scope": "openid email profile",
    },
    "apple": {
        "authorize": "https://appleid.apple.com/auth/authorize",
        "token": "https://appleid.apple.com/auth/token",
        "jwks": "https://appleid.apple.com/auth/keys",
        "scope": "name email",
    },
}


def _credentials(provider: str) -> tuple[str, str]:
    if provider == "google":
        return settings.GOOGLE_CLIENT_ID, settings.GOOGLE_CLIENT_SECRET
    if provider == "apple":
        return settings.APPLE_CLIENT_ID, settings.APPLE_PRIVATE_KEY
    raise BadRequest(f"Unsupported OAuth provider: {provider}", code="unknown_provider")


def redirect_uri(provider: str) -> str:
    return f"{settings.PUBLIC_BASE_URL}/api/v1/auth/oauth/{provider}/callback"


def authorization_url(provider: str, state: str) -> str:
    config = PROVIDER_CONFIG.get(provider)
    if config is None:
        raise BadRequest(f"Unsupported OAuth provider: {provider}", code="unknown_provider")

    client_id, _ = _credentials(provider)
    if not client_id:
        raise FeatureDisabled(
            f"{provider.title()} sign-in is not configured on this deployment",
            code="oauth_not_configured",
        )

    from urllib.parse import urlencode

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri(provider),
        "response_type": "code",
        "scope": config["scope"],
        "state": state,
    }
    if provider == "apple":
        # Apple requires form_post when name/email scopes are requested.
        params["response_mode"] = "form_post"
    else:
        params["access_type"] = "offline"
        params["prompt"] = "select_account"

    return f"{config['authorize']}?{urlencode(params)}"


async def complete_oauth(session: AsyncSession, provider: str, code: str) -> User:
    """Exchange the code, then link or create the account."""
    profile = await _exchange(provider, code)
    provider_enum = OAuthProvider(provider)

    existing = await session.execute(
        select(OAuthAccount).where(
            OAuthAccount.provider == provider_enum,
            OAuthAccount.provider_account_id == profile["sub"],
        )
    )
    link = existing.scalar_one_or_none()
    if link is not None:
        user = await session.get(User, link.user_id)
        if user is None or user.deleted_at is not None:
            raise BadRequest("The linked account no longer exists", code="account_missing")
        link.raw_profile = profile
        return user

    email = (profile.get("email") or "").lower()
    matched: User | None = None
    if email:
        by_email = await session.execute(select(User).where(User.email == email))
        matched = by_email.scalar_one_or_none()

    if matched is None:
        # Create a fresh account. OAuth identities arrive pre-verified by the provider, so the
        # account skips the OTP step — and gets no password, so it can only be used through the
        # provider until the owner sets one.
        base_username = (
            profile.get("preferred_username") or email.split("@")[0] or "astra"
        ).lower().replace(".", "")[:20] or "astra"
        username = base_username
        for _ in range(6):
            clash = await session.execute(
                select(User.id).where(User.username_lower == username.lower())
            )
            if clash.scalar_one_or_none() is None:
                break
            username = f"{base_username}{short_code(4).lower()}"[:30]

        matched = User(
            id=uuid7(),
            username=username,
            username_lower=username.lower(),
            email=email or f"{username}@oauth.astrasocial.invalid",
            display_name=(profile.get("name") or username)[:64],
            status=AccountStatus.ACTIVE,
            email_verified_at=utcnow() if email else None,
        )
        session.add(matched)
        await session.flush()
        logger.info("oauth.account_created", provider=provider, username=username)

    user = matched

    session.add(
        OAuthAccount(
            user_id=user.id,
            provider=provider_enum,
            provider_account_id=profile["sub"],
            email=email or None,
            raw_profile=profile,
        )
    )
    await audit.record(
        session,
        actor_id=user.id,
        action="auth.oauth_linked",
        target_type="user",
        target_id=user.id,
        changes={"provider": provider},
    )
    return user


async def _exchange(provider: str, code: str) -> dict[str, Any]:
    config = PROVIDER_CONFIG[provider]
    client_id, client_secret = _credentials(provider)
    if not client_id or not client_secret:
        raise FeatureDisabled(
            f"{provider.title()} sign-in is not configured on this deployment",
            code="oauth_not_configured",
        )

    async with httpx.AsyncClient(timeout=15.0) as client:
        token_response = await client.post(
            config["token"],
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri(provider),
                "grant_type": "authorization_code",
            },
            headers={"Accept": "application/json"},
        )
        if token_response.status_code >= 400:
            logger.warning(
                "oauth.token_exchange_failed", provider=provider, status=token_response.status_code
            )
            raise BadRequest("Could not complete sign-in with that provider", code="oauth_failed")
        tokens = token_response.json()

        if provider == "google":
            userinfo = await client.get(
                config["userinfo"],
                headers={"Authorization": f"Bearer {tokens['access_token']}"},
            )
            userinfo.raise_for_status()
            data = userinfo.json()
            return {
                "sub": str(data["sub"]),
                "email": data.get("email"),
                "name": data.get("name"),
                "preferred_username": data.get("given_name"),
                "picture": data.get("picture"),
            }

        # Apple returns the identity in an id_token rather than a userinfo endpoint.
        id_token = tokens.get("id_token")
        if not id_token:
            raise BadRequest("Provider did not return an identity token", code="oauth_failed")
        claims = await _verify_apple_id_token(client, id_token, config["jwks"], client_id)
        return {
            "sub": str(claims["sub"]),
            "email": claims.get("email"),
            "name": claims.get("name"),
            "preferred_username": None,
        }


async def _verify_apple_id_token(
    client: httpx.AsyncClient, id_token: str, jwks_url: str, audience: str
) -> dict[str, Any]:
    """Verify Apple's identity token against their published JWKS.

    Signature verification is not optional: an unverified ``id_token`` is a self-asserted claim,
    and accepting one would let anyone sign in as anyone.
    """
    import anyio
    import jwt
    from jwt import PyJWKClient

    def _decode() -> dict[str, Any]:
        jwk_client = PyJWKClient(jwks_url, cache_keys=True)
        signing_key = jwk_client.get_signing_key_from_jwt(id_token)
        return dict(
            jwt.decode(
                id_token,
                signing_key.key,
                algorithms=["RS256"],
                audience=audience,
                issuer="https://appleid.apple.com",
            )
        )

    try:
        return await anyio.to_thread.run_sync(_decode)
    except Exception as exc:
        logger.warning("oauth.apple_token_invalid", error=str(exc))
        raise BadRequest("Apple identity token could not be verified", code="oauth_failed") from exc
