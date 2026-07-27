"""Presence and typing indicators.

Both are ephemeral, high-write, low-value signals, so they live only in Redis with a TTL. The
key insight: an *expiring* key needs no cleanup job and self-heals when a server dies — if the
process holding a socket vanishes, its heartbeats stop and the key evaporates within 45
seconds. A database column would need a reaper, and would show ghosts until it ran.

Privacy is applied on read, not on write. We always know who is online; whether *you* may see
it depends on the target's ``presence_privacy`` and whether you follow them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.redis_client import get_redis
from app.db.base import utcnow
from app.models import PresencePrivacy, User
from app.services import visibility

PRESENCE_KEY = "presence:{user_id}"
LAST_SEEN_KEY = "last_seen:{user_id}"
TYPING_KEY = "typing:{chat_id}"


@dataclass(frozen=True)
class Presence:
    user_id: uuid.UUID
    online: bool
    state: str = "offline"
    last_seen_at: datetime | None = None


async def mark_online(user_id: uuid.UUID, state: str = "online") -> None:
    redis = get_redis()
    async with redis.pipeline(transaction=True) as pipe:
        pipe.setex(PRESENCE_KEY.format(user_id=user_id), settings.PRESENCE_TTL_SECONDS, state)
        pipe.set(LAST_SEEN_KEY.format(user_id=user_id), utcnow().isoformat())
        await pipe.execute()


async def heartbeat(user_id: uuid.UUID) -> None:
    """Refresh the TTL. Cheaper than a full SET because the value is unchanged."""
    redis = get_redis()
    await redis.expire(PRESENCE_KEY.format(user_id=user_id), settings.PRESENCE_TTL_SECONDS)


async def mark_offline(user_id: uuid.UUID) -> None:
    redis = get_redis()
    async with redis.pipeline(transaction=True) as pipe:
        pipe.delete(PRESENCE_KEY.format(user_id=user_id))
        pipe.set(LAST_SEEN_KEY.format(user_id=user_id), utcnow().isoformat())
        await pipe.execute()


async def get_presence(user_id: uuid.UUID) -> Presence:
    redis = get_redis()
    try:
        async with redis.pipeline(transaction=False) as pipe:
            pipe.get(PRESENCE_KEY.format(user_id=user_id))
            pipe.get(LAST_SEEN_KEY.format(user_id=user_id))
            state, last_seen = await pipe.execute()
    except Exception:
        return Presence(user_id=user_id, online=False)

    parsed_last_seen: datetime | None = None
    if last_seen:
        try:
            parsed_last_seen = datetime.fromisoformat(last_seen)
        except ValueError:
            parsed_last_seen = None
    return Presence(
        user_id=user_id,
        online=bool(state),
        state=state or "offline",
        last_seen_at=parsed_last_seen,
    )


async def get_presence_bulk(user_ids: list[uuid.UUID]) -> dict[uuid.UUID, Presence]:
    """One pipeline for a whole page of users — the chat list needs 30 of these at once."""
    if not user_ids:
        return {}
    redis = get_redis()
    try:
        async with redis.pipeline(transaction=False) as pipe:
            for user_id in user_ids:
                pipe.get(PRESENCE_KEY.format(user_id=user_id))
            for user_id in user_ids:
                pipe.get(LAST_SEEN_KEY.format(user_id=user_id))
            results = await pipe.execute()
    except Exception:
        return {uid: Presence(user_id=uid, online=False) for uid in user_ids}

    half = len(user_ids)
    presences: dict[uuid.UUID, Presence] = {}
    for index, user_id in enumerate(user_ids):
        state = results[index]
        raw_last_seen = results[half + index]
        last_seen: datetime | None = None
        if raw_last_seen:
            try:
                last_seen = datetime.fromisoformat(raw_last_seen)
            except ValueError:
                last_seen = None
        presences[user_id] = Presence(
            user_id=user_id,
            online=bool(state),
            state=state or "offline",
            last_seen_at=last_seen,
        )
    return presences


async def visible_presence(
    session: AsyncSession, viewer: User | None, target: User
) -> tuple[bool, datetime | None]:
    """Apply the target's privacy setting. Returns ``(online, last_seen_at)``.

    A user who hides presence still *has* presence — we simply refuse to report it, and we
    report it as offline rather than as unknown, because a tri-state leaks the setting itself.
    """
    if viewer is not None and viewer.id == target.id:
        presence = await get_presence(target.id)
        return presence.online, presence.last_seen_at

    if target.presence_privacy == PresencePrivacy.NOBODY:
        return False, None
    if target.presence_privacy == PresencePrivacy.FOLLOWERS:
        if viewer is None:
            return False, None
        if not await visibility.has_active_follow(session, target.id, viewer.id):
            return False, None

    presence = await get_presence(target.id)
    return presence.online, presence.last_seen_at


# --------------------------------------------------------------------- typing
async def set_typing(chat_id: uuid.UUID, user_id: uuid.UUID, kind: str = "text") -> None:
    """Typing lives in a hash per chat with a short TTL on the whole hash.

    A per-member TTL is impossible in Redis, so each entry stores its own expiry timestamp and
    ``get_typing`` filters stale ones. The hash TTL is the backstop.
    """
    redis = get_redis()
    key = TYPING_KEY.format(chat_id=chat_id)
    expiry = utcnow().timestamp() + settings.TYPING_TTL_SECONDS
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(key, str(user_id), f"{kind}:{expiry}")
        pipe.expire(key, settings.TYPING_TTL_SECONDS * 3)
        await pipe.execute()


async def clear_typing(chat_id: uuid.UUID, user_id: uuid.UUID) -> None:
    await get_redis().hdel(TYPING_KEY.format(chat_id=chat_id), str(user_id))


async def get_typing(chat_id: uuid.UUID) -> dict[uuid.UUID, str]:
    try:
        # The pool is built with ``decode_responses=True``, so these really are ``str``;
        # redis-py's stubs are deliberately conservative about it.
        entries = cast(
            "dict[str, str]", await get_redis().hgetall(TYPING_KEY.format(chat_id=chat_id))
        )
    except Exception:
        return {}

    now = utcnow().timestamp()
    active: dict[uuid.UUID, str] = {}
    stale: list[str] = []
    for raw_user_id, value in entries.items():
        kind, _, expiry_text = value.rpartition(":")
        try:
            expiry = float(expiry_text)
        except ValueError:
            stale.append(raw_user_id)
            continue
        if expiry > now:
            active[uuid.UUID(raw_user_id)] = kind or "text"
        else:
            stale.append(raw_user_id)

    if stale:
        await get_redis().hdel(TYPING_KEY.format(chat_id=chat_id), *stale)
    return active


async def online_count() -> int:
    """Approximate concurrent users, for the admin dashboard."""
    redis = get_redis()
    total = 0
    try:
        async for _ in redis.scan_iter(match="presence:*", count=1000):
            total += 1
    except Exception:
        return 0
    return total
