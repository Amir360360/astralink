"""Profile management and the follow graph.

Two things here deserve explanation.

**Counter maintenance.** ``follower_count`` is a column. It is incremented in the same
transaction as the follow row, so it cannot drift from a failed follow — and a nightly
reconciler repairs any drift from an unclean shutdown. The alternative, ``SELECT count(*) FROM
follows``, is a sequential scan on a popular account and the single most reliable way to melt a
database.

**Blocking is destructive.** Blocking removes both follow edges. Leaving them would mean
unblocking silently restores a relationship the user thought they had ended.
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import BadRequest, Blocked, Conflict, NotFound, ValidationFailed
from app.core.logging import get_logger
from app.db.base import rows_affected, utcnow
from app.models import (
    AccountStatus,
    Block,
    CloseFriend,
    Follow,
    FollowState,
    Mute,
    MuteScope,
    NotificationKind,
    Restriction,
    User,
)
from app.services import audit, cache, visibility
from app.services.auth import validate_username

logger = get_logger("users")


# --------------------------------------------------------------------- profile
async def update_profile(session: AsyncSession, user: User, changes: dict) -> User:
    """Apply a PATCH payload. Only keys present in ``changes`` are touched."""
    before = {key: getattr(user, key, None) for key in changes}

    if changes.get("username"):
        new_username = validate_username(changes.pop("username"))
        if new_username.lower() != user.username_lower:
            existing = await session.execute(
                select(User.id).where(
                    User.username_lower == new_username.lower(), User.id != user.id
                )
            )
            if existing.scalar_one_or_none() is not None:
                raise Conflict("That username is taken")
            await cache.invalidate_user(user.id, user.username)
            user.username = new_username
            user.username_lower = new_username.lower()

    if "links" in changes and changes["links"] is not None:
        user.links = [
            {"title": link["title"][:48], "url": str(link["url"])}
            for link in changes.pop("links")[:5]
        ]

    became_public = False
    for key, value in changes.items():
        if value is None or not hasattr(user, key):
            continue
        if key == "is_private" and user.is_private and value is False:
            became_public = True
        setattr(user, key, value)

    # Going public auto-accepts every outstanding follow request. Leaving them pending would
    # be a confusing dead end — the account is public, so there is nothing left to gate.
    if became_public:
        accepted = await session.execute(
            update(Follow)
            .where(Follow.followee_id == user.id, Follow.state == FollowState.PENDING)
            .values(state=FollowState.ACTIVE, accepted_at=utcnow())
        )
        count = rows_affected(accepted)
        if count:
            user.follower_count += count
            logger.info("users.auto_accepted_requests", user_id=str(user.id), count=count)

    await cache.invalidate_user(user.id, user.username)
    await audit.record(
        session,
        actor_id=user.id,
        action="user.profile_updated",
        target_type="user",
        target_id=user.id,
        changes=audit.diff(before, {k: getattr(user, k, None) for k in before}),
    )
    return user


async def schedule_deletion(session: AsyncSession, user: User) -> User:
    """Soft, reversible deletion with a grace period.

    Immediate hard deletion is hostile: people delete accounts in anger, and cascading a
    hard delete across posts, messages and chats is irreversible. A 30-day window lets a
    simple login undo it.
    """
    user.status = AccountStatus.PENDING_DELETION
    from datetime import timedelta

    user.deletion_scheduled_at = utcnow() + timedelta(days=settings.ACCOUNT_DELETION_GRACE_DAYS)
    await audit.record(session, actor_id=user.id, action="user.deletion_scheduled")
    await cache.invalidate_user(user.id, user.username)
    return user


async def cancel_deletion(session: AsyncSession, user: User) -> User:
    user.status = AccountStatus.ACTIVE
    user.deletion_scheduled_at = None
    await audit.record(session, actor_id=user.id, action="user.deletion_cancelled")
    return user


async def deactivate(session: AsyncSession, user: User) -> User:
    user.status = AccountStatus.DEACTIVATED
    await audit.record(session, actor_id=user.id, action="user.deactivated")
    await cache.invalidate_user(user.id, user.username)
    return user


# --------------------------------------------------------------------- follows
async def follow(session: AsyncSession, actor: User, target: User) -> tuple[str, int]:
    """Follow or request. Returns ``(state, target_follower_count)``."""
    if actor.id == target.id:
        raise BadRequest("You cannot follow yourself", code="self_follow")
    if not target.is_active or target.deleted_at is not None:
        raise NotFound("User not found")
    if await visibility.is_blocked_between(session, actor.id, target.id):
        raise Blocked()

    existing = await session.execute(
        select(Follow).where(Follow.follower_id == actor.id, Follow.followee_id == target.id)
    )
    edge = existing.scalar_one_or_none()

    desired = FollowState.PENDING if target.is_private else FollowState.ACTIVE

    if edge is not None:
        if edge.state == desired or edge.state == FollowState.ACTIVE:
            return str(edge.state), target.follower_count
        edge.state = desired
        if desired == FollowState.ACTIVE:
            edge.accepted_at = utcnow()
            target.follower_count += 1
            actor.following_count += 1
    else:
        edge = Follow(
            follower_id=actor.id,
            followee_id=target.id,
            state=desired,
            accepted_at=utcnow() if desired == FollowState.ACTIVE else None,
        )
        session.add(edge)
        try:
            await session.flush()
        except IntegrityError:
            # Lost a race with a concurrent follow; the unique constraint decided for us.
            await session.rollback()
            return "active", target.follower_count
        if desired == FollowState.ACTIVE:
            target.follower_count += 1
            actor.following_count += 1

    await cache.invalidate_user(actor.id, actor.username)
    await cache.invalidate_user(target.id, target.username)
    await cache.delete(cache.KEY_FOLLOWER_IDS.format(user_id=target.id))
    await cache.invalidate_timeline(actor.id)

    from app.services import notifier

    if desired == FollowState.ACTIVE:
        await notifier.create(
            session,
            user_id=target.id,
            actor_id=actor.id,
            kind=NotificationKind.FOLLOW,
            target_type="user",
            target_id=actor.id,
            deep_link=f"/{actor.username}",
        )
    else:
        await notifier.create(
            session,
            user_id=target.id,
            actor_id=actor.id,
            kind=NotificationKind.FOLLOW_REQUEST,
            target_type="user",
            target_id=actor.id,
            deep_link="/settings/follow-requests",
        )

    return str(desired), target.follower_count


async def unfollow(session: AsyncSession, actor: User, target: User) -> int:
    result = await session.execute(
        select(Follow).where(Follow.follower_id == actor.id, Follow.followee_id == target.id)
    )
    edge = result.scalar_one_or_none()
    if edge is None:
        return target.follower_count

    was_active = edge.state == FollowState.ACTIVE
    await session.delete(edge)
    if was_active:
        target.follower_count = max(0, target.follower_count - 1)
        actor.following_count = max(0, actor.following_count - 1)

    await cache.invalidate_user(actor.id, actor.username)
    await cache.invalidate_user(target.id, target.username)
    await cache.delete(cache.KEY_FOLLOWER_IDS.format(user_id=target.id))
    await cache.invalidate_timeline(actor.id)

    # Remove the unfollowed author's posts from the materialised timeline, otherwise the feed
    # keeps showing them until the entries age out.
    from app.models import FeedEntry

    await session.execute(
        delete(FeedEntry).where(FeedEntry.user_id == actor.id, FeedEntry.author_id == target.id)
    )
    return target.follower_count


async def respond_to_request(
    session: AsyncSession, owner: User, request_id: uuid.UUID, *, accept: bool
) -> None:
    edge = await session.get(Follow, request_id)
    if edge is None or edge.followee_id != owner.id or edge.state != FollowState.PENDING:
        raise NotFound("Follow request not found")

    if accept:
        edge.state = FollowState.ACTIVE
        edge.accepted_at = utcnow()
        owner.follower_count += 1
        follower = await session.get(User, edge.follower_id)
        if follower is not None:
            follower.following_count += 1
            await cache.invalidate_user(follower.id, follower.username)

        from app.services import notifier

        await notifier.create(
            session,
            user_id=edge.follower_id,
            actor_id=owner.id,
            kind=NotificationKind.FOLLOW_ACCEPTED,
            target_type="user",
            target_id=owner.id,
            deep_link=f"/{owner.username}",
        )
        await cache.invalidate_timeline(edge.follower_id)
    else:
        await session.delete(edge)

    await cache.invalidate_user(owner.id, owner.username)


async def remove_follower(session: AsyncSession, owner: User, follower_id: uuid.UUID) -> None:
    result = await session.execute(
        select(Follow).where(Follow.follower_id == follower_id, Follow.followee_id == owner.id)
    )
    edge = result.scalar_one_or_none()
    if edge is None:
        raise NotFound("That user is not following you")
    if edge.state == FollowState.ACTIVE:
        owner.follower_count = max(0, owner.follower_count - 1)
        follower = await session.get(User, follower_id)
        if follower is not None:
            follower.following_count = max(0, follower.following_count - 1)
    await session.delete(edge)
    await cache.invalidate_user(owner.id, owner.username)


async def follower_ids(session: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Cached follower ID list, used by fan-out and realtime broadcast."""
    key = cache.KEY_FOLLOWER_IDS.format(user_id=user_id)
    cached_ids = await cache.get_json(key)
    if cached_ids is not None:
        return [uuid.UUID(value) for value in cached_ids]

    result = await session.execute(
        select(Follow.follower_id).where(
            Follow.followee_id == user_id, Follow.state == FollowState.ACTIVE
        )
    )
    ids = list(result.scalars().all())
    await cache.set_json(key, [str(value) for value in ids], cache.TTL_TIMELINE)
    return ids


