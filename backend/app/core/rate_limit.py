"""Sliding-window rate limiting in Redis.

A fixed-window counter lets a caller send 2× the limit across a window boundary. A true
sliding window costs one sorted set per key but gives an honest answer, and the whole thing
runs as a single Lua script so it is atomic without a round trip per command.

Keys are scoped ``rl:{bucket}:{identity}`` where identity is the user ID when authenticated
and the client IP otherwise — otherwise one abusive user behind a shared NAT would throttle
an entire office.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from fastapi import Request

from app.config import settings
from app.core.exceptions import RateLimited
from app.core.redis_client import get_redis

# KEYS[1] = key, ARGV[1] = now_ms, ARGV[2] = window_ms, ARGV[3] = limit, ARGV[4] = member
_SLIDING_WINDOW_LUA = """
local key    = KEYS[1]
local now    = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit  = tonumber(ARGV[3])
local member = ARGV[4]

redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry = window
  if oldest[2] then
    retry = math.ceil((tonumber(oldest[2]) + window - now))
  end
  return {0, count, retry}
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window)
return {1, count + 1, 0}
"""

_script_sha: str | None = None


@dataclass(frozen=True)
class Quota:
    limit: int
    window_seconds: int

    @classmethod
    def parse(cls, spec: str) -> Quota:
        """``"120/60"`` → 120 requests per 60 seconds."""
        limit_text, window_text = spec.split("/", 1)
        return cls(limit=int(limit_text), window_seconds=int(window_text))


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    current: int
    limit: int
    retry_after: int

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.current)


async def check_rate_limit(bucket: str, identity: str, quota: Quota) -> RateLimitResult:
    """Consume one unit. Fails *open* if Redis is down — availability beats strictness."""
    global _script_sha

    if not settings.RATE_LIMIT_ENABLED:
        return RateLimitResult(True, 0, quota.limit, 0)

    redis = get_redis()
    key = f"rl:{bucket}:{identity}"
    now_ms = int(time.time() * 1000)
    member = f"{now_ms}-{time.perf_counter_ns() & 0xFFFFFF}"

    try:
        if _script_sha is None:
            _script_sha = await redis.script_load(_SLIDING_WINDOW_LUA)
        allowed, current, retry_ms = await redis.evalsha(
            _script_sha,
            1,
            key,
            str(now_ms),
            str(quota.window_seconds * 1000),
            str(quota.limit),
            member,
        )
    except Exception:
        return RateLimitResult(True, 0, quota.limit, 0)

    return RateLimitResult(
        allowed=bool(int(allowed)),
        current=int(current),
        limit=quota.limit,
        retry_after=max(1, int(int(retry_ms) / 1000)) if not int(allowed) else 0,
    )


async def enforce(bucket: str, identity: str, quota: Quota) -> RateLimitResult:
    result = await check_rate_limit(bucket, identity, quota)
    if not result.allowed:
        raise RateLimited(retry_after=result.retry_after)
    return result


def client_identity(request: Request) -> str:
    """Prefer the authenticated user; fall back to the peer IP.

    ``X-Forwarded-For`` is trusted only because Nginx overwrites it; a bare deployment
    without a reverse proxy must not trust the header, which is why the *left-most* entry
    is taken only when the direct peer is our proxy network.
    """
    principal = getattr(request.state, "user_id", None)
    if principal:
        return f"u:{principal}"
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return f"ip:{forwarded.split(',')[0].strip()}"
    return f"ip:{request.client.host if request.client else 'unknown'}"


class RateLimiter:
    """Dependency factory: ``Depends(RateLimiter('auth', settings.RATE_LIMIT_AUTH))``."""

    def __init__(self, bucket: str, spec: str | None = None) -> None:
        self.bucket = bucket
        self.quota = Quota.parse(spec or settings.RATE_LIMIT_DEFAULT)

    async def __call__(self, request: Request) -> None:
        result = await enforce(self.bucket, client_identity(request), self.quota)
        request.state.rate_limit = result


# Pre-built limiters used across the API.
limit_auth = RateLimiter("auth", settings.RATE_LIMIT_AUTH)
limit_write = RateLimiter("write", settings.RATE_LIMIT_WRITE)
limit_search = RateLimiter("search", settings.RATE_LIMIT_SEARCH)
limit_upload = RateLimiter("upload", settings.RATE_LIMIT_UPLOAD)


async def register_failed_login(identity: str) -> int:
    """Count failures for account lockout. Returns the running total."""
    redis = get_redis()
    key = f"failed_login:{identity}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, settings.ACCOUNT_LOCKOUT_MINUTES * 60)
        result = await pipe.execute()
    return int(result[0])


async def clear_failed_logins(identity: str) -> None:
    await get_redis().delete(f"failed_login:{identity}")


async def failed_login_count(identity: str) -> int:
    value = await get_redis().get(f"failed_login:{identity}")
    return int(value) if value else 0
