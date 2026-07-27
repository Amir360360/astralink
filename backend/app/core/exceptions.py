"""Domain exceptions and their HTTP mapping.

Handlers raise semantic errors (``NotFound``, ``PermissionDenied``) and a single
exception handler in ``main.py`` turns them into the uniform error envelope:

```json
{"error": {"code": "not_found", "message": "Post not found", "detail": {...}}}
```

A stable machine-readable ``code`` means clients can branch on behaviour without
string-matching prose, and the prose stays localisable.
"""

from __future__ import annotations

from typing import Any


class AstraError(Exception):
    """Base class for every expected application error."""

    status_code: int = 400
    code: str = "bad_request"
    message: str = "Request could not be processed"

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        detail: dict[str, Any] | None = None,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message or self.message
        self.code = code or self.code
        self.detail = detail or {}
        self.status_code = status_code or self.status_code
        self.headers = headers or {}
        super().__init__(self.message)

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail:
            payload["detail"] = self.detail
        return {"error": payload}


class BadRequest(AstraError):
    status_code = 400
    code = "bad_request"
    message = "Invalid request"


class ValidationFailed(AstraError):
    status_code = 422
    code = "validation_failed"
    message = "Validation failed"


class Unauthorized(AstraError):
    status_code = 401
    code = "unauthorized"
    message = "Authentication required"

    def __init__(self, message: str | None = None, **kwargs: Any) -> None:
        kwargs.setdefault("headers", {"WWW-Authenticate": "Bearer"})
        super().__init__(message, **kwargs)


class InvalidCredentials(Unauthorized):
    code = "invalid_credentials"
    message = "Incorrect username or password"


class TokenExpired(Unauthorized):
    code = "token_expired"
    message = "Access token has expired"


class TokenInvalid(Unauthorized):
    code = "token_invalid"
    message = "Token is malformed or has been revoked"


class MFARequired(AstraError):
    status_code = 401
    code = "mfa_required"
    message = "Two-factor authentication is required"


class AccountLocked(AstraError):
    status_code = 423
    code = "account_locked"
    message = "Account temporarily locked after repeated failed logins"


class AccountNotVerified(AstraError):
    status_code = 403
    code = "account_not_verified"
    message = "Verify your email or phone before continuing"


class AccountSuspended(AstraError):
    status_code = 403
    code = "account_suspended"
    message = "This account has been suspended"


class PermissionDenied(AstraError):
    status_code = 403
    code = "permission_denied"
    message = "You do not have permission to perform this action"


class NotFound(AstraError):
    status_code = 404
    code = "not_found"
    message = "Resource not found"


class Conflict(AstraError):
    status_code = 409
    code = "conflict"
    message = "Resource already exists"


class Gone(AstraError):
    status_code = 410
    code = "gone"
    message = "Resource is no longer available"


class PayloadTooLarge(AstraError):
    status_code = 413
    code = "payload_too_large"
    message = "Uploaded file exceeds the maximum allowed size"


class UnsupportedMedia(AstraError):
    status_code = 415
    code = "unsupported_media_type"
    message = "This file type is not supported"


class RateLimited(AstraError):
    status_code = 429
    code = "rate_limited"
    message = "Too many requests — slow down"

    def __init__(self, retry_after: int = 60, **kwargs: Any) -> None:
        kwargs.setdefault("headers", {"Retry-After": str(retry_after)})
        kwargs.setdefault("detail", {"retry_after": retry_after})
        super().__init__(**kwargs)


class SlowMode(RateLimited):
    code = "slow_mode"
    message = "Slow mode is enabled in this chat"


class Blocked(AstraError):
    status_code = 403
    code = "blocked"
    message = "This action is not available between these accounts"


class PrivateAccount(AstraError):
    status_code = 403
    code = "private_account"
    message = "This account is private"


class MediaNotReady(AstraError):
    status_code = 409
    code = "media_not_ready"
    message = "Media is still being processed"


class FeatureDisabled(AstraError):
    status_code = 403
    code = "feature_disabled"
    message = "This feature is not currently available"


class ServiceUnavailable(AstraError):
    status_code = 503
    code = "service_unavailable"
    message = "A dependency is unavailable — try again shortly"
