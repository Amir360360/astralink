"""Object-level permission checks.

Every one of these functions *fetches and authorises together*, then returns the object. That
pairing is the whole point (ARCHITECTURE D11): a handler cannot accidentally load a row
without checking access, because the only convenient way to load it is through a function
that checks. IDOR then requires actively going around the helper rather than merely
forgetting to add a check.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    Blocked,
    Conflict,
    NotFound,
    PermissionDenied,
    PrivateAccount,
    SlowMode,
)
from app.db.base import utcnow
from app.models import (
    Chat,
    ChatKind,
    ChatMember,
    ChatMemberRole,
    Comment,
    Media,
    Message,
    Post,
    Story,
    User,
)
from app.services import visibility


# --------------------------------------------------------------------- users
async def get_user_or_404(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None or user.deleted_at is not None:
        raise NotFound("User not found")
    return user


async def get_user_by_username_or_404(session: AsyncSession, username: str) -> User:
    result = await session.execute(
        select(User).where(User.username_lower == username.lower(), User.deleted_at.is_(None))
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise NotFound("User not found")
    return user


async def require_profile_access(session: AsyncSession, viewer: User | None, target: User) -> bool:
    """Assert the profile shell is viewable; return whether *content* is viewable too."""
    shell_visible, content_visible = await visibility.can_view_profile(session, viewer, target)
    if not shell_visible:
        raise NotFound("User not found")
    return content_visible


async def require_content_access(session: AsyncSession, viewer: User | None, target: User) -> None:
    content_visible = await require_profile_access(session, viewer, target)
    if not content_visible:
        raise PrivateAccount()


async def require_not_blocked(session: AsyncSession, actor: User, other: User) -> None:
    if await visibility.is_blocked_between(session, actor.id, other.id):
        raise Blocked()


# --------------------------------------------------------------------- posts
async def get_post_for_viewer(
    session: AsyncSession, post_id: uuid.UUID, viewer: User | None
) -> Post:
    post = await session.get(Post, post_id)
    if post is None or post.deleted_at is not None:
        raise NotFound("Post not found")
    if not await visibility.can_view_post(session, viewer, post):
        raise NotFound("Post not found")  # 404 rather than 403: do not confirm existence
    return post


async def get_own_post(session: AsyncSession, post_id: uuid.UUID, actor: User) -> Post:
    post = await session.get(Post, post_id)
    if post is None or post.deleted_at is not None:
        raise NotFound("Post not found")
    if post.author_id != actor.id and not actor.is_staff:
        raise PermissionDenied("Only the author can modify this post")
    return post


async def get_comment_for_actor(
    session: AsyncSession, comment_id: uuid.UUID, actor: User, *, require_write: bool = False
) -> Comment:
    comment = await session.get(Comment, comment_id)
    if comment is None or comment.deleted_at is not None:
        raise NotFound("Comment not found")
    post = await get_post_for_viewer(session, comment.post_id, actor)
    # The post owner may delete any comment on their post, but not edit it.
    if (
        require_write
        and comment.author_id != actor.id
        and post.author_id != actor.id
        and not actor.is_staff
    ):
        raise PermissionDenied("You cannot modify this comment")
    return comment


async def get_story_for_viewer(session: AsyncSession, story_id: uuid.UUID, viewer: User) -> Story:
    story = await session.get(Story, story_id)
    if story is None or story.deleted_at is not None:
        raise NotFound("Story not found")
    if story.author_id == viewer.id:
        return story
    if story.is_expired:
        raise NotFound("Story has expired")
    # Reuse the list-level rule so the two cannot diverge.
    result = await session.execute(
        visibility.visible_stories_query(viewer.id, include_muted=True).where(Story.id == story_id)
    )
    if result.scalars().first() is None:
        raise NotFound("Story not found")
    return story


async def get_own_media(session: AsyncSession, media_id: uuid.UUID, actor: User) -> Media:
    media = await session.get(Media, media_id)
    if media is None:
        raise NotFound("Media not found")
    if media.owner_id != actor.id and not actor.is_staff:
        raise PermissionDenied("This media does not belong to you")
    return media


# --------------------------------------------------------------------- chats
async def get_chat_membership(
    session: AsyncSession, chat_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[Chat, ChatMember]:
    """Load a chat *and* the caller's membership, or 404.

    Returning both in one call is deliberate: nearly every chat operation needs the
    membership to decide permissions, and fetching them separately invites the pattern where
    the chat is loaded but the membership check is skipped.
    """
    chat = await session.get(Chat, chat_id)
    if chat is None or chat.deleted_at is not None:
        raise NotFound("Chat not found")
    result = await session.execute(
        select(ChatMember).where(ChatMember.chat_id == chat_id, ChatMember.user_id == user_id)
    )
    member = result.scalar_one_or_none()
    if member is None or not member.is_active:
        # A public channel is readable without membership; anything else is not.
        if chat.kind == ChatKind.CHANNEL and chat.is_public:
            return chat, _pseudo_subscriber(chat_id, user_id)
        raise NotFound("Chat not found")
    if member.banned_until and member.banned_until > utcnow():
        raise PermissionDenied("You are banned from this chat")
    return chat, member


def _pseudo_subscriber(chat_id: uuid.UUID, user_id: uuid.UUID) -> ChatMember:
    """A read-only, unsaved membership for public-channel lurkers.

    Not persisted: creating a row for every anonymous channel reader would be a write on a
    read path, and the object exists only so downstream permission code has one shape to
    reason about.
    """
    member = ChatMember(chat_id=chat_id, user_id=user_id, role=ChatMemberRole.MEMBER)
    member.permission_overrides = {
        "send_messages": False,
        "send_media": False,
        "add_members": False,
    }
    return member


def require_chat_permission(chat: Chat, member: ChatMember, permission: str) -> None:
    permissions = member.effective_permissions(chat.default_permissions)
    if not permissions.get(permission, False):
        raise PermissionDenied(f"You are not allowed to {permission.replace('_', ' ')} here")


def require_admin_right(chat: Chat, member: ChatMember, right: str) -> None:
    if member.role == ChatMemberRole.OWNER:
        return
    if member.role != ChatMemberRole.ADMIN:
        raise PermissionDenied("Administrator rights required")
    if not (member.admin_rights or {}).get(right, False):
        raise PermissionDenied(f"Missing administrator right: {right}")


def require_owner(member: ChatMember) -> None:
    if member.role != ChatMemberRole.OWNER:
        raise PermissionDenied("Only the chat owner can do this")


async def require_can_send(session: AsyncSession, chat: Chat, member: ChatMember) -> None:
    """Posting rules: channel broadcast, restrictions, and slow mode."""
    if chat.kind == ChatKind.CHANNEL and chat.is_broadcast and not member.is_admin:
        raise PermissionDenied("Only administrators can post in this channel")
    if member.restricted_until and member.restricted_until > utcnow():
        raise PermissionDenied("You are temporarily restricted in this chat")
    require_chat_permission(chat, member, "send_messages")

    if chat.slow_mode_seconds > 0 and not member.is_admin and member.last_message_sent_at:
        elapsed = (utcnow() - member.last_message_sent_at).total_seconds()
        if elapsed < chat.slow_mode_seconds:
            raise SlowMode(retry_after=int(chat.slow_mode_seconds - elapsed) + 1)


async def get_message_for_actor(
    session: AsyncSession, message_id: uuid.UUID, actor: User, *, require_author: bool = False
) -> tuple[Message, Chat, ChatMember]:
    message = await session.get(Message, message_id)
    if message is None:
        raise NotFound("Message not found")
    chat, member = await get_chat_membership(session, message.chat_id, actor.id)
    if (
        require_author
        and message.sender_id != actor.id
        and not (member.is_admin and (member.admin_rights or {}).get("delete_messages"))
    ):
        raise PermissionDenied("You cannot modify this message")
    return message, chat, member


# --------------------------------------------------------------------- staff
def require_staff(actor: User) -> None:
    if not actor.is_staff:
        raise PermissionDenied("Staff access required")


def require_self_or_staff(actor: User, subject_id: uuid.UUID) -> None:
    if actor.id != subject_id and not actor.is_staff:
        raise PermissionDenied("You may only act on your own account")


def assert_no_conflict(existing: Any, message: str) -> None:
    if existing is not None:
        raise Conflict(message)
