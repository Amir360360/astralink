"""Post creation, editing and the hashtag/mention graph."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.core.exceptions import BadRequest, NotFound, ValidationFailed
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models import (
    AudioTrack,
    Hashtag,
    Media,
    MediaKind,
    MediaState,
    NotificationKind,
    Post,
    PostCollaborator,
    PostEdit,
    PostHashtag,
    PostKind,
    PostMedia,
    PostMention,
    PostState,
    PostVisibility,
    User,
)
from app.services import audit, cache, notifier
from app.utils import text as text_utils
from app.utils.ids import uuid7

logger = get_logger("posts")

# Ranking bonus per media kind — video holds attention longer, so it earns a small lift.
MEDIA_TYPE_BONUS: dict[PostKind, float] = {
    PostKind.REEL: 1.0,
    PostKind.VIDEO: 0.7,
    PostKind.CAROUSEL: 0.4,
    PostKind.IMAGE: 0.2,
    PostKind.REPOST: 0.0,
}


def post_query_with_relations():
    """A SELECT that eagerly loads everything the serialiser needs.

    ``selectinload`` issues one extra query per relationship for the whole result set — an
    ``IN (...)`` lookup — rather than one per row. This is the difference between 4 queries for
    a feed page and 80.
    """
    return select(Post).options(
        selectinload(Post.media_items).selectinload(PostMedia.media).selectinload(Media.renditions),
        selectinload(Post.hashtag_links).selectinload(PostHashtag.hashtag),
    )


async def create_post(
    session: AsyncSession,
    author: User,
    *,
    kind: PostKind,
    media: list[dict],
    caption: str = "",
    caption_entities: list[dict] | None = None,
    visibility: PostVisibility = PostVisibility.PUBLIC,
    location: dict | None = None,
    collaborator_ids: list[uuid.UUID] | None = None,
    comments_enabled: bool = True,
    hide_like_count: bool = False,
    scheduled_at: datetime | None = None,
    audio_track_id: uuid.UUID | None = None,
    remix_of_id: uuid.UUID | None = None,
    allows_remix: bool = True,
    is_sensitive: bool = False,
) -> Post:
    if not media:
        raise ValidationFailed("A post needs at least one media item")
    if len(media) > settings.MAX_CAROUSEL_ITEMS:
        raise ValidationFailed(f"At most {settings.MAX_CAROUSEL_ITEMS} media items")

    media_ids = [item["media_id"] for item in media]
    result = await session.execute(
        select(Media).where(Media.id.in_(media_ids), Media.owner_id == author.id)
    )
    owned = {m.id: m for m in result.scalars().all()}
    missing = [str(mid) for mid in media_ids if mid not in owned]
    if missing:
        raise NotFound(
            "Some media items do not exist or are not yours", detail={"media_ids": missing}
        )

    not_ready = [str(mid) for mid, m in owned.items() if m.state != MediaState.READY]
    if not_ready:
        raise BadRequest(
            "Media is still processing", code="media_not_ready", detail={"media_ids": not_ready}
        )

    _assert_media_kinds(kind, [owned[mid] for mid in media_ids])

    now = utcnow()
    is_scheduled = scheduled_at is not None and scheduled_at > now
    if scheduled_at is not None and not is_scheduled:
        raise ValidationFailed("scheduled_at must be in the future")

    post = Post(
        id=uuid7(),
        author_id=author.id,
        kind=kind,
        state=PostState.SCHEDULED if is_scheduled else PostState.PUBLISHED,
        visibility=visibility,
        caption=text_utils.strip_control_chars(caption)[: settings.MAX_CAPTION_LENGTH],
        caption_entities=caption_entities or [],
        comments_enabled=comments_enabled,
        hide_like_count=hide_like_count,
        is_sensitive=is_sensitive,
        scheduled_at=scheduled_at if is_scheduled else None,
        published_at=None if is_scheduled else now,
        audio_track_id=audio_track_id,
        remix_of_id=remix_of_id,
        allows_remix=allows_remix,
    )
    if location:
        post.location_lat = location.get("lat")
        post.location_lng = location.get("lng")
        post.location_name = (location.get("name") or "")[:160] or None

    session.add(post)
    await session.flush()

    for position, item in enumerate(media):
        session.add(
            PostMedia(
                post_id=post.id,
                media_id=item["media_id"],
                position=position,
                alt_text=(item.get("alt_text") or owned[item["media_id"]].alt_text or "")[:1000],
            )
        )

    # Derive entities server-side so every client agrees on what is a link.
    if post.caption and not post.caption_entities:
        post.caption_entities = text_utils.auto_entities(post.caption)

    await attach_hashtags(session, post)
    mentioned = await attach_mentions(session, post)

    if collaborator_ids:
        valid = await session.execute(
            select(User.id).where(
                User.id.in_([cid for cid in collaborator_ids if cid != author.id]),
                User.deleted_at.is_(None),
            )
        )
        for collaborator_id in valid.scalars().all():
            session.add(PostCollaborator(post_id=post.id, user_id=collaborator_id))

    # Original audio for a reel becomes a reusable track — this is what "use this sound" needs.
    if kind == PostKind.REEL and audio_track_id is None:
        primary = owned[media_ids[0]]
        if primary.has_audio:
            track = AudioTrack(
                title=f"Original audio — {author.username}",
                artist=author.display_name or author.username,
                owner_id=author.id,
                source_post_id=post.id,
                media_id=primary.id,
                duration_seconds=primary.duration_seconds or 0.0,
                is_original=True,
            )
            session.add(track)
            await session.flush()
            post.audio_track_id = track.id
    elif audio_track_id is not None:
        await session.execute(
            update(AudioTrack)
            .where(AudioTrack.id == audio_track_id)
            .values(use_count=AudioTrack.use_count + 1)
        )

    post.engagement_score = MEDIA_TYPE_BONUS.get(kind, 0.0)

    if not is_scheduled:
        author.post_count += 1
        await cache.invalidate_user(author.id, author.username)
        for user_id in mentioned:
            await notifier.create(
                session,
                user_id=user_id,
                actor_id=author.id,
                kind=NotificationKind.MENTION,
                target_type="post",
                target_id=post.id,
                deep_link=f"/p/{post.id}",
            )

    await audit.record(
        session,
        actor_id=author.id,
        action="post.created",
        target_type="post",
        target_id=post.id,
        changes={"kind": str(kind), "scheduled": is_scheduled},
    )
    await session.flush()
    return post


def _assert_media_kinds(kind: PostKind, media_items: list[Media]) -> None:
    """A "video" post containing a JPEG would break every player on the client."""
    if kind in (PostKind.VIDEO, PostKind.REEL):
        if media_items[0].kind not in (MediaKind.VIDEO, MediaKind.VIDEO_NOTE):
            raise ValidationFailed(f"A {kind} post requires a video media item")
    elif kind in (PostKind.IMAGE, PostKind.CAROUSEL):
        allowed = {MediaKind.IMAGE, MediaKind.GIF, MediaKind.VIDEO}
        if any(item.kind not in allowed for item in media_items):
            raise ValidationFailed("Carousels accept images, GIFs and videos only")


async def publish_scheduled(session: AsyncSession, post: Post) -> Post:
    """Flip a scheduled post live. Called by the beat task."""
    if post.state != PostState.SCHEDULED:
        return post
    post.state = PostState.PUBLISHED
    post.published_at = utcnow()
    author = await session.get(User, post.author_id)
    if author is not None:
        author.post_count += 1
        await cache.invalidate_user(author.id, author.username)
    await session.flush()
    return post


# --------------------------------------------------------------------- hashtags & mentions
async def attach_hashtags(session: AsyncSession, post: Post) -> list[str]:
    """Upsert hashtags and link them, using ``ON CONFLICT`` for concurrency safety.

    Two people posting ``#sunset`` at the same instant would otherwise race on the insert; the
    upsert makes the outcome deterministic without a lock.
    """
    tags = text_utils.extract_hashtags(post.caption)[:30]
    if not tags:
        return []

    now = utcnow()
    for tag in tags:
        statement = (
            pg_insert(Hashtag)
            .values(
                id=uuid7(),
                tag=tag,
                post_count=1,
                recent_post_count=1,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=[Hashtag.tag],
                set_={
                    "post_count": Hashtag.post_count + 1,
                    "recent_post_count": Hashtag.recent_post_count + 1,
                    "updated_at": now,
                },
            )
            .returning(Hashtag.id)
        )
        hashtag_id = (await session.execute(statement)).scalar_one()
        await session.execute(
            pg_insert(PostHashtag)
            .values(id=uuid7(), post_id=post.id, hashtag_id=hashtag_id, created_at=now)
            .on_conflict_do_nothing(index_elements=[PostHashtag.post_id, PostHashtag.hashtag_id])
        )
    return tags


async def attach_mentions(session: AsyncSession, post: Post) -> list[uuid.UUID]:
    usernames = text_utils.extract_mentions(post.caption)[:30]
    if not usernames:
        return []

    result = await session.execute(
        select(User.id).where(
            User.username_lower.in_(usernames),
            User.deleted_at.is_(None),
            User.id != post.author_id,
        )
    )
    user_ids = list(result.scalars().all())
    for user_id in user_ids:
        await session.execute(
            pg_insert(PostMention)
            .values(
                id=uuid7(),
                post_id=post.id,
                user_id=user_id,
                in_caption=True,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            .on_conflict_do_nothing(index_elements=[PostMention.post_id, PostMention.user_id])
        )
    return user_ids


# --------------------------------------------------------------------- edit / delete
async def update_post(session: AsyncSession, post: Post, actor: User, changes: dict) -> Post:
    """Edit a post, appending the previous caption to the immutable edit history."""
    caption_changed = "caption" in changes and changes["caption"] is not None

    if caption_changed and changes["caption"] != post.caption:
        # Query the alt texts rather than walking ``post.media_items``: the caller may hold a
        # post whose relationships were never eagerly loaded, and a lazy load in async context
        # raises MissingGreenlet.
        previous_alt_texts = list(
            (
                await session.execute(
                    select(PostMedia.alt_text)
                    .where(PostMedia.post_id == post.id)
                    .order_by(PostMedia.position)
                )
            )
            .scalars()
            .all()
        )
        session.add(
            PostEdit(
                post_id=post.id,
                editor_id=actor.id,
                previous_caption=post.caption,
                previous_alt_texts=previous_alt_texts,
            )
        )
        post.caption = text_utils.strip_control_chars(changes["caption"])[
            : settings.MAX_CAPTION_LENGTH
        ]
        post.caption_entities = changes.get("caption_entities") or text_utils.auto_entities(
            post.caption
        )
        # Hashtags change with the caption, so the links must be rebuilt.
        await session.execute(delete(PostHashtag).where(PostHashtag.post_id == post.id))
        await attach_hashtags(session, post)
        await attach_mentions(session, post)
        post.edited_at = utcnow()

    if "location" in changes:
        location = changes["location"]
        if location is None:
            post.location_lat = post.location_lng = post.location_name = None
        else:
            post.location_lat = location.get("lat")
            post.location_lng = location.get("lng")
            post.location_name = (location.get("name") or "")[:160] or None

    for key in ("comments_enabled", "hide_like_count", "is_sensitive"):
        if changes.get(key) is not None:
            setattr(post, key, changes[key])

    if changes.get("alt_texts"):
        rows = (
            (await session.execute(select(PostMedia).where(PostMedia.post_id == post.id)))
            .scalars()
            .all()
        )
        by_media = {str(item.media_id): item for item in rows}
        for media_id, alt_text in changes["alt_texts"].items():
            item = by_media.get(str(media_id))
            if item is not None:
                item.alt_text = alt_text[:1000]

    await cache.invalidate_post(post.id)
    await audit.record(
        session, actor_id=actor.id, action="post.updated", target_type="post", target_id=post.id
    )
    return post


async def delete_post(session: AsyncSession, post: Post, actor: User) -> None:
    """Soft delete, so moderation can still inspect the content after a takedown."""
    post.soft_delete()
    post.state = PostState.REMOVED

    author = await session.get(User, post.author_id)
    if author is not None:
        author.post_count = max(0, author.post_count - 1)
        await cache.invalidate_user(author.id, author.username)

    await session.execute(
        update(Hashtag)
        .where(Hashtag.id.in_(select(PostHashtag.hashtag_id).where(PostHashtag.post_id == post.id)))
        .values(post_count=func.greatest(Hashtag.post_count - 1, 0))
    )

    from app.models import FeedEntry

    await session.execute(delete(FeedEntry).where(FeedEntry.post_id == post.id))
    await cache.invalidate_post(post.id)
    await audit.record(
        session, actor_id=actor.id, action="post.deleted", target_type="post", target_id=post.id
    )


async def set_archived(session: AsyncSession, post: Post, *, archived: bool) -> Post:
    post.state = PostState.ARCHIVED if archived else PostState.PUBLISHED
    if archived:
        from app.models import FeedEntry

        await session.execute(delete(FeedEntry).where(FeedEntry.post_id == post.id))
    await cache.invalidate_post(post.id)
    return post


async def set_pinned(session: AsyncSession, post: Post, actor: User, *, pinned: bool) -> Post:
    if pinned:
        current = await session.scalar(
            select(func.count())
            .select_from(Post)
            .where(
                Post.author_id == actor.id,
                Post.is_pinned.is_(True),
                Post.deleted_at.is_(None),
            )
        )
        if int(current or 0) >= settings.MAX_PINNED_POSTS:
            raise BadRequest(
                f"You can pin at most {settings.MAX_PINNED_POSTS} posts", code="pin_limit"
            )
    post.is_pinned = pinned
    await cache.invalidate_post(post.id)
    return post


async def register_view(
    session: AsyncSession, post: Post, viewer: User | None, *, source: str = "feed"
) -> int:
    """Count a view, deduplicating unique viewers with a HyperLogLog.

    A ``SELECT DISTINCT viewer_id`` over millions of view rows is unaffordable per request.
    HyperLogLog gives a unique count in 12 KB with ~0.8 % error, which is far more precision
    than a view counter needs.
    """
    from app.core.redis_client import hll_add, hll_count

    identity = str(viewer.id) if viewer else "anon"
    key = cache.KEY_POST_VIEWS_HLL.format(post_id=post.id)
    await hll_add(key, identity, ttl_seconds=86400 * 30)
    unique = await hll_count(key)

    await cache.bump_counter(f"counters:post:{post.id}", "impressions", 1)
    from app.models import PostView

    session.add(
        PostView(
            post_id=post.id,
            viewer_id=viewer.id if viewer else None,
            created_at=utcnow(),
            source=source,
        )
    )
    return unique


async def recompute_engagement_score(session: AsyncSession, post_id: uuid.UUID) -> float:
    """Refresh the stored engagement component of the ranking score.

    Precomputing this means the feed read path never has to compute a logarithm over four
    counters for twenty rows — it just sorts on a column.
    """
    import math

    post = await session.get(Post, post_id)
    if post is None:
        return 0.0
    raw = post.like_count + 2 * post.comment_count + 3 * post.share_count + 0.5 * post.save_count
    post.engagement_score = round(
        math.log1p(max(0.0, raw)) + MEDIA_TYPE_BONUS.get(post.kind, 0.0), 4
    )
    return post.engagement_score
