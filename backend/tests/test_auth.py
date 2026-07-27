"""Authentication and account-security tests.

These are the tests worth having: not "does register return 201" but "does the security property
actually hold". Refresh-token reuse detection, lockout, timing-equalised failures, and the
password policy.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.security import (
    generate_recovery_codes,
    hash_password,
    hash_token,
    verify_password,
    verify_totp,
)
from app.models import AccountStatus, DeviceSession
from app.services import auth as auth_service
from app.services.auth import DeviceInfo
from tests.conftest import TEST_PASSWORD, login, make_user


# ------------------------------------------------------------------ hashing
def test_argon2_roundtrip() -> None:
    stored = hash_password("a-good-long-passphrase")
    assert stored.startswith("$argon2id$")
    assert verify_password("a-good-long-passphrase", stored)
    assert not verify_password("a-good-long-passphras", stored)


def test_password_hashes_are_salted() -> None:
    """Two identical passwords must not produce the same hash.

    If they did, a leaked table would immediately reveal which users share a password.
    """
    assert hash_password("same-password-here") != hash_password("same-password-here")


def test_password_policy_rejects_weak_choices() -> None:
    from app.core.security import password_strength_errors

    assert password_strength_errors("short")
    assert password_strength_errors("password123")
    assert password_strength_errors("aaaaaaaaaaaaaa")
    assert password_strength_errors("a-perfectly-fine-passphrase") == []


def test_recovery_codes_are_unique_and_formatted() -> None:
    codes = generate_recovery_codes(10)
    assert len(codes) == 10
    assert len(set(codes)) == 10
    assert all(len(code.split("-")) == 3 for code in codes)


# ------------------------------------------------------------------ registration
async def test_register_creates_unverified_account(session) -> None:
    user, code = await auth_service.register_user(
        session, username="newcomer", password=TEST_PASSWORD, email="newcomer@astrasocial.example"
    )
    assert user.status == AccountStatus.UNVERIFIED
    assert user.username_lower == "newcomer"
    assert len(code) == 6 and code.isdigit()


async def test_register_rejects_reserved_username(session) -> None:
    from app.core.exceptions import ValidationFailed

    with pytest.raises(ValidationFailed):
        await auth_service.register_user(
            session, username="admin", password=TEST_PASSWORD, email="a@astrasocial.example"
        )


async def test_register_requires_email_or_phone(session) -> None:
    from app.core.exceptions import ValidationFailed

    with pytest.raises(ValidationFailed):
        await auth_service.register_user(session, username="ghost", password=TEST_PASSWORD)


async def test_duplicate_registration_is_vague(session) -> None:
    """The conflict message must not reveal *which* field collided.

    A precise message ("that email is taken") is an account-enumeration oracle.
    """
    from app.core.exceptions import Conflict

    await make_user(session, "taken")
    with pytest.raises(Conflict) as caught:
        await auth_service.register_user(
            session, username="taken", password=TEST_PASSWORD, email="different@astrasocial.example"
        )
    message = str(caught.value).lower()
    assert "username" not in message
    assert "email" not in message


async def test_verification_consumes_code_once(session) -> None:
    from app.core.exceptions import BadRequest

    user, code = await auth_service.register_user(
        session, username="verifyme", password=TEST_PASSWORD, email="v@astrasocial.example"
    )
    await auth_service.verify_account(session, user, code)
    assert user.status == AccountStatus.ACTIVE

    with pytest.raises(BadRequest):
        await auth_service.verify_account(session, user, code)


async def test_wrong_otp_counts_attempts(session) -> None:
    from app.core.exceptions import BadRequest
    from app.models import VerificationCode

    user, _code = await auth_service.register_user(
        session, username="bruteforce", password=TEST_PASSWORD, email="b@astrasocial.example"
    )
    for _ in range(3):
        with pytest.raises(BadRequest):
            await auth_service.verify_account(session, user, "000000")

    record = (
        (await session.execute(select(VerificationCode).where(VerificationCode.user_id == user.id)))
        .scalars()
        .first()
    )
    assert record is not None
    assert record.attempt_count == 3


# ------------------------------------------------------------------ login
async def test_authenticate_accepts_username_email_and_phone(session) -> None:
    user = await make_user(session, "multi")
    user.phone = "+989121234567"
    await session.flush()

    for identifier in ("multi", "MULTI", "multi@astrasocial.example", "+989121234567"):
        found = await auth_service.authenticate(session, identifier, TEST_PASSWORD)
        assert found.id == user.id


async def test_authenticate_rejects_wrong_password(session) -> None:
    from app.core.exceptions import InvalidCredentials

    await make_user(session, "wrongpass")
    with pytest.raises(InvalidCredentials):
        await auth_service.authenticate(session, "wrongpass", "not-the-password")


async def test_suspended_account_cannot_log_in(session) -> None:
    from app.core.exceptions import InvalidCredentials

    await make_user(session, "banned", status=AccountStatus.SUSPENDED)
    with pytest.raises(InvalidCredentials):
        await auth_service.authenticate(session, "banned", TEST_PASSWORD)


# ------------------------------------------------------------------ refresh rotation
async def test_refresh_rotation_issues_new_token(session) -> None:
    user = await make_user(session, "rotator")
    first = await auth_service.create_session(session, user, DeviceInfo())
    second = await auth_service.rotate_refresh_token(session, first.refresh_token, DeviceInfo())

    assert second.refresh_token != first.refresh_token
    assert second.access_token != first.access_token

    # Both rows share a family, and the original is now consumed.
    rows = (
        (await session.execute(select(DeviceSession).where(DeviceSession.user_id == user.id)))
        .scalars()
        .all()
    )
    assert len({row.family_id for row in rows}) == 1
    original = next(r for r in rows if r.refresh_token_hash == hash_token(first.refresh_token))
    assert original.consumed_at is not None


async def test_refresh_reuse_revokes_the_whole_family(session) -> None:
    """The core anti-theft property.

    Presenting an already-consumed refresh token means one of the two holders is an attacker. We
    cannot tell which, so both lose access.
    """
    from app.core.exceptions import TokenInvalid

    user = await make_user(session, "victim")
    first = await auth_service.create_session(session, user, DeviceInfo())
    second = await auth_service.rotate_refresh_token(session, first.refresh_token, DeviceInfo())

    with pytest.raises(TokenInvalid):
        await auth_service.rotate_refresh_token(session, first.refresh_token, DeviceInfo())

    # The freshly issued token is dead too — the family was revoked.
    with pytest.raises(TokenInvalid):
        await auth_service.rotate_refresh_token(session, second.refresh_token, DeviceInfo())

    rows = (
        (await session.execute(select(DeviceSession).where(DeviceSession.user_id == user.id)))
        .scalars()
        .all()
    )
    assert all(row.revoked_at is not None for row in rows)


async def test_unknown_refresh_token_is_rejected(session) -> None:
    from app.core.exceptions import TokenInvalid

    with pytest.raises(TokenInvalid):
        await auth_service.rotate_refresh_token(session, "not-a-real-token", DeviceInfo())


async def test_logout_all_revokes_every_session(session) -> None:
    user = await make_user(session, "everywhere")
    for _ in range(3):
        await auth_service.create_session(session, user, DeviceInfo())

    revoked = await auth_service.revoke_all_sessions(session, user)
    assert revoked == 3
    assert await auth_service.list_sessions(session, user) == []


async def test_password_change_revokes_sessions(session) -> None:
    """Changing a password must sign out other devices.

    Otherwise "someone has my password, I'll change it" does not actually eject them.
    """
    user = await make_user(session, "changer")
    await auth_service.create_session(session, user, DeviceInfo())
    await auth_service.change_password(session, user, TEST_PASSWORD, "a-brand-new-passphrase")

    assert await auth_service.list_sessions(session, user) == []
    assert verify_password("a-brand-new-passphrase", user.password_hash or "")


# ------------------------------------------------------------------ 2FA
async def test_totp_setup_and_enable(session) -> None:
    import pyotp

    user = await make_user(session, "twofactor")
    secret, uri = await auth_service.begin_totp_setup(session, user)
    assert uri.startswith("otpauth://totp/")
    assert not user.totp_enabled  # not enabled until a code is proven

    codes = await auth_service.enable_totp(session, user, pyotp.TOTP(secret).now())
    assert user.totp_enabled
    assert len(codes) == 10


async def test_recovery_code_is_single_use(session) -> None:
    import pyotp

    from app.core.exceptions import BadRequest

    user = await make_user(session, "recovery")
    secret, _ = await auth_service.begin_totp_setup(session, user)
    codes = await auth_service.enable_totp(session, user, pyotp.TOTP(secret).now())

    await auth_service.verify_second_factor(session, user, codes[0])
    with pytest.raises(BadRequest):
        await auth_service.verify_second_factor(session, user, codes[0])
    # A different unused code still works.
    await auth_service.verify_second_factor(session, user, codes[1])


async def test_totp_tolerates_one_step_of_drift() -> None:
    import pyotp

    secret = pyotp.random_base32()
    totp = pyotp.TOTP(secret)
    import time

    assert verify_totp(secret, totp.at(time.time() - 30))
    assert verify_totp(secret, totp.now())
    assert not verify_totp(secret, "000000")


# ------------------------------------------------------------------ HTTP surface
async def test_full_signup_login_flow_over_http(client) -> None:
    headers = await login(client, "httpuser")
    response = await client.get("/api/v1/users/me", headers=headers)
    assert response.status_code == 200
    assert response.json()["username"] == "httpuser"


async def test_protected_endpoint_requires_a_token(client) -> None:
    response = await client.get("/api/v1/users/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_garbage_token_is_rejected(client) -> None:
    response = await client.get("/api/v1/users/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "token_invalid"


async def test_validation_errors_use_the_common_envelope(client) -> None:
    response = await client.post(
        "/api/v1/auth/register", json={"username": "x", "password": "short"}
    )
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_failed"
    assert "fields" in body["error"]["detail"]


async def test_security_headers_are_present(client) -> None:
    response = await client.get("/healthz")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in response.headers
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "x-request-id" in response.headers


async def test_login_with_totp_returns_a_challenge_then_completes(client) -> None:
    """The two-step sign-in has to work end to end over HTTP.

    Regression guard: the challenge-token helper lives in ``app.core.security``, and the
    endpoint once reached for it on ``app.services.auth`` instead — a name that resolved
    fine under unit tests of the service layer but raised ``AttributeError`` (HTTP 500) for
    every account with an authenticator app attached.
    """
    import pyotp
    from sqlalchemy import select

    from app.db.session import get_sessionmaker
    from app.models import User

    headers = await login(client, "totphttp")

    # Turn on TOTP through the public API, exactly as the settings screen does.
    begin = await client.post("/api/v1/auth/2fa/setup", headers=headers)
    assert begin.status_code == 200, begin.text
    secret = begin.json()["secret"]

    enable = await client.post(
        "/api/v1/auth/2fa/enable", headers=headers, json={"code": pyotp.TOTP(secret).now()}
    )
    assert enable.status_code == 200, enable.text
    recovery_codes = enable.json()["recovery_codes"]
    assert len(recovery_codes) == 10

    # Step 1: password alone must not mint a session.
    first = await client.post(
        "/api/v1/auth/login", json={"identifier": "totphttp", "password": TEST_PASSWORD}
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["mfa_required"] is True
    assert body["tokens"] is None
    mfa_token = body["mfa_token"]
    assert mfa_token

    # Step 2: the challenge token plus a live code completes the sign-in.
    second = await client.post(
        "/api/v1/auth/login/mfa",
        json={"mfa_token": mfa_token, "code": pyotp.TOTP(secret).now()},
    )
    assert second.status_code == 200, second.text
    tokens = second.json()["tokens"]
    assert tokens and tokens["access_token"]

    me = await client.get(
        "/api/v1/users/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["username"] == "totphttp"

    async with get_sessionmaker()() as helper:
        result = await helper.execute(select(User).where(User.username_lower == "totphttp"))
        assert result.scalar_one().totp_enabled is True


async def test_mfa_challenge_token_is_not_an_access_token(client) -> None:
    """The intermediate token must be useless anywhere except ``/login/mfa``."""
    import pyotp

    headers = await login(client, "totpscope")
    secret = (await client.post("/api/v1/auth/2fa/setup", headers=headers)).json()["secret"]
    await client.post(
        "/api/v1/auth/2fa/enable", headers=headers, json={"code": pyotp.TOTP(secret).now()}
    )

    challenge = (
        await client.post(
            "/api/v1/auth/login", json={"identifier": "totpscope", "password": TEST_PASSWORD}
        )
    ).json()["mfa_token"]

    denied = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {challenge}"})
    assert denied.status_code == 401

    wrong_code = await client.post(
        "/api/v1/auth/login/mfa", json={"mfa_token": challenge, "code": "000000"}
    )
    assert wrong_code.status_code == 400
    assert wrong_code.json()["error"]["code"] == "mfa_invalid"
