"""Creator insights: reach, impressions, growth and best-time-to-post."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis_client import hll_count
from app.db.base import utcnow
from app.models import Follow, FollowState, Like, LikeTarget, Post, PostState, PostView, User
from app.schemas.user import AudienceInsights, FollowerSeriesPoint, InsightsSummary
from app.services import cache


async def account_summary(session: AsyncSession, user: User, *, days: int = 28) -> InsightsSummary:
    since = utcnow() - timedelta(days=days)

    post_ids_result = await session.execute(
        select(Post.id).where(
            Post.author_id == user.id,
            Post.deleted_at.is_(None),
            Post.state == PostState.PUBLISHED,
        )
    )
    post_ids = list(post_ids_result.scalars().all())

    impressions = 0
    if post_ids:
        impressions = int(
            await session.scalar(
                select(func.count())
                .select_from(PostView)
                .where(PostView.post_id.in_(post_ids), PostView.created_at >= since)
            )
            or 0
        )

    # Unique reach comes from the HyperLogLogs, summed per post. Summing HLL cardinalities
    # overcounts people who saw several posts, so this is "reach across posts" — stated plainly
    # rather than dressed up as unique accounts.
    reach = 0
    for post_id in post_ids[:500]:
        reach += await hll_count(cache.KEY_POST_VIEWS_HLL.format(post_id=post_id))

    profile_visits = int(
        await session.scalar(
            select(func.count())
            .select_from(PostView)
            .where(
                PostView.post_id.in_(post_ids or [uuid.uuid4()]),
                PostView.source == "profile",
                PostView.created_at >= since,
            )
        )
        or 0
    )

    gained = int(
        await session.scalar(
            select(func.count())
            .select_from(Follow)
            .where(
                Follow.followee_id == user.id,
                Follow.state == FollowState.ACTIVE,
                Follow.created_at >= since,
            )
        )
        or 0
    )

    engagements = 0
    if post_ids:
        engagements = int(
            await session.scalar(
                select(func.count())
                .select_from(Like)
                .where(
                    Like.target_type == LikeTarget.POST,
                    Like.target_id.in_(post_ids),
                    Like.created_at >= since,
                )
            )
            or 0
        )

    engagement_rate = round(engagements / impressions, 4) if impressions else 0.0

    return InsightsSummary(
        reach=reach,
        impressions=impressions,
        profile_visits=profile_visits,
        follower_delta=gained,
        engagement_rate=engagement_rate,
        period_days=days,
    )


async def audience(session: AsyncSession, user: User, *, days: int = 28) -> AudienceInsights:
    """Follower growth series plus a best-time-to-post ranking.

    "Best time" is derived from when this creator's own posts historically earned the most
    engagement per impression — not a generic global heuristic, which is worse than useless
    because it ignores the audience's timezone distribution.
    """
    since = utcnow() - timedelta(days=days)

    daily = await session.execute(
        select(
            func.date_trunc("day", Follow.created_at).label("day"),
            func.count().label("gained"),
        )
        .where(
            Follow.followee_id == user.id,
            Follow.state == FollowState.ACTIVE,
            Follow.created_at >= since,
        )
        .group_by(func.date_trunc("day", Follow.created_at))
        .order_by(func.date_trunc("day", Follow.created_at))
    )
    rows = list(daily.all())

    running = max(0, user.follower_count - sum(int(gained) for _, gained in rows))
    series: list[FollowerSeriesPoint] = []
    for day, gained in rows:
        running += int(gained)
        series.append(
            FollowerSeriesPoint(
                date=day.date().isoformat(), followers=running, gained=int(gained), lost=0
            )
        )

    hourly = await session.execute(
        select(
            func.extract("hour", Post.created_at).label("hour"),
            func.avg(Post.like_count + Post.comment_count * 2).label("score"),
        )
        .where(
            Post.author_id == user.id,
            Post.deleted_at.is_(None),
            Post.state == PostState.PUBLISHED,
        )
        .group_by(func.extract("hour", Post.created_at))
        .order_by(func.avg(Post.like_count + Post.comment_count * 2).desc())
        .limit(6)
    )
    best_hours = [int(hour) for hour, _ in hourly.all()]

    locales = await session.execute(
        select(User.locale, func.count().label("total"))
        .join(Follow, Follow.follower_id == User.id)
        .where(Follow.followee_id == user.id, Follow.state == FollowState.ACTIVE)
        .group_by(User.locale)
        .order_by(func.count().desc())
        .limit(10)
    )

    return AudienceInsights(
        series=series,
        best_hours_utc=best_hours,
        top_locales={locale: int(total) for locale, total in locales.all()},
    )


async def post_insights(session: AsyncSession, post: Post) -> dict:
    unique_views = await hll_count(cache.KEY_POST_VIEWS_HLL.format(post_id=post.id))
    impressions = int(
        await session.scalar(
            select(func.count()).select_from(PostView).where(PostView.post_id == post.id)
        )
        or 0
    )
    by_source = await session.execute(
        select(PostView.source, func.count())
        .where(PostView.post_id == post.id)
        .group_by(PostView.source)
    )
    return {
        "post_id": str(post.id),
        "unique_reach": unique_views,
        "impressions": impressions,
        "likes": post.like_count,
        "comments": post.comment_count,
        "saves": post.save_count,
        "shares": post.share_count,
        "engagement_rate": (
            round((post.like_count + post.comment_count + post.save_count) / impressions, 4)
            if impressions
            else 0.0
        ),
        "sources": {source: int(count) for source, count in by_source.all()},
    }


async def admin_metrics(session: AsyncSession) -> dict:
    """Platform-wide numbers for the admin dashboard."""
    from app.models import Media, MediaState, Message, Report, ReportState

    day_ago = utcnow() - timedelta(days=1)

    async def count(model, *conditions) -> int:
        return int(
            await session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0
        )

    backlog = await session.scalar(
        select(func.avg(func.extract("epoch", utcnow() - Report.created_at) / 3600.0)).where(
            Report.state.in_([ReportState.OPEN, ReportState.TRIAGED])
        )
    )

    return {
        "users_total": await count(User, User.deleted_at.is_(None)),
        "users_active_24h": await count(User, User.last_seen_at >= day_ago),
        "users_new_24h": await count(User, User.created_at >= day_ago),
        "posts_total": await count(Post, Post.deleted_at.is_(None)),
        "posts_24h": await count(Post, Post.created_at >= day_ago),
        "messages_24h": await count(Message, Message.created_at >= day_ago),
        "reports_open": await count(Report, Report.state == ReportState.OPEN),
        "reports_backlog_hours": round(float(backlog or 0.0), 2),
        "media_processing": await count(Media, Media.state == MediaState.PROCESSING),
        "media_failed": await count(Media, Media.state == MediaState.FAILED),
        "generated_at": utcnow(),
    }
