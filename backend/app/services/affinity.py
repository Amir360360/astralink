"""Affinity: how strongly a viewer is connected to another account.

This is the single most important personalisation signal in the feed. Two people who both
follow 200 accounts do not care equally about all 200; affinity captures the difference.

The model is a decayed sum of weighted interactions:

```
affinity(A → B) = Σ  weight(signal) · exp(-age_days / HALF_LIFE)
```

Rather than recompute the decayed sum on every read, we store the score and apply decay lazily
when it is next touched. A DM is worth more than a like because it is a far stronger signal of
who matters to you.

Redis holds the hot per-viewer sorted set; PostgreSQL holds the durable copy, so a cache flush
costs latency rather than personalisation quality.
"""

from __future__ import annotations

import math
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logging import get_logger
from app.core.redis_client import get_redis
from app.db.base import utcnow
from app.models import AffinityEdge
from app.services import cache
from app.utils.ids import uuid7

logger = get_logger("affinity")

SIGNAL_WEIGHTS: dict[str, float] = {
    "profile_visit": 0.5,
    "story_view": 0.8,
    "like": 1.0,
    "save": 1.5,
    "comment": 2.0,
    "share": 2.5,
    "story_reply": 3.0,
    "dm": 4.0,
    "call": 5.0,
}

HALF_LIFE_DAYS = 14.0
MAX_SCORE = 100.0


def decay_factor(age: timedelta) -> float:
    return math.exp(-max(0.0, age.total_seconds() / 86400.0) / HALF_LIFE_DAYS)


async def record(
    session: AsyncSession,
    viewer_id: uuid.UUID,
    target_id: uuid.UUID,
    *,
    signal: str,
    weight: float | None = None,
) -> None:
    """Register an interaction. Cheap, upsert-based, and safe to call on every event."""
    if viewer_id == target_id:
        return

    effective = weight if weight is not None else SIGNAL_WEIGHTS.get(signal, 1.0)
    now = utcnow()

    statement = (
        pg_insert(AffinityEdge)
        .values(
            id=uuid7(),
            user_id=viewer_id,
            target_id=target_id,
            score=effective,
            interaction_count=1,
            last_interaction_at=now,
            last_signal=signal,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[AffinityEdge.user_id, AffinityEdge.target_id],
            set_={
                # Clamp so a single obsessive interaction pattern cannot dominate the feed
                # forever.
                "score": func_least(AffinityEdge.score + effective, MAX_SCORE),
                "interaction_count": AffinityEdge.interaction_count + 1,
                "last_interaction_at": now,
                "last_signal": signal,
                "updated_at": now,
            },
        )
    )
    await session.execute(statement)

    try:
        await get_redis().zincrby(
            cache.KEY_AFFINITY.format(user_id=viewer_id), effective, str(target_id)
        )
        await get_redis().expire(
            cache.KEY_AFFINITY.format(user_id=viewer_id),
            settings.AFFINITY_WINDOW_DAYS * 86400,
        )
    except Exception:
        # Affinity is a ranking hint, never a correctness requirement: a Redis blip must
        # not fail the user's request.
        logger.debug("affinity.record_failed", viewer_id=str(viewer_id))


def func_least(left, right):
    from sqlalchemy import func

    return func.least(left, right)


async def scores_for(
    session: AsyncSession, viewer_id: uuid.UUID, target_ids: list[uuid.UUID]
) -> dict[uuid.UUID, float]:
    """Decayed affinity for a set of authors, normalised to 0..1.

    One query for the whole page — the feed ranker needs this for every candidate author, so a
    per-author lookup would be the classic N+1.
    """
    if not target_ids:
        return {}

    hot = await _from_redis(viewer_id, target_ids)
    if hot is not None:
        return hot

    result = await session.execute(
        select(AffinityEdge.target_id, AffinityEdge.score, AffinityEdge.last_interaction_at).where(
            AffinityEdge.user_id == viewer_id, AffinityEdge.target_id.in_(target_ids)
        )
    )
    now = utcnow()
    scores: dict[uuid.UUID, float] = {}
    for target_id, score, last_at in result.all():
        factor = decay_factor(now - last_at) if last_at else 0.5
        scores[target_id] = min(1.0, (score * factor) / MAX_SCORE)
    return scores


async def _from_redis(
    viewer_id: uuid.UUID, target_ids: list[uuid.UUID]
) -> dict[uuid.UUID, float] | None:
    key = cache.KEY_AFFINITY.format(user_id=viewer_id)
    try:
        redis = get_redis()
        if not await redis.exists(key):
            return None
        values = await redis.zmscore(key, [str(tid) for tid in target_ids])
    except Exception:
        return None

    scores: dict[uuid.UUID, float] = {}
    for target_id, raw in zip(target_ids, values, strict=True):
        if raw is not None:
            scores[target_id] = min(1.0, float(raw) / MAX_SCORE)
    return scores


async def top_affinity(
    session: AsyncSession, viewer_id: uuid.UUID, limit: int = 50
) -> list[uuid.UUID]:
    """The accounts a viewer interacts with most — drives close-friend suggestions and the
    ordering of the story tray."""
    result = await session.execute(
        select(AffinityEdge.target_id)
        .where(AffinityEdge.user_id == viewer_id)
        .order_by(AffinityEdge.score.desc())
        .limit(limit)
    )
    return list(result.scalars().all())
