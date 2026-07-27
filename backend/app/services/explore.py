"""Explore, trending hashtags and account suggestions.

**Trending** is velocity, not volume. A hashtag with 10 000 lifetime posts and none today is not
trending; one with 300 posts in the last hour against a 20/hour baseline is. So the score is
`recent_rate / baseline_rate`, which surfaces what is *changing*.

**Suggestions** come from the co-follow graph: "people followed by people you follow". This is
one join away from data we already have, needs no ML, and produces an explainable reason string
("followed by 3 people you follow") that users trust far more than an opaque recommendation.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import PageRequest, encode_cursor
from app.db.base import utcnow
from app.models import (
    Block,
    Follow,
    FollowState,
    Hashtag,
    Media,
    MediaState,
    Post,
    PostHashtag,
    PostMedia,
    PostState,
    PostVisibility,
    User,
)
from app.schemas.content import TrendingHashtag
from app.schemas.user import SuggestedUser
from app.services import affinity, cache, visibility
from app.services.posts import post_query_with_relations
from app.services.serializers import user_briefs


async def trending_hashtags(session: AsyncSession, *, limit: int = 20) -> list[TrendingHashtag]:
    """Velocity-ranked hashtags, cached for five minutes."""
    cached = await cache.get_json(cache.KEY_TRENDING)
    if cached is not None:
        return [TrendingHashtag(**item) for item in cached[:limit]]

    now = utcnow()
    recent_window = now - timedelta(hours=1)
    baseline_window = now - timedelta(hours=24)

    recent = await session.execute(
        select(PostHashtag.hashtag_id, func.count().label("hits"))
        .where(PostHashtag.created_at >= recent_window)
        .group_by(PostHashtag.hashtag_id)
        .order_by(func.count().desc())
        .limit(200)
    )
    recent_counts = dict(recent.tuples().all())
    if not recent_counts:
        return []

    baseline = await session.execute(
        select(PostHashtag.hashtag_id, func.count().label("hits"))
        .where(
            PostHashtag.created_at >= baseline_window,
            PostHashtag.hashtag_id.in_(list(recent_counts)),
        )
        .group_by(PostHashtag.hashtag_id)
    )
    baseline_counts = dict(baseline.tuples().all())

    tags_result = await session.execute(
        select(Hashtag).where(Hashtag.id.in_(list(recent_counts)), Hashtag.is_blocked.is_(False))
    )
    tags = {tag.id: tag for tag in tags_result.scalars().all()}

    samples = await _sample_blurhashes(session, list(recent_counts)[:limit])

    scored: list[tuple[float, TrendingHashtag]] = []
    for hashtag_id, hits in recent_counts.items():
        tag = tags.get(hashtag_id)
        if tag is None:
            continue
        hourly_baseline = max(0.5, baseline_counts.get(hashtag_id, hits) / 24.0)
        velocity = round(hits / hourly_baseline, 3)
        scored.append(
            (
                velocity,
                TrendingHashtag(
                    tag=tag.tag,
                    post_count=tag.post_count,
                    velocity=velocity,
                    sample_blurhashes=samples.get(hashtag_id, []),
                ),
            )
        )

    scored.sort(key=lambda item: item[0], reverse=True)
    top = [item for _, item in scored[: limit * 2]]
    await cache.set_json(
        cache.KEY_TRENDING, [item.model_dump() for item in top], cache.TTL_TRENDING
    )
    return top[:limit]


async def _sample_blurhashes(
    session: AsyncSession, hashtag_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    """Three preview gradients per hashtag, in one query.

    The explore grid renders as coloured tiles before any image loads; the blurhash is what
    makes that feel designed rather than empty.
    """
    if not hashtag_ids:
        return {}
    result = await session.execute(
        select(PostHashtag.hashtag_id, Media.blurhash)
        .join(Post, Post.id == PostHashtag.post_id)
        .join(PostMedia, (PostMedia.post_id == Post.id) & (PostMedia.position == 0))
        .join(Media, Media.id == PostMedia.media_id)
        .where(
            PostHashtag.hashtag_id.in_(hashtag_ids),
            Post.deleted_at.is_(None),
            Post.visibility == PostVisibility.PUBLIC,
            Media.state == MediaState.READY,
            Media.blurhash.is_not(None),
        )
        .order_by(PostHashtag.created_at.desc())
        .limit(len(hashtag_ids) * 6)
    )
    samples: dict[uuid.UUID, list[str]] = {}
    for hashtag_id, blurhash in result.all():
        bucket = samples.setdefault(hashtag_id, [])
        if len(bucket) < 3 and blurhash:
            bucket.append(blurhash)
    return samples


async def explore_grid(
    session: AsyncSession, viewer: User, page: PageRequest
) -> tuple[list[Post], str | None, bool]:
    """Personalised explore: popular public posts, biased toward the viewer's interests.

    "Interests" here means the hashtags of posts the viewer has engaged with, and the accounts
    their high-affinity contacts follow. Deliberately simple and inspectable rather than a
    black box.
    """
    followed = select(Follow.followee_id).where(
        Follow.follower_id == viewer.id, Follow.state == FollowState.ACTIVE
    )
    blocked = select(Block.blocked_id).where(Block.blocker_id == viewer.id)

    interest_tags = await _interest_hashtags(session, viewer.id)

    query = (
        post_query_with_relations()
        .where(
            Post.deleted_at.is_(None),
            Post.state == PostState.PUBLISHED,
            Post.visibility == PostVisibility.PUBLIC,
            Post.author_id.not_in(followed),
            Post.author_id.not_in(blocked),
            Post.author_id != viewer.id,
            Post.is_sensitive.is_(False),
            Post.created_at >= utcnow() - timedelta(days=14),
        )
        .limit(page.fetch_limit)
    )

    if interest_tags:
        tagged = select(PostHashtag.post_id).where(PostHashtag.hashtag_id.in_(interest_tags))
        # Interest-matching posts sort first; the rest fill the grid so it is never sparse.
        query = query.order_by(
            Post.id.in_(tagged).desc(), Post.engagement_score.desc(), Post.id.desc()
        )
    else:
        query = query.order_by(Post.engagement_score.desc(), Post.id.desc())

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


async def _interest_hashtags(
    session: AsyncSession, viewer_id: uuid.UUID, *, limit: int = 20
) -> list[uuid.UUID]:
    """Hashtags on posts the viewer has liked recently."""
    from app.models import Like, LikeTarget

    result = await session.execute(
        select(PostHashtag.hashtag_id, func.count().label("hits"))
        .join(Like, (Like.target_id == PostHashtag.post_id) & (Like.target_type == LikeTarget.POST))
        .where(Like.user_id == viewer_id, Like.created_at >= utcnow() - timedelta(days=30))
        .group_by(PostHashtag.hashtag_id)
        .order_by(func.count().desc())
        .limit(limit)
    )
    return [hashtag_id for hashtag_id, _ in result.all()]


async def suggested_users(
    session: AsyncSession, viewer: User, *, limit: int = 10
) -> list[SuggestedUser]:
    """Co-follow suggestions with an explainable reason."""
    cache_key = cache.KEY_SUGGESTED.format(user_id=viewer.id)
    cached = await cache.get_json(cache_key)
    if cached is not None:
        return [SuggestedUser(**item) for item in cached[:limit]]

    my_followees = select(Follow.followee_id).where(
        Follow.follower_id == viewer.id, Follow.state == FollowState.ACTIVE
    )
    blocked = select(Block.blocked_id).where(Block.blocker_id == viewer.id)
    blocked_me = select(Block.blocker_id).where(Block.blocked_id == viewer.id)

    # "Accounts followed by accounts I follow", counted by how many of my follows follow them.
    result = await session.execute(
        select(Follow.followee_id, func.count().label("mutuals"))
        .where(
            Follow.follower_id.in_(my_followees),
            Follow.state == FollowState.ACTIVE,
            Follow.followee_id.not_in(my_followees),
            Follow.followee_id != viewer.id,
            Follow.followee_id.not_in(blocked),
            Follow.followee_id.not_in(blocked_me),
        )
        .group_by(Follow.followee_id)
        .order_by(func.count().desc())
        .limit(limit * 3)
    )
    candidates = dict(result.tuples().all())

    # Cold start: a brand-new account follows nobody, so co-follow yields nothing. Fall back to
    # popular verified accounts rather than showing an empty screen.
    if not candidates:
        popular = await session.execute(
            visibility.visible_users_query(viewer.id)
            .where(User.id != viewer.id, User.id.not_in(my_followees), User.is_private.is_(False))
            .order_by(User.is_verified.desc(), User.follower_count.desc())
            .limit(limit)
        )
        users = list(popular.scalars().all())
        briefs = await user_briefs(session, users)
        suggestions = [
            SuggestedUser(user=briefs[user.id], reason="popular_account", mutual_count=0, score=0.1)
            for user in users
        ]
        await cache.set_json(
            cache_key, [s.model_dump(mode="json") for s in suggestions], cache.TTL_SUGGESTED
        )
        return suggestions

    users_result = await session.execute(
        visibility.visible_users_query(viewer.id).where(User.id.in_(list(candidates)))
    )
    users = list(users_result.scalars().all())
    briefs = await user_briefs(session, users)
    affinity_scores = await affinity.scores_for(session, viewer.id, [u.id for u in users])

    ranked: list[SuggestedUser] = []
    for user in users:
        mutuals = candidates.get(user.id, 0)
        score = round(mutuals * 1.0 + affinity_scores.get(user.id, 0.0) * 3.0, 4)
        ranked.append(
            SuggestedUser(
                user=briefs[user.id],
                reason=(
                    "recent_interaction"
                    if affinity_scores.get(user.id, 0) > 0.05
                    else f"followed_by_{mutuals}_people_you_follow"
                ),
                mutual_count=mutuals,
                score=score,
            )
        )

    ranked.sort(key=lambda item: item.score, reverse=True)
    trimmed = ranked[: limit * 2]
    await cache.set_json(
        cache_key, [s.model_dump(mode="json") for s in trimmed], cache.TTL_SUGGESTED
    )
    return trimmed[:limit]


async def hashtag_posts(
    session: AsyncSession,
    viewer: User | None,
    tag: str,
    page: PageRequest,
    *,
    mode: str = "recent",
) -> tuple[list[Post], str | None, bool]:
    """Hashtag page. ``mode`` is ``recent`` (chronological) or ``top`` (engagement)."""
    from app.utils.text import normalize_hashtag

    normalised = normalize_hashtag(tag)
    hashtag_row = await session.execute(select(Hashtag).where(Hashtag.tag == normalised))
    hashtag = hashtag_row.scalar_one_or_none()
    if hashtag is None or hashtag.is_blocked:
        return [], None, False

    tagged = select(PostHashtag.post_id).where(PostHashtag.hashtag_id == hashtag.id)
    base = visibility.visible_posts_query(viewer.id if viewer else None).where(Post.id.in_(tagged))
    query = (
        post_query_with_relations()
        .where(Post.id.in_(select(base.subquery().c.id)))
        .limit(page.fetch_limit)
    )

    if mode == "top":
        query = query.order_by(Post.engagement_score.desc(), Post.id.desc())
        cursor_score = page.cursor_value("s")
        cursor_id = page.cursor_value("i")
        if cursor_score is not None and cursor_id:
            query = query.where(
                (Post.engagement_score < float(cursor_score))
                | (
                    (Post.engagement_score == float(cursor_score))
                    & (Post.id < uuid.UUID(cursor_id))
                )
            )
    else:
        query = query.order_by(Post.created_at.desc(), Post.id.desc())
        cursor_time = page.cursor_value("c")
        if cursor_time:
            from app.core.pagination import parse_cursor_datetime

            query = query.where(Post.created_at < parse_cursor_datetime(cursor_time))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    if not (has_more and visible):
        return visible, None, has_more

    last = visible[-1]
    cursor = (
        encode_cursor({"s": last.engagement_score, "i": str(last.id)})
        if mode == "top"
        else encode_cursor({"c": last.created_at, "i": str(last.id)})
    )
    return visible, cursor, has_more


async def refresh_trend_scores(session: AsyncSession) -> int:
    """Persist trend scores onto ``hashtags``. Run every few minutes by the beat schedule."""
    from sqlalchemy import update

    now = utcnow()
    recent = await session.execute(
        select(PostHashtag.hashtag_id, func.count().label("hits"))
        .where(PostHashtag.created_at >= now - timedelta(hours=6))
        .group_by(PostHashtag.hashtag_id)
    )
    counts = dict(recent.tuples().all())
    if not counts:
        return 0

    for hashtag_id, hits in counts.items():
        await session.execute(
            update(Hashtag)
            .where(Hashtag.id == hashtag_id)
            .values(recent_post_count=hits, trend_score=round(float(hits), 3))
        )
    await cache.delete(cache.KEY_TRENDING)
    return len(counts)
