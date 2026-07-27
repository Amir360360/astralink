"""Likes, comments, saves, shares — the engagement surface.

Idempotency is enforced by unique constraints rather than by read-then-write. ``INSERT ...
ON CONFLICT DO NOTHING`` returns whether a row was created, which tells us whether to bump the
counter — atomically, with no window in which two concurrent likes both increment.
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequest, NotFound, PermissionDenied
from app.core.logging import get_logger
from app.db.base import rows_affected, utcnow
from app.models import (
    Collection,
    Comment,
    CommentState,
    Like,
    LikeTarget,
    NotificationKind,
    Post,
    Save,
    Share,
    Story,
    User,
)
from app.services import affinity, cache, notifier
from app.services import users as user_service
from app.utils import text as text_utils
from app.utils.ids import uuid7

logger = get_logger("engagement")

MAX_COMMENT_DEPTH = 2


# --------------------------------------------------------------------- likes
async def toggle_like(
    session: AsyncSession,
    actor: User,
    *,
    target_type: LikeTarget,
    target_id: uuid.UUID,
    liked: bool,
) -> tuple[bool, int]:
    """Idempotent like/unlike. Returns ``(is_liked_now, new_count)``."""
    owner_id, counter_column, model = await _resolve_like_target(session, target_type, target_id)

    count: int | None = None

    if liked:
        statement = (
            pg_insert(Like)
            .values(
                id=uuid7(),
                user_id=actor.id,
                target_type=target_type,
                target_id=target_id,
                created_at=utcnow(),
            )
            .on_conflict_do_nothing(index_elements=[Like.user_id, Like.target_type, Like.target_id])
            .returning(Like.id)
        )
        created = (await session.execute(statement)).scalar_one_or_none() is not None
        if created:
            # RETURNING gives the post-increment value in the same statement, so there is no
            # read-back and no window in which a concurrent like could report a stale count.
            count = (
                await session.execute(
                    update(model)
                    .where(model.id == target_id)
                    .values(**{counter_column: getattr(model, counter_column) + 1})
                    .returning(getattr(model, counter_column))
                )
            ).scalar_one_or_none()
            if owner_id != actor.id:
                await affinity.record(session, actor.id, owner_id, signal="like", weight=1.0)
                await notifier.create(
                    session,
                    user_id=owner_id,
                    actor_id=actor.id,
                    kind=(
                        NotificationKind.COMMENT_LIKE
                        if target_type == LikeTarget.COMMENT
                        else NotificationKind.LIKE
                    ),
                    target_type=str(target_type),
                    target_id=target_id,
                    deep_link=_deep_link(target_type, target_id),
                )
    else:
        result = await session.execute(
            delete(Like).where(
                Like.user_id == actor.id,
                Like.target_type == target_type,
                Like.target_id == target_id,
            )
        )
        if rows_affected(result):
            count = (
                await session.execute(
                    update(model)
                    .where(model.id == target_id)
                    .values(
                        **{counter_column: func.greatest(getattr(model, counter_column) - 1, 0)}
                    )
                    .returning(getattr(model, counter_column))
                )
            ).scalar_one_or_none()

    if count is None:
        # Nothing changed (already liked, or already not liked) — read the current value.
        count = (
            await session.execute(
                select(getattr(model, counter_column)).where(model.id == target_id)
            )
        ).scalar_one_or_none() or 0

    # A Core UPDATE leaves the ORM identity map holding a stale row; expiring it means the next
    # attribute read fetches fresh values instead of silently returning the old count.
    stale = await session.get(model, target_id)
    if stale is not None:
        session.expire(stale)
    await session.flush()
    count = int(count)

    if target_type in (LikeTarget.POST, LikeTarget.REEL):
        await cache.invalidate_post(target_id)
        from app.services.posts import recompute_engagement_score

        await recompute_engagement_score(session, target_id)

    return liked, count


async def _resolve_like_target(
    session: AsyncSession, target_type: LikeTarget, target_id: uuid.UUID
) -> tuple[uuid.UUID, str, type[Post] | type[Comment] | type[Story]]:
    """Map a polymorphic like target to ``(owner_id, counter_column, model)``."""
    if target_type in (LikeTarget.POST, LikeTarget.REEL):
        post = await session.get(Post, target_id)
        if post is None or post.deleted_at is not None:
            raise NotFound("Post not found")
        return post.author_id, "like_count", Post
    if target_type == LikeTarget.COMMENT:
        comment = await session.get(Comment, target_id)
        if comment is None or comment.deleted_at is not None:
            raise NotFound("Comment not found")
        return comment.author_id, "like_count", Comment
    if target_type == LikeTarget.STORY:
        story = await session.get(Story, target_id)
        if story is None or story.deleted_at is not None:
            raise NotFound("Story not found")
        return story.author_id, "reaction_count", Story
    raise BadRequest(f"Cannot like a {target_type}", code="unsupported_like_target")


def _deep_link(target_type: LikeTarget, target_id: uuid.UUID) -> str:
    if target_type == LikeTarget.COMMENT:
        return f"/c/{target_id}"
    if target_type == LikeTarget.STORY:
        return f"/stories/{target_id}"
    return f"/p/{target_id}"


# --------------------------------------------------------------------- comments
async def create_comment(
    session: AsyncSession,
    actor: User,
    post: Post,
    *,
    body: str,
    entities: list[dict] | None = None,
    parent_id: uuid.UUID | None = None,
) -> Comment:
    if not post.comments_enabled:
        raise PermissionDenied("Comments are turned off for this post", code="comments_disabled")

    cleaned = text_utils.strip_control_chars(body).strip()
    if not cleaned:
        raise BadRequest("Comment cannot be empty")

    parent: Comment | None = None
    depth = 0
    root_id: uuid.UUID | None = None
    if parent_id is not None:
        parent = await session.get(Comment, parent_id)
        if parent is None or parent.deleted_at is not None or parent.post_id != post.id:
            raise NotFound("Parent comment not found")
        depth = min(parent.depth + 1, MAX_COMMENT_DEPTH)
        root_id = parent.root_id or parent.id

    # Two independent gates, applied in order of severity.
    state = CommentState.VISIBLE
    filtered_reason: str | None = None

    author = await session.get(User, post.author_id)
    if author is not None and author.comment_keyword_filters and actor.id != author.id:
        matched = text_utils.contains_any(cleaned, author.comment_keyword_filters)
        if matched:
            state = CommentState.HIDDEN
            filtered_reason = f"keyword:{matched}"

    if state == CommentState.VISIBLE and await user_service.is_restricted(
        session, post.author_id, actor.id
    ):
        state = CommentState.PENDING
        filtered_reason = "restricted"

    comment = Comment(
        id=uuid7(),
        post_id=post.id,
        author_id=actor.id,
        parent_id=parent_id,
        root_id=root_id,
        depth=depth,
        body=cleaned[:2200],
        entities=entities or text_utils.auto_entities(cleaned),
        state=state,
        filtered_reason=filtered_reason,
    )
    session.add(comment)
    await session.flush()

    # Hidden and pending comments must not inflate the public count.
    if state == CommentState.VISIBLE:
        post.comment_count += 1
        if parent is not None:
            parent.reply_count += 1

        if post.author_id != actor.id:
            await affinity.record(session, actor.id, post.author_id, signal="comment", weight=2.0)
            await notifier.create(
                session,
                user_id=post.author_id,
                actor_id=actor.id,
                kind=NotificationKind.COMMENT,
                target_type="post",
                target_id=post.id,
                body=text_utils.truncate(cleaned, 120),
                deep_link=f"/p/{post.id}",
            )
        if parent is not None and parent.author_id not in (actor.id, post.author_id):
            await notifier.create(
                session,
                user_id=parent.author_id,
                actor_id=actor.id,
                kind=NotificationKind.COMMENT_REPLY,
                target_type="post",
                target_id=post.id,
                body=text_utils.truncate(cleaned, 120),
                deep_link=f"/p/{post.id}",
            )

        for username in text_utils.extract_mentions(cleaned)[:10]:
            result = await session.execute(
                select(User.id).where(User.username_lower == username, User.id != actor.id)
            )
            mentioned_id = result.scalar_one_or_none()
            if mentioned_id is not None:
                await notifier.create(
                    session,
                    user_id=mentioned_id,
                    actor_id=actor.id,
                    kind=NotificationKind.MENTION,
                    target_type="post",
                    target_id=post.id,
                    deep_link=f"/p/{post.id}",
                )

    await cache.invalidate_post(post.id)
    from app.services.posts import recompute_engagement_score

    await recompute_engagement_score(session, post.id)
    return comment


async def update_comment(
    session: AsyncSession, comment: Comment, actor: User, *, body: str, entities: list[dict] | None
) -> Comment:
    if comment.author_id != actor.id:
        raise PermissionDenied("You can only edit your own comments")
    cleaned = text_utils.strip_control_chars(body).strip()
    if not cleaned:
        raise BadRequest("Comment cannot be empty")
    comment.body = cleaned[:2200]
    comment.entities = entities or text_utils.auto_entities(cleaned)
    comment.edited_at = utcnow()
    return comment


async def delete_comment(session: AsyncSession, comment: Comment, post: Post) -> None:
    was_visible = comment.state == CommentState.VISIBLE
    comment.soft_delete()
    comment.state = CommentState.REMOVED

    if was_visible:
        # Deleting a thread root removes its replies from the count too.
        reply_total = await session.scalar(
            select(func.count())
            .select_from(Comment)
            .where(Comment.parent_id == comment.id, Comment.deleted_at.is_(None))
        )
        post.comment_count = max(0, post.comment_count - 1 - int(reply_total or 0))
        if comment.parent_id is not None:
            parent = await session.get(Comment, comment.parent_id)
            if parent is not None:
                parent.reply_count = max(0, parent.reply_count - 1)

    await cache.invalidate_post(post.id)


async def approve_comment(session: AsyncSession, comment: Comment, post: Post) -> Comment:
    if comment.state != CommentState.PENDING:
        return comment
    comment.state = CommentState.VISIBLE
    comment.filtered_reason = None
    post.comment_count += 1
    if comment.parent_id is not None:
        parent = await session.get(Comment, comment.parent_id)
        if parent is not None:
            parent.reply_count += 1
    await cache.invalidate_post(post.id)
    return comment


async def load_reply_previews(
    session: AsyncSession, comment_ids: list[uuid.UUID], *, per_parent: int = 2
) -> dict[uuid.UUID, list[Comment]]:
    """Fetch the first N replies for many parents in one query.

    A lateral join would be tidier, but fetching ``per_parent × len(parents)`` rows and
    bucketing them in Python is simpler, portable, and bounded — for 20 parents and 2 replies
    that is at most 40 rows.
    """
    if not comment_ids:
        return {}
    result = await session.execute(
        select(Comment)
        .where(
            Comment.parent_id.in_(comment_ids),
            Comment.deleted_at.is_(None),
            Comment.state == CommentState.VISIBLE,
        )
        .order_by(Comment.parent_id, Comment.created_at.asc())
        .limit(len(comment_ids) * per_parent * 3)
    )
    buckets: dict[uuid.UUID, list[Comment]] = {}
    for comment in result.scalars().all():
        bucket = buckets.setdefault(comment.parent_id, [])  # type: ignore[arg-type]
        if len(bucket) < per_parent:
            bucket.append(comment)
    return buckets


# --------------------------------------------------------------------- saves
async def default_collection(session: AsyncSession, user: User) -> Collection:
    result = await session.execute(
        select(Collection).where(Collection.user_id == user.id, Collection.is_default.is_(True))
    )
    collection = result.scalar_one_or_none()
    if collection is None:
        collection = Collection(user_id=user.id, name="Saved", is_default=True)
        session.add(collection)
        await session.flush()
    return collection


async def toggle_save(
    session: AsyncSession,
    actor: User,
    post: Post,
    *,
    saved: bool,
    collection_id: uuid.UUID | None = None,
) -> bool:
    if saved:
        target_collection = None
        if collection_id is not None:
            target_collection = await session.get(Collection, collection_id)
            if target_collection is None or target_collection.user_id != actor.id:
                raise NotFound("Collection not found")
        else:
            target_collection = await default_collection(session, actor)

        statement = (
            pg_insert(Save)
            .values(
                id=uuid7(),
                user_id=actor.id,
                post_id=post.id,
                collection_id=target_collection.id,
                created_at=utcnow(),
            )
            .on_conflict_do_update(
                index_elements=[Save.user_id, Save.post_id],
                set_={"collection_id": target_collection.id},
            )
            .returning(Save.id)
        )
        await session.execute(statement)
        post.save_count += 1
        target_collection.item_count += 1
        await affinity.record(session, actor.id, post.author_id, signal="save", weight=1.5)
    else:
        existing = await session.execute(
            select(Save).where(Save.user_id == actor.id, Save.post_id == post.id)
        )
        record = existing.scalar_one_or_none()
        if record is None:
            return False
        if record.collection_id is not None:
            collection = await session.get(Collection, record.collection_id)
            if collection is not None:
                collection.item_count = max(0, collection.item_count - 1)
        await session.delete(record)
        post.save_count = max(0, post.save_count - 1)

    await cache.invalidate_post(post.id)
    return saved


async def register_share(
    session: AsyncSession,
    actor: User,
    post: Post,
    *,
    destination: str,
    destination_id: uuid.UUID | None = None,
) -> None:
    session.add(
        Share(
            user_id=actor.id,
            post_id=post.id,
            destination=destination,
            destination_id=destination_id,
            created_at=utcnow(),
        )
    )
    post.share_count += 1
    await cache.invalidate_post(post.id)
    from app.services.posts import recompute_engagement_score

    await recompute_engagement_score(session, post.id)