async def mutual_followers(
    session: AsyncSession, viewer_id: uuid.UUID, other_id: uuid.UUID, limit: int = 12
) -> list[User]:
    """People the viewer follows who also follow ``other`` — the "followed by X" line."""
    mine = select(Follow.followee_id).where(
        Follow.follower_id == viewer_id, Follow.state == FollowState.ACTIVE
    )
    theirs = select(Follow.follower_id).where(
        Follow.followee_id == other_id, Follow.state == FollowState.ACTIVE
    )
    result = await session.execute(
        select(User)
        .where(User.id.in_(mine), User.id.in_(theirs), User.deleted_at.is_(None))
        .order_by(User.follower_count.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


# --------------------------------------------------------------------- block / mute
async def block(session: AsyncSession, actor: User, target: User) -> None:
    if actor.id == target.id:
        raise BadRequest("You cannot block yourself", code="self_block")

    existing = await session.execute(
        select(Block).where(Block.blocker_id == actor.id, Block.blocked_id == target.id)
    )
    if existing.scalar_one_or_none() is None:
        session.add(Block(blocker_id=actor.id, blocked_id=target.id))

    # Sever the relationship in both directions.
    for follower, followee in ((actor, target), (target, actor)):
        result = await session.execute(
            select(Follow).where(
                Follow.follower_id == follower.id, Follow.followee_id == followee.id
            )
        )
        edge = result.scalar_one_or_none()
        if edge is not None:
            if edge.state == FollowState.ACTIVE:
                followee.follower_count = max(0, followee.follower_count - 1)
                follower.following_count = max(0, follower.following_count - 1)
            await session.delete(edge)

    from app.models import FeedEntry

    await session.execute(
        delete(FeedEntry).where(
            or_(
                (FeedEntry.user_id == actor.id) & (FeedEntry.author_id == target.id),
                (FeedEntry.user_id == target.id) & (FeedEntry.author_id == actor.id),
            )
        )
    )
    await session.execute(
        delete(CloseFriend).where(
            or_(
                (CloseFriend.user_id == actor.id) & (CloseFriend.friend_id == target.id),
                (CloseFriend.user_id == target.id) & (CloseFriend.friend_id == actor.id),
            )
        )
    )

    await cache.invalidate_timeline(actor.id)
    await cache.invalidate_timeline(target.id)
    await cache.invalidate_user(actor.id, actor.username)
    await cache.invalidate_user(target.id, target.username)
    await audit.record(
        session, actor_id=actor.id, action="user.blocked", target_type="user", target_id=target.id
    )


async def unblock(session: AsyncSession, actor: User, target_id: uuid.UUID) -> None:
    await session.execute(
        delete(Block).where(Block.blocker_id == actor.id, Block.blocked_id == target_id)
    )
    await audit.record(
        session, actor_id=actor.id, action="user.unblocked", target_type="user", target_id=target_id
    )


async def mute(session: AsyncSession, actor: User, target_id: uuid.UUID, scope: MuteScope) -> None:
    if actor.id == target_id:
        raise BadRequest("You cannot mute yourself", code="self_mute")
    result = await session.execute(
        select(Mute).where(Mute.user_id == actor.id, Mute.muted_id == target_id)
    )
    existing = result.scalar_one_or_none()
    if existing is None:
        session.add(Mute(user_id=actor.id, muted_id=target_id, scope=scope))
    else:
        existing.scope = scope
    await cache.invalidate_timeline(actor.id)


async def unmute(session: AsyncSession, actor: User, target_id: uuid.UUID) -> None:
    await session.execute(delete(Mute).where(Mute.user_id == actor.id, Mute.muted_id == target_id))
    await cache.invalidate_timeline(actor.id)


async def restrict(session: AsyncSession, actor: User, target_id: uuid.UUID) -> None:
    if actor.id == target_id:
        raise BadRequest("You cannot restrict yourself", code="self_restrict")
    result = await session.execute(
        select(Restriction).where(
            Restriction.user_id == actor.id, Restriction.restricted_id == target_id
        )
    )
    if result.scalar_one_or_none() is None:
        session.add(Restriction(user_id=actor.id, restricted_id=target_id))


async def unrestrict(session: AsyncSession, actor: User, target_id: uuid.UUID) -> None:
    await session.execute(
        delete(Restriction).where(
            Restriction.user_id == actor.id, Restriction.restricted_id == target_id
        )
    )


async def is_restricted(session: AsyncSession, owner_id: uuid.UUID, other_id: uuid.UUID) -> bool:
    result = await session.execute(
        select(Restriction.id)
        .where(Restriction.user_id == owner_id, Restriction.restricted_id == other_id)
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def set_close_friends(session: AsyncSession, owner: User, friend_ids: list[uuid.UUID]) -> int:
    """Replace the list wholesale — the UI is a multi-select, so this matches the mental model."""
    unique = [fid for fid in dict.fromkeys(friend_ids) if fid != owner.id]
    if len(unique) > settings.MAX_CLOSE_FRIENDS:
        raise ValidationFailed(f"At most {settings.MAX_CLOSE_FRIENDS} close friends")

    await session.execute(delete(CloseFriend).where(CloseFriend.user_id == owner.id))
    if unique:
        valid = await session.execute(
            select(User.id).where(User.id.in_(unique), User.deleted_at.is_(None))
        )
        rows = [{"user_id": owner.id, "friend_id": fid} for fid in valid.scalars().all()]
        if rows:
            await session.execute(insert(CloseFriend), rows)
        return len(rows)
    return 0


# --------------------------------------------------------------------- reconciliation
async def reconcile_counters(session: AsyncSession, user_id: uuid.UUID) -> dict[str, int]:
    """Recompute denormalised counters from source-of-truth rows.

    Run nightly for a rolling slice of accounts, and on demand for an account whose numbers
    look wrong. This is the safety net that lets us keep the fast path denormalised.
    """
    from app.models import Post, PostState

    followers = await session.scalar(
        select(func.count())
        .select_from(Follow)
        .where(Follow.followee_id == user_id, Follow.state == FollowState.ACTIVE)
    )
    following = await session.scalar(
        select(func.count())
        .select_from(Follow)
        .where(Follow.follower_id == user_id, Follow.state == FollowState.ACTIVE)
    )
    posts = await session.scalar(
        select(func.count())
        .select_from(Post)
        .where(
            Post.author_id == user_id,
            Post.deleted_at.is_(None),
            Post.state == PostState.PUBLISHED,
        )
    )
    await session.execute(
        update(User)
        .where(User.id == user_id)
        .values(
            follower_count=followers or 0,
            following_count=following or 0,
            post_count=posts or 0,
        )
    )
    return {
        "follower_count": followers or 0,
        "following_count": following or 0,
        "post_count": posts or 0,
    }
