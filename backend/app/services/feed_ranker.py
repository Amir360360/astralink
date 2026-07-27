"""Feed ranking: explainable scoring over a hybrid candidate set.

The read path assembles candidates from three sources and scores them with one formula:

```
score = w_recency  · exp(-age_hours / HALF_LIFE)
      + w_affinity · affinity(viewer, author)
      + w_engage   · engagement_score        (precomputed on the post row)
      + w_type     · media_type_bonus        (folded into engagement_score)
      - w_seen     · seen_penalty
```

Two design commitments:

**Every term is returnable.** ``GET /feed?explain=true`` returns the breakdown per post. A
ranking system nobody can interrogate is a ranking system nobody can fix.

**No per-row database work.** ``engagement_score`` is a column maintained on write, affinity
arrives as one bulk lookup, and the seen set is one Redis call. Scoring twenty candidates is
then pure arithmetic in Python — microseconds, not queries.

Author diversity is enforced after scoring: at most ``FEED_MAX_PER_AUTHOR`` posts from one
account per page, so one prolific friend cannot own your morning.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.core.logging import get_logger
from app.core.pagination import PageRequest, encode_cursor
from app.core.redis_client import get_redis
from app.db.base import utcnow
from app.models import (
    FeedEntry,
    Follow,
    FollowState,
    Media,
    Post,
    PostHashtag,
    PostMedia,
    PostState,
    PostVisibility,
    SeenPost,
    User,
)
from app.schemas.content import ScoreExplanation
from app.services import affinity, cache, visibility
from app.utils.ids import uuid7

logger = get_logger("feed")


@dataclass
class ScoredPost:
    post: Post
    score: float
    explanation: ScoreExplanation


@dataclass
class FeedPage:
    items: list[ScoredPost]
    next_cursor: str | None
    has_more: bool


def _with_relations(query):
    return query.options(
        selectinload(Post.media_items).selectinload(PostMedia.media).selectinload(Media.renditions),
        selectinload(Post.hashtag_links).selectinload(PostHashtag.hashtag),
        selectinload(Post.author),
    )


def recency_term(created_at: datetime, now: datetime) -> float:
    age_hours = max(0.0, (now - created_at).total_seconds() / 3600.0)
    return math.exp(-age_hours / settings.FEED_HALF_LIFE_HOURS)


def score_post(
    post: Post,
    *,
    now: datetime,
    affinity_score: float,
    seen_count: int,
    reason: str,
) -> ScoredPost:
    recency = recency_term(post.created_at, now)
    engagement = post.engagement_score or 0.0
    seen_penalty = min(1.0, seen_count / 3.0)

    total = (
        settings.FEED_W_RECENCY * recency
        + settings.FEED_W_AFFINITY * affinity_score
        + settings.FEED_W_ENGAGEMENT * engagement
        - settings.FEED_W_SEEN_PENALTY * seen_penalty
    )

    return ScoredPost(
        post=post,
        score=round(total, 6),
        explanation=ScoreExplanation(
            total=round(total, 6),
            recency=round(settings.FEED_W_RECENCY * recency, 6),
            affinity=round(settings.FEED_W_AFFINITY * affinity_score, 6),
            engagement=round(settings.FEED_W_ENGAGEMENT * engagement, 6),
            media_type=0.0,  # folded into engagement_score at write time
            seen_penalty=round(settings.FEED_W_SEEN_PENALTY * seen_penalty, 6),
            reason=reason,
        ),
    )


# --------------------------------------------------------------------- candidates
async def _materialised_candidates(
    session: AsyncSession, viewer: User, *, limit: int, before_score: float | None
) -> list[tuple[Post, str]]:
    """Read the push-on-write timeline, index-scanning ``(user_id, score, post_id)``.

    Visibility is re-applied here even though fan-out already filtered the audience. Fan-out
    reflects the state at *publish* time; if an author later narrows a post to close-friends, or
    a viewer gets blocked, the stale materialised row must not become a leak. The semi-join is
    bounded by the timeline slice, so this is cheap insurance against a permanent privacy bug.
    """
    visible_ids = select(visibility.visible_posts_query(viewer.id).subquery().c.id)
    query = (
        _with_relations(select(Post, FeedEntry.reason))
        .join(FeedEntry, FeedEntry.post_id == Post.id)
        .where(
            FeedEntry.user_id == viewer.id,
            Post.deleted_at.is_(None),
            Post.state == PostState.PUBLISHED,
            Post.id.in_(visible_ids),
        )
        .order_by(FeedEntry.score.desc(), FeedEntry.post_id.desc())
        .limit(limit)
    )
    if before_score is not None:
        query = query.where(FeedEntry.score < before_score)
    result = await session.execute(query)
    return [(post, reason) for post, reason in result.all()]


async def _celebrity_candidates(
    session: AsyncSession, viewer: User, *, limit: int, since: datetime
) -> list[tuple[Post, str]]:
    """Pull-on-read for high-follower authors, who are excluded from fan-out.

    One indexed query over the (small) set of celebrity accounts this viewer follows.
    """
    celebrity_ids = await _followed_celebrities(session, viewer.id)
    if not celebrity_ids:
        return []

    visible_ids = select(visibility.visible_posts_query(viewer.id).subquery().c.id)
    result = await session.execute(
        _with_relations(select(Post))
        .where(
            Post.author_id.in_(celebrity_ids),
            Post.deleted_at.is_(None),
            Post.state == PostState.PUBLISHED,
            Post.created_at >= since,
            Post.visibility.in_([PostVisibility.PUBLIC, PostVisibility.FOLLOWERS]),
            Post.id.in_(visible_ids),
        )
        .order_by(Post.created_at.desc())
        .limit(limit)
    )
    return [(post, "celebrity") for post in result.scalars().all()]


async def _followed_celebrities(session: AsyncSession, viewer_id: uuid.UUID) -> list[uuid.UUID]:
    result = await session.execute(
        select(Follow.followee_id)
        .join(User, User.id == Follow.followee_id)
        .where(
            Follow.follower_id == viewer_id,
            Follow.state == FollowState.ACTIVE,
            User.follower_count >= settings.FANOUT_CELEBRITY_THRESHOLD,
        )
    )
    return list(result.scalars().all())


async def _suggested_candidates(
    session: AsyncSession, viewer: User, *, limit: int, since: datetime
) -> list[tuple[Post, str]]:
    """A small dose of discovery, capped by ``FEED_SUGGESTED_RATIO``.

    Popular public posts the viewer does *not* follow. Capped deliberately: an uncapped
    injection turns a home feed into an explore page, which is the most common way a
    "personalised" feed stops feeling personal.
    """
    if limit <= 0:
        return []

    followed = select(Follow.followee_id).where(
        Follow.follower_id == viewer.id, Follow.state == FollowState.ACTIVE
    )
    query = (
        _with_relations(visibility.visible_posts_query(viewer.id, include_muted=False))
        .where(
            Post.author_id.not_in(followed),
            Post.author_id != viewer.id,
            Post.created_at >= since,
            Post.visibility == PostVisibility.PUBLIC,
        )
        .order_by(Post.engagement_score.desc(), Post.created_at.desc())
        .limit(limit)
    )
    result = await session.execute(query)
    return [(post, "suggested") for post in result.scalars().all()]


# --------------------------------------------------------------------- seen set
async def seen_counts(viewer_id: uuid.UUID, post_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """How many times the viewer has already seen each candidate.

    Kept in a Redis hash with a rolling TTL rather than joined from PostgreSQL — this lookup
    happens on every feed request and a join would add a scan over a large table.
    """
    if not post_ids:
        return {}
    key = cache.KEY_SEEN.format(user_id=viewer_id)
    try:
        values = await get_redis().hmget(key, [str(pid) for pid in post_ids])
    except Exception:
        return {}
    return {
        pid: int(raw)
        for pid, raw in zip(post_ids, values, strict=True)
        if raw is not None and str(raw).isdigit()
    }


async def mark_seen(session: AsyncSession, viewer: User, post_ids: list[uuid.UUID]) -> int:
    """Record impressions. Redis is the hot path; PostgreSQL is the durable copy."""
    if not post_ids:
        return 0

    key = cache.KEY_SEEN.format(user_id=viewer.id)
    try:
        redis = get_redis()
        async with redis.pipeline(transaction=True) as pipe:
            for post_id in post_ids:
                pipe.hincrby(key, str(post_id), 1)
            pipe.expire(key, settings.AFFINITY_WINDOW_DAYS * 86400)
            await pipe.execute()
    except Exception:
        # Seen-counts only dampen re-ranking; the durable SeenPost rows below are the
        # authoritative record.
        logger.debug("feed.seen_buffer_failed", count=len(post_ids))

    from sqlalchemy.dialects.postgresql import insert as pg_insert

    now = utcnow()
    await session.execute(
        pg_insert(SeenPost)
        .values(
            [
                {
                    "id": uuid7(),
                    "user_id": viewer.id,
                    "post_id": post_id,
                    "seen_count": 1,
                    "created_at": now,
                }
                for post_id in post_ids
            ]
        )
        .on_conflict_do_update(
            index_elements=[SeenPost.user_id, SeenPost.post_id],
            set_={"seen_count": SeenPost.seen_count + 1},
        )
    )
    return len(post_ids)


# --------------------------------------------------------------------- assembly
async def build_feed(
    session: AsyncSession, viewer: User, page: PageRequest, *, explain: bool = False
) -> FeedPage:
    """Assemble one page of the ranked home timeline."""
    now = utcnow()
    before_score = page.cursor_value("s")
    limit = page.limit
    # Over-fetch: diversity capping and dedupe both discard rows, and we would rather trim
    # than come up short and show a half-empty screen.
    fetch = limit * 3

    since = now - timedelta(days=7)
    suggested_budget = (
        0 if before_score is not None else max(0, int(limit * settings.FEED_SUGGESTED_RATIO))
    )

    materialised = await _materialised_candidates(
        session, viewer, limit=fetch, before_score=before_score
    )
    celebrity = await _celebrity_candidates(session, viewer, limit=limit, since=since)
    suggested = await _suggested_candidates(
        session, viewer, limit=suggested_budget * 2, since=since
    )

    candidates: dict[uuid.UUID, tuple[Post, str]] = {}
    for post, reason in [*materialised, *celebrity, *suggested]:
        candidates.setdefault(post.id, (post, reason))

    if not candidates:
        return FeedPage(items=[], next_cursor=None, has_more=False)

    author_ids = list({post.author_id for post, _ in candidates.values()})
    affinity_scores = await affinity.scores_for(session, viewer.id, author_ids)
    seen = await seen_counts(viewer.id, list(candidates))

    scored = [
        score_post(
            post,
            now=now,
            affinity_score=affinity_scores.get(post.author_id, 0.0),
            seen_count=seen.get(post.id, 0),
            reason=reason,
        )
        for post, reason in candidates.values()
    ]
    scored.sort(key=lambda item: (item.score, item.post.id.int), reverse=True)

    # Author diversity + suggested-injection cap.
    per_author: dict[uuid.UUID, int] = {}
    suggested_used = 0
    selected: list[ScoredPost] = []
    for item in scored:
        author_id = item.post.author_id
        if per_author.get(author_id, 0) >= settings.FEED_MAX_PER_AUTHOR:
            continue
        if item.explanation.reason == "suggested":
            if suggested_used >= suggested_budget:
                continue
            suggested_used += 1
        per_author[author_id] = per_author.get(author_id, 0) + 1
        selected.append(item)
        if len(selected) > limit:
            break

    has_more = len(selected) > limit
    visible = selected[:limit]
    next_cursor = (
        encode_cursor({"s": visible[-1].score, "i": str(visible[-1].post.id)})
        if has_more and visible
        else None
    )

    if not explain:
        for item in visible:
            item.explanation = item.explanation  # kept; the router decides whether to emit it

    return FeedPage(items=visible, next_cursor=next_cursor, has_more=has_more)


async def build_following_feed(
    session: AsyncSession, viewer: User, page: PageRequest
) -> tuple[list[Post], str | None, bool]:
    """Strictly chronological following-only feed.

    Kept as a separate endpoint because "show me everything in order" is a legitimate user
    preference, and satisfying it inside a ranked feed always ends in compromise.
    """
    followed = select(Follow.followee_id).where(
        Follow.follower_id == viewer.id, Follow.state == FollowState.ACTIVE
    )
    query = (
        _with_relations(visibility.visible_posts_query(viewer.id, include_muted=False))
        .where(Post.author_id.in_(followed))
        .order_by(Post.created_at.desc(), Post.id.desc())
        .limit(page.fetch_limit)
    )
    cursor_time = page.cursor_value("c")
    if cursor_time:
        from app.core.pagination import parse_cursor_datetime

        query = query.where(Post.created_at < parse_cursor_datetime(cursor_time))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    next_cursor = (
        encode_cursor({"c": visible[-1].created_at, "i": str(visible[-1].id)})
        if has_more and visible
        else None
    )
    return visible, next_cursor, has_more


async def build_reels_feed(
    session: AsyncSession, viewer: User | None, page: PageRequest
) -> tuple[list[Post], str | None, bool]:
    """Reels: engagement-ranked, keyset-paginated on ``(engagement_score, id)``.

    Backed by the partial index ``ix_posts_reels_ranked``, so this is an index scan even
    though it sorts by a computed-looking column.
    """
    from app.models import PostKind

    query = (
        _with_relations(visibility.visible_posts_query(viewer.id if viewer else None))
        .where(Post.kind == PostKind.REEL)
        .order_by(Post.engagement_score.desc(), Post.id.desc())
        .limit(page.fetch_limit)
    )
    cursor_score = page.cursor_value("s")
    cursor_id = page.cursor_value("i")
    if cursor_score is not None and cursor_id:
        query = query.where(
            (Post.engagement_score < float(cursor_score))
            | ((Post.engagement_score == float(cursor_score)) & (Post.id < uuid.UUID(cursor_id)))
        )

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    next_cursor = (
        encode_cursor({"s": visible[-1].engagement_score, "i": str(visible[-1].id)})
        if has_more and visible
        else None
    )
    return visible, next_cursor, has_more
