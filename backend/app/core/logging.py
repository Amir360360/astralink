"""Structured logging.

Every log line is JSON in production so it is queryable without regex archaeology, and
human-readable in development. A request-scoped ``request_id`` is bound into a contextvar,
so any log emitted anywhere during a request carries it without being threaded through
function signatures.
"""

from __future__ import annotations

import logging
import sys
import uuid
from contextvars import ContextVar
from typing import Any

import structlog

from app.config import settings

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")
user_id_ctx: ContextVar[str] = ContextVar("user_id", default="-")


def _add_context(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    event_dict["request_id"] = request_id_ctx.get()
    user_id = user_id_ctx.get()
    if user_id != "-":
        event_dict["user_id"] = user_id
    return event_dict


_REDACT_KEYS = frozenset(
    {
        "password",
        "new_password",
        "current_password",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "totp_secret",
        "authorization",
        "cookie",
        "set-cookie",
        "recovery_codes",
        "bot_token",
        "client_secret",
        "card",
    }
)


def _redact(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """Last line of defence: never let a credential reach the log sink."""
    for key in list(event_dict):
        if key.casefold() in _REDACT_KEYS:
            event_dict[key] = "«redacted»"
    return event_dict


def configure_logging() -> None:
    processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        _add_context,
        _redact,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    if settings.LOG_JSON:
        processors.append(structlog.processors.JSONRenderer())
    else:
        processors.append(structlog.dev.ConsoleRenderer(colors=True))

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelName(settings.LOG_LEVEL.upper())
        ),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=logging.getLevelName(settings.LOG_LEVEL.upper()),
        force=True,
    )
    # Uvicorn's own access log duplicates ours; ours has the request ID.
    logging.getLogger("uvicorn.access").handlers = []
    logging.getLogger("uvicorn.access").propagate = False
    for noisy in ("sqlalchemy.engine.Engine", "botocore", "urllib3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str = "astrasocial") -> Any:
    """Bind the component name explicitly.

    ``structlog.stdlib.add_logger_name`` needs a stdlib logger underneath; we use
    ``PrintLoggerFactory`` for speed, so the name is bound as ordinary context instead.
    """
    return structlog.get_logger().bind(logger=name)


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


def bind_request(request_id: str, user_id: str | None = None) -> None:
    request_id_ctx.set(request_id)
    if user_id:
        user_id_ctx.set(user_id)


def reset_request_context() -> None:
    request_id_ctx.set("-")
    user_id_ctx.set("-")


logger = get_logger()
