"""Notifications: creation, batching, delivery.

Batching happens at *read* time. Every event writes its own row, and the read path groups rows
sharing ``(kind, target_type, target_id)`` within a window into "Ali and 12 others liked your
photo". Pre-batching at write time would mean rewriting the batch row on every new like, which
turns a cheap insert into a contended update on a viral post.

Delivery has three channels — in-app (always), WebSocket (immediate), Web Push (when
subscribed and permitted) — each independently controlled by
``notification_preferences``.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.events import notification_new
from app.core.logging import get_logger
from app.db.base import rows_affected, utcnow
from app.models import (
    Media,
    MediaState,
    Notification,
    NotificationChannel,
    NotificationKind,
    NotificationPreference,
    Post,
    PushSubscription,
    User,
)
from app.schemas.system import NotificationOut
from app.services import cache, storage
from app.services.serializers import user_briefs

logger = get_logger("notifier")

# Kinds that are noisy enough to be off by default on a given channel.
DEFAULT_OFF: dict[NotificationChannel, set[NotificationKind]] = {
    NotificationChannel.PUSH: {
        NotificationKind.POST_FROM_FOLLOWING,
        NotificationKind.CHANNEL_POST,
    },
    NotificationChannel.EMAIL: {
        NotificationKind.LIKE,
        NotificationKind.COMMENT_LIKE,
        NotificationKind.POST_FROM_FOLLOWING,
        NotificationKind.CHANNEL_POST,
        NotificationKind.MESSAGE,
        NotificationKind.STORY_REACTION,
    },
}

BODY_TEMPLATES: dict[NotificationKind, str] = {
    NotificationKind.FOLLOW: "started following you",
    NotificationKind.FOLLOW_REQUEST: "requested to follow you",
    NotificationKind.FOLLOW_ACCEPTED: "accepted your follow request",
    NotificationKind.LIKE: "liked your post",
    NotificationKind.COMMENT: "commented on your post",
    NotificationKind.COMMENT_REPLY: "replied to your comment",
    NotificationKind.COMMENT_LIKE: "liked your comment",
    NotificationKind.MENTION: "mentioned you",
    NotificationKind.TAG: "tagged you in a post",
    NotificationKind.STORY_REACTION: "reacted to your story",
    NotificationKind.STORY_MENTION: "mentioned you in a story",
    NotificationKind.MESSAGE: "sent you a message",
    NotificationKind.CHANNEL_POST: "posted in a channel you follow",
    NotificationKind.CHAT_INVITE: "added you to a chat",
    NotificationKind.JOIN_REQUEST: "asked to join your group",
    NotificationKind.CALL_MISSED: "called you",
    NotificationKind.LIVE_STARTED: "started a live stream",
    NotificationKind.POST_FROM_FOLLOWING: "shared a new post",
    NotificationKind.SUBSCRIPTION: "subscribed to you",
    NotificationKind.TIP: "sent you a tip",
    NotificationKind.MODERATION: "There is an update about your content",
    NotificationKind.ANNOUNCEMENT: "Announcement",
}


async def channel_enabled(
    session: AsyncSession, user_id: uuid.UUID, kind: NotificationKind, channel: NotificationChannel
) -> bool:
    result = await session.execute(
        select(NotificationPreference.enabled).where(
            NotificationPreference.user_id == user_id,
            NotificationPreference.kind == kind,
            NotificationPreference.channel == channel,
        )
    )
    stored = result.scalar_one_or_none()
    if stored is not None:
        return bool(stored)
    return kind not in DEFAULT_OFF.get(channel, set())


async def create(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: NotificationKind,
    actor_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    body: str = "",
    payload: dict | None = None,
    deep_link: str | None = None,
) -> Notification | None:
    """Write a notification and push it out in realtime.

    Returns ``None`` when suppressed — you never get notified about your own actions, and
    in-app delivery can be switched off per kind.
    """
    if actor_id is not None and actor_id == user_id:
        return None
    if not await channel_enabled(session, user_id, kind, NotificationChannel.IN_APP):
        return None

    notification = Notification(
        user_id=user_id,
        actor_id=actor_id,
        kind=kind,
        target_type=target_type,
        target_id=target_id,
        body=body or BODY_TEMPLATES.get(kind, ""),
        payload=payload or {},
        deep_link=deep_link,
        created_at=utcnow(),
    )
    session.add(notification)

    await session.execute(
        update(User)
        .where(User.id == user_id)
        .values(unread_notification_count=User.unread_notification_count + 1)
    )
    await session.flush()

    await notification_new(
        user_id,
        {
            "id": str(notification.id),
            "kind": str(kind),
            "actor_id": str(actor_id) if actor_id else None,
            "body": notification.body,
            "target_type": target_type,
            "target_id": str(target_id) if target_id else None,
            "deep_link": deep_link,
            "created_at": notification.created_at.isoformat(),
        },
    )

    if await channel_enabled(session, user_id, kind, NotificationChannel.PUSH):
        from app.workers.tasks import send_web_push

        send_web_push.delay(str(notification.id))

    return notification


async def create_bulk(
    session: AsyncSession,
    *,
    user_ids: list[uuid.UUID],
    kind: NotificationKind,
    actor_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    body: str = "",
    deep_link: str | None = None,
) -> int:
    """Fan a single event out to many recipients — channel posts, announcements.

    Uses one INSERT for the batch rather than N round trips, and skips the per-recipient
    preference lookup in favour of a single bulk query.
    """
    recipients = [uid for uid in dict.fromkeys(user_ids) if uid != actor_id]
    if not recipients:
        return 0

    disabled = await session.execute(
        select(NotificationPreference.user_id).where(
            NotificationPreference.user_id.in_(recipients),
            NotificationPreference.kind == kind,
            NotificationPreference.channel == NotificationChannel.IN_APP,
            NotificationPreference.enabled.is_(False),
        )
    )
    excluded = set(disabled.scalars().all())
    final = [uid for uid in recipients if uid not in excluded]
    if not final:
        return 0

    now = utcnow()
    session.add_all(
        [
            Notification(
                user_id=uid,
                actor_id=actor_id,
                kind=kind,
                target_type=target_type,
                target_id=target_id,
                body=body or BODY_TEMPLATES.get(kind, ""),
                deep_link=deep_link,
                created_at=now,
            )
            for uid in final
        ]
    )
    await session.execute(
        update(User)
        .where(User.id.in_(final))
        .values(unread_notification_count=User.unread_notification_count + 1)
    )
    await session.flush()
    return len(final)


# --------------------------------------------------------------------- reading
async def list_batched(
    session: AsyncSession, user: User, *, limit: int, before_id: uuid.UUID | None = None
) -> list[NotificationOut]:
    """Fetch and batch. Over-fetches because collapsing reduces the row count."""
    query = (
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(limit * 4)
    )
    if before_id is not None:
        query = query.where(Notification.id < before_id)

    rows = list((await session.execute(query)).scalars().all())
    if not rows:
        return []

    window = timedelta(seconds=settings.NOTIFICATION_BATCH_WINDOW_SECONDS * 12)
    groups: dict[tuple, list[Notification]] = defaultdict(list)
    order: list[tuple] = []

    for row in rows:
        bucket = int(row.created_at.timestamp() // max(1, window.total_seconds()))
        key = (row.kind, row.target_type, row.target_id, bucket)
        if key not in groups:
            order.append(key)
        groups[key].append(row)

    actor_ids = {row.actor_id for row in rows if row.actor_id}
    actors: dict[uuid.UUID, User] = {}
    if actor_ids:
        result = await session.execute(select(User).where(User.id.in_(actor_ids)))
        actors = {u.id: u for u in result.scalars().all()}
    briefs = await user_briefs(session, list(actors.values()))

    previews = await _target_previews(session, rows)

    out: list[NotificationOut] = []
    for key in order[:limit]:
        group = groups[key]
        primary = group[0]
        group_actors = [briefs[n.actor_id] for n in group if n.actor_id and n.actor_id in briefs]
        # Deduplicate while preserving order — the same person can like twice over time.
        seen: set[uuid.UUID] = set()
        unique_actors = []
        for brief in group_actors:
            if brief.id not in seen:
                seen.add(brief.id)
                unique_actors.append(brief)

        out.append(
            NotificationOut(
                id=primary.id,
                kind=str(primary.kind),
                actors=unique_actors[:3],
                actor_count=len(unique_actors) or 1,
                body=primary.body,
                target_type=primary.target_type,
                target_id=primary.target_id,
                target_preview=(
                    previews.get(primary.target_id) if primary.target_id is not None else None
                ),
                deep_link=primary.deep_link,
                read=all(n.read_at is not None for n in group),
                created_at=primary.created_at,
            )
        )
    return out


async def _target_previews(
    session: AsyncSession, notifications: list[Notification]
) -> dict[uuid.UUID, dict]:
    """Thumbnail + blurhash for post-shaped targets, in one query.

    The notification list is visually a list of thumbnails; fetching them per row would be a
    textbook N+1.
    """
    post_ids = {
        n.target_id for n in notifications if n.target_type == "post" and n.target_id is not None
    }
    if not post_ids:
        return {}

    from app.models import PostMedia

    result = await session.execute(
        select(Post.id, Media)
        .join(PostMedia, PostMedia.post_id == Post.id)
        .join(Media, Media.id == PostMedia.media_id)
        .where(
            Post.id.in_(post_ids),
            PostMedia.position == 0,
            Media.state == MediaState.READY,
        )
    )
    previews: dict[uuid.UUID, dict] = {}
    for post_id, media in result.all():
        previews[post_id] = {
            "blurhash": media.blurhash,
            "thumbnail_url": storage.public_url(media.object_key),
            "kind": str(media.kind),
        }
    return previews


async def mark_read(
    session: AsyncSession, user: User, notification_ids: list[uuid.UUID] | None
) -> int:
    query = update(Notification).where(
        Notification.user_id == user.id, Notification.read_at.is_(None)
    )
    if notification_ids:
        query = query.where(Notification.id.in_(notification_ids))
    result = await session.execute(query.values(read_at=utcnow()))
    marked = rows_affected(result)

    remaining = await session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
    )
    user.unread_notification_count = int(remaining or 0)
    await cache.invalidate_user(user.id, user.username)
    return marked


async def unread_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    result = await session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
    )
    return int(result or 0)


# --------------------------------------------------------------------- push
async def register_push(
    session: AsyncSession,
    user: User,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    user_agent: str = "",
) -> PushSubscription:
    result = await session.execute(
        select(PushSubscription).where(
            PushSubscription.user_id == user.id, PushSubscription.endpoint == endpoint
        )
    )
    existing = result.scalar_one_or_none()
    if existing is not None:
        existing.p256dh = p256dh
        existing.auth = auth
        existing.failure_count = 0
        existing.disabled_at = None
        return existing

    subscription = PushSubscription(
        user_id=user.id,
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth,
        user_agent=user_agent[:384],
    )
    session.add(subscription)
    await session.flush()
    return subscription


async def unregister_push(session: AsyncSession, user: User, endpoint: str) -> None:
    from sqlalchemy import delete

    await session.execute(
        delete(PushSubscription).where(
            PushSubscription.user_id == user.id, PushSubscription.endpoint == endpoint
        )
    )
