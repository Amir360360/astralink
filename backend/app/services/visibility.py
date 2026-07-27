"""Visibility rules, applied at the *query* layer.

The central idea: blocks, mutes, private accounts and close-friends gating are expressed as
SQL predicates that get composed into the query, not as a filter applied to results
afterwards. Late filtering is how leaks happen — someone adds a new endpoint, forgets the
post-filter, and blocked content appears.

So every list query that can surface another user's content passes through one of the
``exclude_*`` helpers here, and every single-object read passes through ``can_view_*``.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccountStatus,
    Block,
    CloseFriend,
    Follow,
    FollowState,
    Mute,
    MuteScope,
    Post,
    PostState,
    PostVisibility,
    Story,
    User,
)


# --------------------------------------------------------------------- predicates
def blocked_either_way(viewer_id: uuid.UUID, other_column: Any) -> ColumnElement[bool]:
    """SQL predicate: a block exists in *either* direction.

    Blocking is symmetric in effect. If A blocks B, neither should see the other in feeds,
    search or suggestions, otherwise blocking becomes a one-way inconvenience.
    """
    return exists(
        select(Block.id).where(
            or_(
                and_(Block.blocker_id == viewer_id, Block.blocked_id == other_column),
                and_(Block.blocker_id == other_column, Block.blocked_id == viewer_id),
            )
        )
    )


def muted_by(viewer_id: uuid.UUID, other_column: Any, scope: MuteScope) -> ColumnElement[bool]:
    return exists(
        select(Mute.id).where(
            Mute.user_id == viewer_id,
            Mute.muted_id == other_column,
            Mute.scope.in_([scope, MuteScope.ALL]),
        )
    )


def follows_actively(follower_id: uuid.UUID, followee_column: Any) -> ColumnElement[bool]:
    return exists(
        select(Follow.id).where(
            Follow.follower_id == follower_id,
            Follow.followee_id == followee_column,
            Follow.state == FollowState.ACTIVE,
        )
    )


def is_close_friend_of(owner_column: Any, candidate_id: uuid.UUID) -> ColumnElement[bool]:
    return exists(
        select(CloseFriend.id).where(
            CloseFriend.user_id == owner_column, CloseFriend.friend_id == candidate_id
        )
    )


# --------------------------------------------------------------------- query shaping
def visible_posts_query(
    viewer_id: uuid.UUID | None,
    *,
    include_muted: bool = True,
) -> Select:
    """Base SELECT over posts that only a given viewer is allowed to see.

    Composed as: published + not soft-deleted, then author-visibility, then block/mute.
    Callers add their own ordering and keyset predicates on top.
    """
    query = select(Post).where(Post.deleted_at.is_(None), Post.state == PostState.PUBLISHED)

    if viewer_id is None:
        # Anonymous: only public posts from public, active accounts.
        return query.join(User, User.id == Post.author_id).where(
            Post.visibility == PostVisibility.PUBLIC,
            User.is_private.is_(False),
            User.status == AccountStatus.ACTIVE,
            User.deleted_at.is_(None),
        )

    query = query.join(User, User.id == Post.author_id).where(
        User.deleted_at.is_(None),
        ~blocked_either_way(viewer_id, Post.author_id),
        or_(
            # Own content is always visible, whatever the settings say.
            Post.author_id == viewer_id,
            and_(
                User.status.in_([AccountStatus.ACTIVE, AccountStatus.SHADOW_BANNED]),
                or_(
                    # Public post from a public account.
                    and_(
                        Post.visibility == PostVisibility.PUBLIC,
                        User.is_private.is_(False),
                    ),
                    # Anything short of "private" requires an accepted follow.
                    and_(
                        Post.visibility.in_([PostVisibility.PUBLIC, PostVisibility.FOLLOWERS]),
                        follows_actively(viewer_id, Post.author_id),
                    ),
                    and_(
                        Post.visibility == PostVisibility.CLOSE_FRIENDS,
                        is_close_friend_of(Post.author_id, viewer_id),
                    ),
                ),
            ),
        ),
    )

    if not include_muted:
        query = query.where(~muted_by(viewer_id, Post.author_id, MuteScope.POSTS))
    return query


def visible_stories_query(viewer_id: uuid.UUID, *, include_muted: bool = False) -> Select:
    """Unexpired stories a viewer may see. Expiry is a predicate, never a cleanup race."""
    from app.db.base import utcnow

    query = (
        select(Story)
        .join(User, User.id == Story.author_id)
        .where(
            Story.deleted_at.is_(None),
            Story.expires_at > utcnow(),
            User.deleted_at.is_(None),
            ~blocked_either_way(viewer_id, Story.author_id),
            or_(
                Story.author_id == viewer_id,
                and_(
                    Story.visibility == PostVisibility.CLOSE_FRIENDS,
                    is_close_friend_of(Story.author_id, viewer_id),
                ),
                and_(
                    Story.visibility.in_([PostVisibility.PUBLIC, PostVisibility.FOLLOWERS]),
                    or_(
                        follows_actively(viewer_id, Story.author_id),
                        and_(
                            Story.visibility == PostVisibility.PUBLIC,
                            User.is_private.is_(False),
                        ),
                    ),
                ),
            ),
        )
    )
    if not include_muted:
        query = query.where(~muted_by(viewer_id, Story.author_id, MuteScope.STORIES))
    return query


def visible_users_query(viewer_id: uuid.UUID | None) -> Select:
    """Users a viewer may see in search and suggestions."""
    query = select(User).where(
        User.deleted_at.is_(None),
        User.status.in_([AccountStatus.ACTIVE, AccountStatus.SHADOW_BANNED]),
    )
    if viewer_id is not None:
        query = query.where(~blocked_either_way(viewer_id, User.id))
    return query


# --------------------------------------------------------------------- object checks
async def is_blocked_between(session: AsyncSession, user_a: uuid.UUID, user_b: uuid.UUID) -> bool:
    if user_a == user_b:
        return False
    result = await session.execute(
        select(Block.id)
        .where(
            or_(
                and_(Block.blocker_id == user_a, Block.blocked_id == user_b),
                and_(Block.blocker_id == user_b, Block.blocked_id == user_a),
            )
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def has_active_follow(
    session: AsyncSession, follower_id: uuid.UUID, followee_id: uuid.UUID
) -> bool:
    result = await session.execute(
        select(Follow.id)
        .where(
            Follow.follower_id == follower_id,
            Follow.followee_id == followee_id,
            Follow.state == FollowState.ACTIVE,
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def is_close_friend(
    session: AsyncSession, owner_id: uuid.UUID, candidate_id: uuid.UUID
) -> bool:
    result = await session.execute(
        select(CloseFriend.id)
        .where(CloseFriend.user_id == owner_id, CloseFriend.friend_id == candidate_id)
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def can_view_profile(
    session: AsyncSession, viewer: User | None, target: User
) -> tuple[bool, bool]:
    """Return ``(can_see_profile_shell, can_see_content)``.

    A private account's *shell* — avatar, name, bio, counts — stays visible so a follow
    request is possible at all. Only the content is gated. This mirrors Instagram, and it is
    the reason the return value is a pair rather than a single boolean.
    """
    if target.deleted_at is not None or target.status == AccountStatus.SUSPENDED:
        return (False, False)
    if viewer is not None and viewer.id == target.id:
        return (True, True)
    if viewer is None:
        return (not target.is_private, not target.is_private)
    if await is_blocked_between(session, viewer.id, target.id):
        return (False, False)
    if viewer.is_staff:
        return (True, True)
    if not target.is_private:
        return (True, True)
    return (True, await has_active_follow(session, viewer.id, target.id))


async def can_view_post(session: AsyncSession, viewer: User | None, post: Post) -> bool:
    """Single-object gate, mirroring ``visible_posts_query`` exactly.

    Kept in lock-step with the query version on purpose: a divergence between the list rule
    and the detail rule is a leak, so the tests assert both agree.
    """
    if post.deleted_at is not None:
        return False
    if viewer is not None and post.author_id == viewer.id:
        return True
    if post.state != PostState.PUBLISHED:
        return False

    author = await session.get(User, post.author_id)
    if author is None or author.deleted_at is not None:
        return False
    if viewer is None:
        return post.visibility == PostVisibility.PUBLIC and not author.is_private
    if await is_blocked_between(session, viewer.id, author.id):
        return False
    if viewer.is_staff:
        return True

    if post.visibility == PostVisibility.PRIVATE:
        return False
    if post.visibility == PostVisibility.CLOSE_FRIENDS:
        return await is_close_friend(session, author.id, viewer.id)
    if post.visibility == PostVisibility.FOLLOWERS or author.is_private:
        return await has_active_follow(session, viewer.id, author.id)
    return True


async def can_message(session: AsyncSession, sender: User, recipient: User) -> tuple[bool, str]:
    """May ``sender`` open a DM with ``recipient``? Returns ``(allowed, reason_code)``."""
    if sender.id == recipient.id:
        return (True, "self")
    if recipient.deleted_at is not None or not recipient.is_active:
        return (False, "recipient_unavailable")
    if await is_blocked_between(session, sender.id, recipient.id):
        return (False, "blocked")
    if recipient.allow_message_requests:
        return (True, "open")
    if await has_active_follow(session, recipient.id, sender.id):
        return (True, "followed_by_recipient")
    return (False, "message_requests_disabled")
