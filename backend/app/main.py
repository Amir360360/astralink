"""AstraSocial application entry point.

Boot sequence, in order:

1. Configure structured logging so nothing before this point is invisible.
2. Optional observability wiring (Sentry, OpenTelemetry) — both no-ops when unconfigured.
3. Verify PostgreSQL and Redis, ensure the object-storage bucket, configure search indexes.
4. Start the Redis → WebSocket bridge.

Shutdown reverses it, closing sockets first so clients reconnect to a healthy pod immediately
rather than waiting for a heartbeat timeout.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.v1 import api_router
from app.config import settings
from app.core.exceptions import AstraError
from app.core.logging import configure_logging, get_logger
from app.core.middleware import (
    CSRFMiddleware,
    MetricsMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from app.core.redis_client import close_redis, redis_healthy
from app.db.session import database_healthy, dispose_engines
from app.schemas.common import ErrorResponse, HealthReport
from app.ws.connection_manager import manager
from app.ws.redis_bridge import bridge
from app.ws.router import router as ws_router

configure_logging()
logger = get_logger("main")

VERSION = "1.0.0"

DESCRIPTION = """
**AstraSocial** — an Instagram + Telegram hybrid social network.

A media graph (posts, carousels, reels, stories, explore) fused with realtime messaging
(direct chats, groups, channels, forum topics, bots, calls).

### Conventions

* **Auth** — `Authorization: Bearer <access_token>`. Access tokens last 15 minutes; rotate with
  `POST /auth/refresh`. Refresh tokens rotate on every use and reuse revokes the whole family.
* **Pagination** — every list endpoint is keyset-paginated. Pass the `next_cursor` you received
  back as `?cursor=`. There is no `page` or `offset` parameter by design.
* **Errors** — a uniform envelope: `{"error": {"code": "...", "message": "...", "detail": {...}}}`.
  Branch on `code`, not on the prose.
* **Realtime** — one WebSocket at `/ws?token=...` multiplexes every chat, presence stream and
  notification. See `docs/API.md` for the frame protocol.
"""

TAGS_METADATA = [
    {"name": "auth", "description": "Registration, sign-in, 2FA and device sessions"},
    {"name": "users", "description": "Profiles, privacy, follow graph, blocks and mutes"},
    {"name": "media", "description": "Presigned direct uploads and processing status"},
    {"name": "posts", "description": "Posts, carousels, reels, comments, likes and saves"},
    {"name": "feed", "description": "Ranked home feed, explore, search and stories"},
    {"name": "chats", "description": "Direct chats, groups, channels, topics and messages"},
    {"name": "notifications", "description": "Notification centre, preferences and Web Push"},
    {"name": "calls", "description": "Audio and video call signalling"},
    {"name": "moderation", "description": "Reports and appeals"},
    {"name": "admin", "description": "Moderation queue, metrics, feature flags, audit log"},
    {"name": "payments", "description": "Subscriptions, tips and provider webhooks"},
    {"name": "bots", "description": "Bot registry and the bot API"},
    {"name": "insights", "description": "Creator analytics"},
    {"name": "system", "description": "Health, readiness and metrics"},
]


def _configure_observability() -> None:
    """Wire Sentry and OpenTelemetry when configured; silently skip otherwise."""
    if settings.SENTRY_DSN:
        try:
            import sentry_sdk

            sentry_sdk.init(
                dsn=settings.SENTRY_DSN,
                environment=settings.ENVIRONMENT,
                traces_sample_rate=settings.TRACE_SAMPLE_RATE,
                release=VERSION,
                # Never ship request bodies: they contain passwords and private messages.
                send_default_pii=False,
            )
            logger.info("observability.sentry_enabled")
        except ImportError:
            logger.warning("observability.sentry_missing")

    if settings.OTEL_ENABLED and settings.OTEL_EXPORTER_OTLP_ENDPOINT:
        try:
            from opentelemetry import trace
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            provider = TracerProvider(
                resource=Resource.create(
                    {"service.name": "astrasocial-api", "service.version": VERSION}
                )
            )
            provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.OTEL_EXPORTER_OTLP_ENDPOINT))
            )
            trace.set_tracer_provider(provider)
            logger.info("observability.otel_enabled")
        except ImportError:
            logger.warning("observability.otel_missing")


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    logger.info(
        "startup.begin", environment=settings.ENVIRONMENT, version=VERSION, debug=settings.DEBUG
    )
    _configure_observability()

    db_ok = await database_healthy()
    redis_ok = await redis_healthy()
    if not db_ok:
        # A missing database is fatal — every endpoint would fail anyway, and failing loudly at
        # boot is far easier to diagnose than 500s under traffic.
        logger.error("startup.database_unavailable")
        raise RuntimeError("PostgreSQL is unreachable — check DATABASE_URL")
    if not redis_ok:
        # Redis is degraded-mode tolerable: caches miss, rate limiting fails open, realtime is
        # local-only. Warn, do not refuse to boot.
        logger.warning("startup.redis_unavailable_degraded")

    try:
        from app.services.storage import ensure_bucket

        await ensure_bucket()
    except Exception as exc:
        logger.warning("startup.storage_unavailable", error=str(exc))

    if settings.SEARCH_ENABLED:
        try:
            from app.services.search_indexer import ensure_indexes

            await ensure_indexes()
        except Exception as exc:
            logger.warning("startup.search_unavailable", error=str(exc))

    await bridge.start()
    logger.info("startup.complete")

    try:
        yield
    finally:
        logger.info("shutdown.begin")
        await manager.close_all()
        await bridge.stop()
        await close_redis()
        await dispose_engines()
        logger.info("shutdown.complete")


app = FastAPI(
    title=settings.APP_NAME,
    version=VERSION,
    description=DESCRIPTION,
    openapi_tags=TAGS_METADATA,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    swagger_ui_parameters={"persistAuthorization": True, "displayRequestDuration": True},
    responses={
        400: {"model": ErrorResponse, "description": "Bad request"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Forbidden"},
        404: {"model": ErrorResponse, "description": "Not found"},
        422: {"model": ErrorResponse, "description": "Validation failed"},
        429: {"model": ErrorResponse, "description": "Rate limited"},
    },
)

# ------------------------------------------------------------------ middleware
# Registered in reverse execution order: the *last* added runs first.
if settings.METRICS_ENABLED:
    app.add_middleware(MetricsMiddleware)
app.add_middleware(CSRFMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Request-ID",
        "X-CSRF-Token",
        "X-Chunk-Index",
    ],
    expose_headers=["X-Request-ID", "Retry-After", "Server-Timing"],
    max_age=600,
)
if settings.TRUSTED_HOSTS != ["*"]:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.TRUSTED_HOSTS)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestContextMiddleware)


# ------------------------------------------------------------------ error handling
@app.exception_handler(AstraError)
async def handle_astra_error(request: Request, exc: AstraError) -> JSONResponse:
    """Domain errors become the uniform envelope with their machine-readable code."""
    if exc.status_code >= 500:
        logger.error("app.error", code=exc.code, message=exc.message, path=request.url.path)
    return JSONResponse(status_code=exc.status_code, content=exc.to_payload(), headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Reshape Pydantic's errors into the same envelope, with field paths clients can use."""
    fields: dict[str, str] = {}
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"] if part not in ("body", "query"))
        fields[location or "body"] = error["msg"]
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "validation_failed",
                "message": "Some fields are invalid",
                "detail": {"fields": fields},
            }
        },
    )


