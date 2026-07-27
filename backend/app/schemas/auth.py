"""Authentication request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import EmailStr, Field, field_validator, model_validator

from app.schemas.common import ORMModel, StrictModel


class RegisterRequest(StrictModel):
    username: str = Field(min_length=2, max_length=30, examples=["nadia.k"])
    password: str = Field(min_length=10, max_length=256, examples=["a-long-passphrase"])
    email: EmailStr | None = Field(default=None, examples=["nadia@example.com"])
    phone: str | None = Field(default=None, max_length=24, examples=["+989121234567"])
    display_name: str | None = Field(default=None, max_length=64, examples=["Nadia K."])
    locale: str = Field(default="en", pattern=r"^(en|fa)$")

    @model_validator(mode="after")
    def _require_contact(self) -> RegisterRequest:
        if not self.email and not self.phone:
            raise ValueError("Provide an email address or a phone number")
        return self

    @field_validator("phone")
    @classmethod
    def _normalise_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = "".join(ch for ch in value if ch.isdigit() or ch == "+")
        if not cleaned.startswith("+") or len(cleaned) < 8:
            raise ValueError("Phone number must be in E.164 format, e.g. +989121234567")
        return cleaned


class VerifyRequest(StrictModel):
    identifier: str = Field(max_length=320, description="Username, email or phone")
    code: str = Field(min_length=4, max_length=8, examples=["482913"])


class ResendOtpRequest(StrictModel):
    identifier: str = Field(max_length=320)


class LoginRequest(StrictModel):
    identifier: str = Field(max_length=320, examples=["nadia.k"])
    password: str = Field(max_length=256)
    device_name: str | None = Field(default=None, max_length=96, examples=["iPhone 16 Pro"])


class MFALoginRequest(StrictModel):
    mfa_token: str = Field(description="The short-lived token returned by /auth/login")
    code: str = Field(min_length=6, max_length=32, description="TOTP code or recovery code")
    device_name: str | None = Field(default=None, max_length=96)


class RefreshRequest(StrictModel):
    refresh_token: str


class TokenResponse(ORMModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Access-token lifetime in seconds")
    session_id: uuid.UUID


class LoginResponse(ORMModel):
    """Either a token pair, or an MFA challenge — never both."""

    mfa_required: bool = False
    mfa_token: str | None = None
    tokens: TokenResponse | None = None


class PasswordForgotRequest(StrictModel):
    identifier: str = Field(max_length=320)


class PasswordResetRequest(StrictModel):
    identifier: str = Field(max_length=320)
    code: str = Field(min_length=4, max_length=8)
    new_password: str = Field(min_length=10, max_length=256)


class PasswordChangeRequest(StrictModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(min_length=10, max_length=256)


class TotpSetupResponse(ORMModel):
    secret: str
    provisioning_uri: str = Field(description="otpauth:// URI for a QR code")


class TotpEnableRequest(StrictModel):
    code: str = Field(min_length=6, max_length=6)


class TotpEnableResponse(ORMModel):
    recovery_codes: list[str] = Field(description="Shown exactly once. Store them somewhere safe.")


class TotpDisableRequest(StrictModel):
    password: str = Field(max_length=256)


class DeviceSessionOut(ORMModel):
    id: uuid.UUID
    device_name: str
    device_kind: str
    user_agent: str
    ip_address: str
    approx_location: str | None = None
    created_at: datetime
    last_used_at: datetime
    is_current: bool = False


class OAuthStartResponse(ORMModel):
    authorization_url: str
    state: str
