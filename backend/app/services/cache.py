"""Caching layer with an explicit invalidation contract.

Every cached value declares its key shape and who invalidates it. The rules:

* **TTLs carry jitter.** A thousand keys created in the same second must not expire in the
  same second, or the first request after expiry becomes a thundering herd.
* **Writes invalidate, they do not update.** Deleting the key is idempotent and correct;
  writing a new value from a partially-loaded object is how stale data becomes permanent.
* **A cache miss is never an error.** Every helper degrades to the database on Redis failure.

The full key inventory lives in ``docs/PERFORMANCE.md``.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import orjson

from app.core.logging import get_logger
from app.core.redis_client import get_cache

logger = get_logger("cache")
T = TypeVar("T")

# --------------------------------------------------------------------- key shapes
KEY_USER_PROFILE = "user:profile:{user_id}"
KEY_USER_BY_NAME = "user:name:{username}"
KEY_POST = "post:{post_id}"
KEY_POST_COUNTERS = "post:counters:{post_id}"
KEY_TIMELINE = "timeline:{user_id}"
KEY_FEED_PAGE = "feed:page:{user_id}:{cursor}"
KEY_STORY_TRAY = "story:tray:{user_id}"
KEY_CHAT_LIST = "chat:list:{user_id}"
KEY_UNREAD_TOTAL = "unread:total:{user_id}"
KEY_TRENDING = "explore:trending"
KEY_SUGGESTED = "explore:suggested:{user_id}"
KEY_AFFINITY = "affinity:{user_id}"
KEY_SEEN = "seen:{user_id}"
KEY_FOLLOWER_IDS = "followers:{user_id}"
KEY_CELEBRITIES = "celebrity:authors"
KEY_POST_VIEWS_HLL = "views:post:{post_id}"
KEY_STORY_VIEWS_HLL = "views:story:{story_id}"

TTL_SHORT = 30
TTL_PROFILE = 300
TTL_POST = 120
TTL_TIMELINE = 600
TTL_TRAY = 60
TTL_TRENDING = 300
TTL_SUGGESTED = 1800


def jittered(ttl: int, spread: float = 0.2) -> int:
    """±20 % jitter, so keys created together do not expire together."""
    delta = int(ttl * spread)
    return max(1, ttl + random.randint(-delta, delta))  # noqa: S311 — jitter, not crypto


async def get_json(key: str) -> Any | None:
    try:
        raw = await get_cache().get(key)
    except Exception:
        return None
    if raw is None:
        return None
    try:
        return orjson.loads(raw)
    except orjson.JSONDecodeError:
        await delete(key)
        return None


async def set_json(key: str, value: Any, ttl: int) -> None:
    try:
        await get_cache().set(key, orjson.dumps(value), ex=jittered(ttl))
    except Exception:
        logger.debug("cache.set_failed", key=key)


async def delete(*keys: str) -> None:
    if not keys:
        return
    try:
        await get_cache().delete(*keys)
    except Exception:
        logger.debug("cache.delete_failed", keys=keys)


async def delete_pattern(pattern: str) -> int:
    """SCAN-based deletion. Never ``KEYS`` — that blocks Redis for the whole scan."""
    cache = get_cache()
    removed = 0
    try:
        async for key in cache.scan_iter(match=pattern, count=500):
            await cache.delete(key)
            removed += 1
    except Exception:
        logger.debug("cache.delete_pattern_failed", pattern=pattern)
    return removed


async def cached(
    key: str,
    ttl: int,
    loader: Callable[[], Awaitable[T]],
) -> T:
    """Read-through cache. On a miss, load, store, return."""
    hit = await get_json(key)
    if hit is not None:
        return hit  # type: ignore[return-value]
    value = await loader()
    if value is not None:
        await set_json(key, value, ttl)
    return value


# --------------------------------------------------------------------- invalidation
async def invalidate_user(user_id: uuid.UUID, username: str | None = None) -> None:
    """Called by: profile update, avatar change, follow/unfollow, counter changes."""
    keys = [KEY_USER_PROFILE.format(user_id=user_id)]
    if username:
        keys.append(KEY_USER_BY_NAME.format(username=username.lower()))
    await delete(*keys)


async def invalidate_post(post_id: uuid.UUID) -> None:
    """Called by: post edit, delete, like/unlike, comment, save."""
    await delete(KEY_POST.format(post_id=post_id), KEY_POST_COUNTERS.format(post_id=post_id))


async def invalidate_timeline(user_id: uuid.UUID) -> None:
    """Called by: fan-out, unfollow, block, mute."""
    await delete(KEY_TIMELINE.format(user_id=user_id))
    await delete_pattern(KEY_FEED_PAGE.format(user_id=user_id, cursor="*"))


async def invalidate_chat_list(*user_ids: uuid.UUID) -> None:
    """Called by: new message, read receipt, chat settings change."""
    await delete(*[KEY_CHAT_LIST.format(user_id=uid) for uid in user_ids])
    await delete(*[KEY_UNREAD_TOTAL.format(user_id=uid) for uid in user_ids])


async def invalidate_story_tray(*user_ids: uuid.UUID) -> None:
    await delete(*[KEY_STORY_TRAY.format(user_id=uid) for uid in user_ids])


# --------------------------------------------------------------------- counters
async def bump_counter(key: str, field: str, amount: int = 1, ttl: int = 3600) -> None:
    """Write-behind counter in a Redis hash, flushed to PostgreSQL by a beat task.

    Used for high-frequency, low-stakes counters (impressions, views) where a burst of
    UPDATEs on one row would serialise behind a single lock.
    """
    try:
        cache = get_cache()
        async with cache.pipeline(transaction=True) as pipe:
            pipe.hincrby(key, field, amount)
            pipe.expire(key, ttl)
            await pipe.execute()
    except Exception:
        # Buffered counters are eventually reconciled from the source of truth by the
        # nightly recount task, so a lost increment is tolerable.
        logger.debug("cache.counter_buffer_failed", key=key, field=field)


async def drain_counters(pattern: str) -> dict[str, dict[str, int]]:
    """Read and clear pending counters. Called by the roll-up beat task.

    ``GETDEL``-style semantics via a transaction: read then delete, so concurrent increments
    during the flush are not lost — they land in a fresh hash.
    """
    cache = get_cache()
    drained: dict[str, dict[str, int]] = {}
    try:
        async for key in cache.scan_iter(match=pattern, count=200):
            async with cache.pipeline(transaction=True) as pipe:
                pipe.hgetall(key)
                pipe.delete(key)
                result = await pipe.execute()
            values = result[0] or {}
            if values:
                drained[key] = {field: int(count) for field, count in values.items()}
    except Exception:
        logger.debug("cache.drain_failed", pattern=pattern)
    return drained