@app.exception_handler(StarletteHTTPException)
async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    codes = {401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed"}
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": codes.get(exc.status_code, "http_error"),
                "message": str(exc.detail),
            }
        },
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(Exception)
async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    """Last resort. Never leak an internal message or a stack trace to the client."""
    logger.exception("app.unhandled", path=request.url.path, method=request.method)
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "internal_error",
                "message": "Something went wrong on our side",
                "detail": {"request_id": getattr(request.state, "request_id", "-")},
            }
        },
    )


# ------------------------------------------------------------------ routes
app.include_router(api_router, prefix=settings.API_V1_PREFIX)
app.include_router(ws_router)


@app.get("/healthz", tags=["system"], summary="Liveness probe")
async def healthz() -> dict[str, str]:
    """Cheap liveness check: the process is up and can serve a request.

    Deliberately touches no dependency — a liveness probe that fails because Redis is slow will
    have Kubernetes restart a perfectly healthy process.
    """
    return {"status": "ok", "version": VERSION}


@app.get("/readyz", tags=["system"], response_model=HealthReport, summary="Readiness probe")
async def readyz() -> HealthReport:
    """Readiness: are the dependencies this pod needs actually reachable?

    PostgreSQL is required. Redis, search and object storage are *degraded* rather than fatal:
    the app still serves reads and writes without them, just slower and without search.
    """
    from app.services.search_indexer import engine_available
    from app.services.storage import storage_healthy

    checks = {
        "database": await database_healthy(),
        "redis": await redis_healthy(),
        "storage": await storage_healthy(),
        "search": await engine_available() if settings.SEARCH_ENABLED else True,
    }
    degraded = [name for name, ok in checks.items() if not ok and name != "database"]
    status = "ok" if all(checks.values()) else ("degraded" if checks["database"] else "unhealthy")
    return HealthReport(status=status, version=VERSION, checks=checks, degraded=degraded)


@app.get("/metrics", tags=["system"], summary="Prometheus metrics", include_in_schema=False)
async def metrics() -> PlainTextResponse:
    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

    from app.ws.connection_manager import manager as ws_manager

    body = generate_latest()
    stats = ws_manager.stats()
    extra = "\n".join(f"astra_ws_{key} {value}" for key, value in stats.items())
    return PlainTextResponse(
        content=body.decode() + "\n" + extra + "\n", media_type=CONTENT_TYPE_LATEST
    )


@app.get("/", tags=["system"], summary="Service banner", include_in_schema=False)
async def root() -> dict[str, str]:
    return {
        "name": settings.APP_NAME,
        "version": VERSION,
        "docs": "/docs",
        "websocket": "/ws",
    }
