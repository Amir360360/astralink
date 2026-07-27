"""Redis connection management.

Three logical clients, each with its own pool:

* ``get_redis()`` — general purpose: presence, locks, counters, rate limits.
* ``get_cache()`` — the cache database, so a ``FLUSHDB`` of caches cannot wipe presence.
* ``get_pubsub_redis()`` — a dedicated connection for the WebSocket bridge, because a
  connection in subscribe mode cannot serve normal commands.

Pools are created lazily and closed on shutdown. ``decode_responses=True`` keeps call sites
free of ``.decode()`` noise; the pub/sub client keeps bytes so it can carry compact frames.
"""

from __future__ import annotations

from typing import Any

from redis.asyncio import ConnectionPool, Redis

from app.config import settings

_pools: dict[str, ConnectionPool] = {}
_clients: dict[str, Redis] = {}


def _client(name: str, url: str, *, decode: bool = True) -> Redis:
    if name not in _clients:
        _pools[name] = ConnectionPool.from_url(
            url,
            decode_responses=decode,
            max_connections=64,
            health_check_interval=30,
            socket_keepalive=True,
            socket_connect_timeout=5,
        )
        _clients[name] = Redis(connection_pool=_pools[name])
    return _clients[name]


def get_redis() -> Redis:
    return _client("default", str(settings.REDIS_URL))


def get_cache() -> Redis:
    return _client("cache", settings.cache_redis_url)


def get_pubsub_redis() -> Redis:
    return _client("pubsub", str(settings.REDIS_URL), decode=False)


async def close_redis() -> None:
    for client in _clients.values():
        await client.aclose()
    for pool in _pools.values():
        await pool.disconnect(inuse_connections=True)
    _clients.clear()
    _pools.clear()


async def redis_healthy() -> bool:
    try:
        return bool(await get_redis().ping())
    except Exception:
        return False


# ---------------------------------------------------------------- primitives
class RedisLock:
    """Minimal single-node lock for "only one worker should do this" tasks.

    Deliberately not Redlock: for counter reconciliation and fan-out dedupe a single-node
    lock with a TTL is the right amount of machinery, and the tasks are idempotent anyway.
    """

    def __init__(self, key: str, *, ttl_seconds: int = 30) -> None:
        self.key = f"lock:{key}"
        self.ttl = ttl_seconds
        self._token = ""

    async def __aenter__(self) -> bool:
        import secrets

        self._token = secrets.token_urlsafe(16)
        acquired = await get_redis().set(self.key, self._token, nx=True, ex=self.ttl)
        return bool(acquired)

    async def __aexit__(self, *_exc: Any) -> None:
        redis = get_redis()
        # Compare-and-delete so we never release someone else's lock after a TTL lapse.
        current = await redis.get(self.key)
        if current == self._token:
            await redis.delete(self.key)


async def incr_with_expiry(key: str, ttl_seconds: int, amount: int = 1) -> int:
    """Atomic increment that sets the TTL only on first write."""
    redis = get_redis()
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incrby(key, amount)
        pipe.expire(key, ttl_seconds, nx=True)
        result = await pipe.execute()
    return int(result[0])


async def hll_add(key: str, *values: str, ttl_seconds: int | None = None) -> int:
    """HyperLogLog unique counting — 12 KB for billions of distinct view IDs."""
    redis = get_redis()
    async with redis.pipeline(transaction=True) as pipe:
        pipe.pfadd(key, *values)
        if ttl_seconds:
            pipe.expire(key, ttl_seconds)
        result = await pipe.execute()
    return int(result[0])


async def hll_count(key: str) -> int:
    return int(await get_redis().pfcount(key))
