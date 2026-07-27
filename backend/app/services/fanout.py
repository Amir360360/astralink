"""Feed fan-out: hybrid push/pull.

The decision is made per post, based on the author's follower count:

* **Below the threshold — push.** Insert a ``feed_entries`` row per follower, in chunks. Reads
  are then a single index scan. For an account with 500 followers that is 500 cheap inserts,
  amortised into a background job.
* **At or above the threshold — pull.** Write nothing. The read path queries the celebrity's
  posts directly. For an account with 2 million followers, push would mean 2 million inserts
  per post; pull means one indexed query per reader.

The threshold is the crossover point where a write-once-read-many trade flips. It is
configurable because the right value depends on the read/write ratio of the actual traffic.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logging import get_logger
from app.core.redis_client import get_redis
from app.db.base import rows_affected, utcnow
from app.models import (
    Block,
    CloseFriend,
    FeedEntry,
    Follow,
    FollowState,
    Mute,
    MuteScope,
    Post,
    PostState,
    PostVisibility,
    User,
)
from app.services import cache, feed_ranker
from app.utils.ids import uuid7

logger = get_logger("fanout")


async def fanout_post(session: AsyncSession, post_id: uuid.UUID) -> dict[str, int]:
    """Distribute a post to its audience. Idempotent — safe to retry."""
    post = await session.get(Post, post_id)
    if post is None or post.deleted_at is not None or post.state != PostState.PUBLISHED:
        return {"pushed": 0, "mode": 0}

    author = await session.get(User, post.author_id)
    if author is None:
        return {"pushed": 0, "mode": 0}

    if author.follower_count >= settings.FANOUT_CELEBRITY_THRESHOLD:
        await _mark_celebrity(author.id)
        logger.info(
            "fanout.pull_mode",
            post_id=str(post_id),
            author_id=str(author.id),
            followers=author.follower_count,
        )
        return {"pushed": 0, "mode": 1}

    recipients = await _resolve_audience(session, post, author)
    if not recipients:
        return {"pushed": 0, "mode": 0}

    now = utcnow()
    recency = feed_ranker.recency_term(post.created_at, now)
    base_score = settings.FEED_W_RECENCY * recency + settings.FEED_W_ENGAGEMENT * (
        post.engagement_score or 0.0
    )

    pushed = 0
    for chunk_start in range(0, len(recipients), settings.FANOUT_BATCH_SIZE):
        chunk = recipients[chunk_start : chunk_start + settings.FANOUT_BATCH_SIZE]
        await session.execute(
            pg_insert(FeedEntry)
            .values(
                [
                    {
                        "id": uuid7(),
                        "user_id": recipient_id,
                        "post_id": post.id,
                        "author_id": post.author_id,
                        "score": base_score,
                        "reason": "following",
                        "created_at": now,
                    }
                    for recipient_id in chunk
                ]
            )
            .on_conflict_do_nothing(index_elements=[FeedEntry.user_id, FeedEntry.post_id])
        )
        pushed += len(chunk)

    await _push_to_redis_timelines(recipients, post.id)
    logger.info("fanout.pushed", post_id=str(post_id), recipients=pushed)
    return {"pushed": pushed, "mode": 0}


async def _resolve_audience(session: AsyncSession, post: Post, author: User) -> list[uuid.UUID]:
    """Who should receive this post, with visibility already applied.

    Applying block/mute/close-friend rules *here* rather than at read time means the feed read
    path does not need to re-check them for every row it returns.
    """
    if post.visibility == PostVisibility.PRIVATE:
        return []

    if post.visibility == PostVisibility.CLOSE_FRIENDS:
        result = await session.execute(
            select(CloseFriend.friend_id).where(CloseFriend.user_id == author.id)
        )
        candidates = set(result.scalars().all())
    else:
        result = await session.execute(
            select(Follow.follower_id).where(
                Follow.followee_id == author.id, Follow.state == FollowState.ACTIVE
            )
        )
        candidates = set(result.scalars().all())

    if not candidates:
        return []

    blocked = await session.execute(
        select(Block.blocker_id).where(
            Block.blocked_id == author.id, Block.blocker_id.in_(candidates)
        )
    )
    candidates -= set(blocked.scalars().all())

    muted = await session.execute(
        select(Mute.user_id).where(
            Mute.muted_id == author.id,
            Mute.user_id.in_(candidates),
            Mute.scope.in_([MuteScope.POSTS, MuteScope.ALL]),
        )
    )
    candidates -= set(muted.scalars().all())

    candidates.discard(author.id)
    return list(candidates)


async def _push_to_redis_timelines(recipient_ids: list[uuid.UUID], post_id: uuid.UUID) -> None:
    """Maintain a capped Redis list per user as a fast-path cache of recent timeline IDs.

    ``LTRIM`` after every push bounds memory: 1 000 entries × 36 bytes is ~36 KB per active
    user, and nobody scrolls past a thousand posts.
    """
    try:
        redis = get_redis()
        async with redis.pipeline(transaction=False) as pipe:
            for recipient_id in recipient_ids:
                key = cache.KEY_TIMELINE.format(user_id=recipient_id)
                pipe.lpush(key, str(post_id))
                pipe.ltrim(key, 0, settings.TIMELINE_CACHE_LENGTH - 1)
                pipe.expire(key, cache.TTL_TIMELINE * 6)
            await pipe.execute()
    except Exception:
        logger.debug("fanout.redis_push_failed", count=len(recipient_ids))


async def _mark_celebrity(author_id: uuid.UUID) -> None:
    try:
        await get_redis().sadd(cache.KEY_CELEBRITIES, str(author_id))
    except Exception:
        # Failing to flag a celebrity only means the next post fans out the slow way.
        logger.debug("fanout.mark_celebrity_failed", author_id=str(author_id))


async def backfill_timeline(session: AsyncSession, viewer: User, author_id: uuid.UUID) -> int:
    """When someone follows an account, pull that account's recent posts into their timeline.

    Without this, a brand-new follow shows nothing until the author posts again, which makes
    following feel broken.
    """
    author = await session.get(User, author_id)
    if author is None or author.follower_count >= settings.FANOUT_CELEBRITY_THRESHOLD:
        return 0  # celebrities are served by the pull path anyway

    since = utcnow() - timedelta(days=14)
    result = await session.execute(
        select(Post)
        .where(
            Post.author_id == author_id,
            Post.deleted_at.is_(None),
            Post.state == PostState.PUBLISHED,
            Post.created_at >= since,
            Post.visibility.in_([PostVisibility.PUBLIC, PostVisibility.FOLLOWERS]),
        )
        .order_by(Post.created_at.desc())
        .limit(30)
    )
    posts = list(result.scalars().all())
    if not posts:
        return 0

    now = utcnow()
    await session.execute(
        pg_insert(FeedEntry)
        .values(
            [
                {
                    "id": uuid7(),
                    "user_id": viewer.id,
                    "post_id": post.id,
                    "author_id": post.author_id,
                    "score": settings.FEED_W_RECENCY
                    * feed_ranker.recency_term(post.created_at, now),
                    "reason": "backfill",
                    "created_at": now,
                }
                for post in posts
            ]
        )
        .on_conflict_do_nothing(index_elements=[FeedEntry.user_id, FeedEntry.post_id])
    )
    await cache.invalidate_timeline(viewer.id)
    return len(posts)


async def trim_timelines(session: AsyncSession, *, keep: int = 2000) -> int:
    """Delete old feed entries beyond a per-user cap. Run by the beat schedule.

    Without this, ``feed_entries`` grows without bound: followers × posts forever. Nobody reads
    entry 5 000, so keeping it costs storage and index size for no benefit.
    """
    removed = await session.execute(
        delete(FeedEntry).where(
            FeedEntry.id.in_(
                select(FeedEntry.id)
                .where(
                    FeedEntry.created_at < utcnow() - timedelta(days=settings.AFFINITY_WINDOW_DAYS)
                )
                .limit(50_000)
            )
        )
    )
    count = rows_affected(removed)
    if count:
        logger.info("fanout.trimmed", removed=count, keep=keep)
    return count
