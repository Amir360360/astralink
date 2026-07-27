"""Middleware: request context, security headers, CSRF and metrics.

Order is significant. The chain runs outermost-first on the way in and reverses on the way out:

```
RequestContext → SecurityHeaders → CSRF → Metrics → route
```

``RequestContext`` is outermost so every log line — including ones emitted by middleware closer
to the route — carries the request ID.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.config import settings
from app.core.logging import bind_request, get_logger, new_request_id, reset_request_context

logger = get_logger("http")

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assign a request ID, bind it to the logging context, and emit one access log line."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("x-request-id") or new_request_id()
        request.state.request_id = request_id
        bind_request(request_id)

        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.exception(
                "http.error",
                method=request.method,
                path=request.url.path,
                duration_ms=round(duration_ms, 2),
            )
            reset_request_context()
            raise

        duration_ms = (time.perf_counter() - started) * 1000
        response.headers["x-request-id"] = request_id
        # Handy in development and for load-test correlation; harmless in production.
        response.headers["server-timing"] = f"app;dur={duration_ms:.1f}"

        # Health probes would otherwise dominate the log volume.
        if request.url.path not in ("/healthz", "/readyz", "/metrics"):
            logger.info(
                "http.request",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                duration_ms=round(duration_ms, 2),
            )
        reset_request_context()
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach the standard hardening headers to every response."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)

        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(self), microphone=(self), geolocation=(self), payment=(), usb=()",
        )
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-site")
        response.headers.setdefault("X-DNS-Prefetch-Control", "off")

        # The interactive docs need a looser CSP than the API: Swagger UI loads its assets from a
        # CDN and evaluates inline scripts.
        if not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):
            response.headers.setdefault("Content-Security-Policy", settings.CSP_POLICY)

        # HSTS only over HTTPS: sending it over plain HTTP is meaningless and can lock out a
        # local development host.
        if request.url.scheme == "https" or settings.is_production:
            response.headers.setdefault(
                "Strict-Transport-Security",
                f"max-age={settings.HSTS_MAX_AGE}; includeSubDomains; preload",
            )
        return response


# Pre-authentication endpoints. These *establish* a session, so they cannot require a CSRF token
# that only exists once a session exists. They are protected instead by SameSite=Lax on the
# cookies they set, plus rate limiting and refresh-token rotation.
CSRF_EXEMPT_SUFFIXES = (
    "/auth/register",
    "/auth/verify",
    "/auth/resend-otp",
    "/auth/login",
    "/auth/login/mfa",
    "/auth/refresh",
    "/auth/password/forgot",
    "/auth/password/reset",
    "/payments/webhook",  # signed by the provider; it has no browser session
)


class CSRFMiddleware(BaseHTTPMiddleware):
    """Double-submit CSRF protection for the cookie-authenticated flow only.

    Bearer-token requests need no CSRF defence: a browser will not attach an ``Authorization``
    header to a cross-site request by itself. Only the cookie session (used by ``legacy_ui``) is
    vulnerable, so only that is gated. Applying CSRF to token requests would break every API
    client for no security gain.

    The trigger is specifically the **access** cookie, not merely *any* cookie. An earlier version
    also triggered on ``astra_refresh``, which broke sign-in whenever a stale refresh cookie was
    still in the jar — and that cookie is path-scoped to ``/api/v1/auth`` so it cannot authenticate
    anything else in the first place.
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method in SAFE_METHODS:
            return await call_next(request)
        if request.url.path.endswith(CSRF_EXEMPT_SUFFIXES):
            return await call_next(request)

        has_bearer = request.headers.get("authorization", "").lower().startswith("bearer ")
        cookie_authenticated = "astra_access" in request.cookies

        if cookie_authenticated and not has_bearer:
            header_token = request.headers.get("x-csrf-token")
            cookie_token = request.cookies.get("astra_csrf")
            if not header_token or not cookie_token or header_token != cookie_token:
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": {
                            "code": "csrf_failed",
                            "message": "CSRF token missing or mismatched",
                        }
                    },
                )
        return await call_next(request)


class MetricsMiddleware(BaseHTTPMiddleware):
    """Prometheus counters and latency histogram.

    Labels use the *route template* (``/api/v1/posts/{post_id}``), never the raw path. Labelling
    by raw path would create an unbounded label set — one time series per post ID — which is the
    classic way to destroy a Prometheus instance.
    """

    def __init__(self, app) -> None:
        super().__init__(app)
        from prometheus_client import Counter, Gauge, Histogram

        self.requests = Counter(
            "astra_http_requests_total",
            "HTTP requests",
            ["method", "route", "status"],
        )
        self.latency = Histogram(
            "astra_http_request_duration_seconds",
            "Request latency",
            ["method", "route"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.08, 0.1, 0.2, 0.5, 1.0, 2.5, 5.0),
        )
        self.in_flight = Gauge("astra_http_requests_in_flight", "In-flight requests")

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path == "/metrics":
            return await call_next(request)

        started = time.perf_counter()
        self.in_flight.inc()
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception:
            status_code = 500
            raise
        finally:
            self.in_flight.dec()
            route = request.scope.get("route")
            template = getattr(route, "path", request.url.path)
            elapsed = time.perf_counter() - started
            self.requests.labels(request.method, template, str(status_code)).inc()
            self.latency.labels(request.method, template).observe(elapsed)
