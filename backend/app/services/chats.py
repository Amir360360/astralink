"""Chats, groups, channels: creation, membership, invites, topics, per-user state.

The chat *list* is the query that matters most — it runs on every app open, for every user. It
is built to be a single join over ``chat_members`` (the covering index from migration 0002),
plus one batched lookup for last messages and one for direct-chat peers. Three queries, no
matter how many chats.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import Select, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import BadRequest, Conflict, NotFound, PermissionDenied
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models import (
    DEFAULT_ADMIN_RIGHTS,
    DEFAULT_GROUP_PERMISSIONS,
    Chat,
    ChatFolder,
    ChatKind,
    ChatMember,
    ChatMemberRole,
    ChatTopic,
    InviteLink,
    JoinRequest,
    Media,
    MediaState,
    Message,
    MessageKind,
    NotificationKind,
    User,
)
from app.services import cache, notifier, visibility
from app.utils.ids import short_code, uuid7

logger = get_logger("chats")

MESSAGE_PREVIEWS: dict[MessageKind, str] = {
    MessageKind.PHOTO: "Photo",
    MessageKind.VIDEO: "Video",
    MessageKind.VOICE: "Voice message",
    MessageKind.VIDEO_NOTE: "Video message",
    MessageKind.FILE: "File",
    MessageKind.STICKER: "Sticker",
    MessageKind.GIF: "GIF",
    MessageKind.ALBUM: "Album",
    MessageKind.LOCATION: "Location",
    MessageKind.CONTACT: "Contact",
    MessageKind.POLL: "Poll",
    MessageKind.CALL: "Call",
    MessageKind.POST_SHARE: "Shared a post",
    MessageKind.STORY_REPLY: "Replied to a story",
}


def preview_for(message: Message) -> str:
    if message.body:
        return message.body[:120]
    return MESSAGE_PREVIEWS.get(message.kind, "Message")


# --------------------------------------------------------------------- creation
async def open_direct_chat(session: AsyncSession, actor: User, peer: User) -> tuple[Chat, bool]:
    """Find or create the 1:1 chat between two users. Returns ``(chat, created)``.

    The ``dm_key`` is a sorted pair, so ``(A,B)`` and ``(B,A)`` collide on the unique index and
    two people opening a DM simultaneously cannot create two chats.
    """
    allowed, reason = await visibility.can_message(session, actor, peer)
    if not allowed:
        raise PermissionDenied("You cannot message this account", code=reason)

    dm_key = Chat.make_dm_key(actor.id, peer.id)
    existing = await session.execute(select(Chat).where(Chat.dm_key == dm_key))
    chat = existing.scalar_one_or_none()
    if chat is not None:
        # Re-activate the caller's membership if they had left.
        member_result = await session.execute(
            select(ChatMember).where(ChatMember.chat_id == chat.id, ChatMember.user_id == actor.id)
        )
        member = member_result.scalar_one_or_none()
        if member is None:
            session.add(_new_member(chat.id, actor.id, ChatMemberRole.MEMBER))
        elif member.role == ChatMemberRole.LEFT:
            member.role = ChatMemberRole.MEMBER
            member.left_at = None
        return chat, False

    chat = Chat(
        id=uuid7(),
        kind=ChatKind.DIRECT,
        dm_key=dm_key,
        creator_id=actor.id,
        member_count=2,
        default_permissions=dict(DEFAULT_GROUP_PERMISSIONS),
    )
    session.add(chat)
    await session.flush()
    session.add(_new_member(chat.id, actor.id, ChatMemberRole.MEMBER))
    session.add(_new_member(chat.id, peer.id, ChatMemberRole.MEMBER))
    await session.flush()
    await cache.invalidate_chat_list(actor.id, peer.id)
    return chat, True


def _new_member(
    chat_id: uuid.UUID,
    user_id: uuid.UUID,
    role: ChatMemberRole,
    *,
    invited_by: uuid.UUID | None = None,
) -> ChatMember:
    return ChatMember(
        chat_id=chat_id,
        user_id=user_id,
        role=role,
        admin_rights=dict(DEFAULT_ADMIN_RIGHTS) if role == ChatMemberRole.OWNER else {},
        invited_by_id=invited_by,
        joined_at=utcnow(),
    )


async def create_group(
    session: AsyncSession,
    creator: User,
    *,
    title: str,
    about: str = "",
    member_ids: list[uuid.UUID] | None = None,
    photo_media_id: uuid.UUID | None = None,
    is_forum: bool = False,
) -> Chat:
    chat = Chat(
        id=uuid7(),
        kind=ChatKind.GROUP,
        title=title[:128],
        about=about[:1000],
        creator_id=creator.id,
        is_forum=is_forum,
        photo_media_id=await _validated_photo(session, creator, photo_media_id),
        default_permissions=dict(DEFAULT_GROUP_PERMISSIONS),
        member_count=1,
    )
    session.add(chat)
    await session.flush()
    session.add(_new_member(chat.id, creator.id, ChatMemberRole.OWNER))

    if is_forum:
        session.add(
            ChatTopic(
                chat_id=chat.id,
                title="General",
                icon_emoji="💬",
                creator_id=creator.id,
                is_general=True,
                is_pinned=True,
            )
        )

    if member_ids:
        await add_members(session, chat, creator, member_ids, notify=True)

    await session.flush()
    await cache.invalidate_chat_list(creator.id)
    return chat


async def create_channel(
    session: AsyncSession,
    creator: User,
    *,
    title: str,
    about: str = "",
    username: str | None = None,
    is_public: bool = True,
    photo_media_id: uuid.UUID | None = None,
) -> Chat:
    if username:
        clash = await session.execute(
            select(Chat.id).where(func.lower(Chat.username) == username.lower())
        )
        if clash.scalar_one_or_none() is not None:
            raise Conflict("That channel username is taken")
        reserved = await session.execute(
            select(User.id).where(User.username_lower == username.lower())
        )
        if reserved.scalar_one_or_none() is not None:
            raise Conflict("That username belongs to an account")

    chat = Chat(
        id=uuid7(),
        kind=ChatKind.CHANNEL,
        title=title[:128],
        about=about[:1000],
        username=username,
        is_public=is_public,
        is_broadcast=True,
        creator_id=creator.id,
        photo_media_id=await _validated_photo(session, creator, photo_media_id),
        default_permissions={**DEFAULT_GROUP_PERMISSIONS, "send_messages": False},
        member_count=1,
    )
    session.add(chat)
    await session.flush()
    session.add(_new_member(chat.id, creator.id, ChatMemberRole.OWNER))
    await session.flush()
    await cache.invalidate_chat_list(creator.id)
    return chat


async def _validated_photo(
    session: AsyncSession, owner: User, media_id: uuid.UUID | None
) -> uuid.UUID | None:
    if media_id is None:
        return None
    media = await session.get(Media, media_id)
    if media is None or media.owner_id != owner.id or media.state != MediaState.READY:
        raise BadRequest("Chat photo media is not available", code="media_unavailable")
    return media_id


# --------------------------------------------------------------------- membership
async def add_members(
    session: AsyncSession,
    chat: Chat,
    actor: User,
    user_ids: list[uuid.UUID],
    *,
    notify: bool = True,
) -> int:
    if chat.kind == ChatKind.DIRECT:
        raise BadRequest("You cannot add members to a direct chat", code="direct_chat")
    if chat.member_count + len(user_ids) > settings.MAX_GROUP_MEMBERS:
        raise BadRequest("This chat is full", code="chat_full")

    candidates = [uid for uid in dict.fromkeys(user_ids) if uid != actor.id]
    if not candidates:
        return 0

    valid = await session.execute(
        select(User).where(User.id.in_(candidates), User.deleted_at.is_(None))
    )
    users = list(valid.scalars().all())

    existing = await session.execute(
        select(ChatMember).where(
            ChatMember.chat_id == chat.id, ChatMember.user_id.in_([u.id for u in users])
        )
    )
    by_user = {m.user_id: m for m in existing.scalars().all()}

    added = 0
    for user in users:
        # Adding someone who blocked you would let blocking be bypassed via group invites.
        if await visibility.is_blocked_between(session, actor.id, user.id):
            continue
        member = by_user.get(user.id)
        if member is None:
            session.add(_new_member(chat.id, user.id, ChatMemberRole.MEMBER, invited_by=actor.id))
            added += 1
        elif member.role in (ChatMemberRole.LEFT,):
            member.role = ChatMemberRole.MEMBER
            member.left_at = None
            member.joined_at = utcnow()
            added += 1
        elif member.role == ChatMemberRole.BANNED:
            continue

        if notify:
            await notifier.create(
                session,
                user_id=user.id,
                actor_id=actor.id,
                kind=NotificationKind.CHAT_INVITE,
                target_type="chat",
                target_id=chat.id,
                body=f"added you to {chat.title}",
                deep_link=f"/chats/{chat.id}",
            )

    chat.member_count += added
    await session.flush()
    await cache.invalidate_chat_list(*[u.id for u in users], actor.id)
    if added:
        await _service_message(
            session, chat, actor, f"{actor.display_name or actor.username} added {added} member(s)"
        )
    return added


async def remove_member(session: AsyncSession, chat: Chat, actor: User, user_id: uuid.UUID) -> None:
    result = await session.execute(
        select(ChatMember).where(ChatMember.chat_id == chat.id, ChatMember.user_id == user_id)
    )
    member = result.scalar_one_or_none()
    if member is None or not member.is_active:
        raise NotFound("That user is not in this chat")
    if member.role == ChatMemberRole.OWNER:
        raise PermissionDenied("The owner cannot be removed")

    member.role = ChatMemberRole.LEFT
    member.left_at = utcnow()
    chat.member_count = max(0, chat.member_count - 1)
    await cache.invalidate_chat_list(user_id, actor.id)


async def leave_chat(session: AsyncSession, chat: Chat, member: ChatMember, actor: User) -> None:
    if member.role == ChatMemberRole.OWNER and chat.kind != ChatKind.DIRECT:
        # Hand ownership to the longest-serving admin, or the oldest member.
        successor = await session.execute(
            select(ChatMember)
            .where(
                ChatMember.chat_id == chat.id,
                ChatMember.user_id != actor.id,
                ChatMember.role.in_([ChatMemberRole.ADMIN, ChatMemberRole.MEMBER]),
            )
            .order_by((ChatMember.role == ChatMemberRole.ADMIN).desc(), ChatMember.joined_at.asc())
            .limit(1)
        )
        heir = successor.scalar_one_or_none()
        if heir is not None:
            heir.role = ChatMemberRole.OWNER
            heir.admin_rights = dict(DEFAULT_ADMIN_RIGHTS)
        else:
            chat.soft_delete()

    member.role = ChatMemberRole.LEFT
    member.left_at = utcnow()
    chat.member_count = max(0, chat.member_count - 1)
    await cache.invalidate_chat_list(actor.id)
    await _service_message(
        session, chat, actor, f"{actor.display_name or actor.username} left the chat"
    )


async def ban_member(
    session: AsyncSession,
    chat: Chat,
    actor: User,
    user_id: uuid.UUID,
    *,
    duration_minutes: int | None,
) -> None:
    result = await session.execute(
        select(ChatMember).where(ChatMember.chat_id == chat.id, ChatMember.user_id == user_id)
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise NotFound("That user is not in this chat")
    if member.role == ChatMemberRole.OWNER:
        raise PermissionDenied("The owner cannot be banned")

    was_active = member.is_active
    member.role = ChatMemberRole.BANNED
    member.banned_until = (
        utcnow() + timedelta(minutes=duration_minutes) if duration_minutes else None
    )
    if was_active:
        chat.member_count = max(0, chat.member_count - 1)
    await cache.invalidate_chat_list(user_id)


async def restrict_member(
    session: AsyncSession, chat: Chat, user_id: uuid.UUID, *, duration_minutes: int
) -> None:
    result = await session.execute(
        select(ChatMember).where(ChatMember.chat_id == chat.id, ChatMember.user_id == user_id)
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise NotFound("That user is not in this chat")
    if member.role == ChatMemberRole.OWNER:
        raise PermissionDenied("The owner cannot be restricted")
    member.role = ChatMemberRole.RESTRICTED
    member.restricted_until = utcnow() + timedelta(minutes=duration_minutes)


async def update_member(
    session: AsyncSession,
    chat: Chat,
    actor: User,
    user_id: uuid.UUID,
    *,
    role: str | None = None,
    custom_title: str | None = None,
    admin_rights: dict | None = None,
    permission_overrides: dict | None = None,
) -> ChatMember:
    result = await session.execute(
        select(ChatMember).where(ChatMember.chat_id == chat.id, ChatMember.user_id == user_id)
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise NotFound("That user is not in this chat")
    if member.role == ChatMemberRole.OWNER:
        raise PermissionDenied("The owner's role cannot be changed")

    if role is not None:
        member.role = ChatMemberRole(role)
        if member.role == ChatMemberRole.ADMIN and not member.admin_rights:
            member.admin_rights = dict(DEFAULT_ADMIN_RIGHTS)
        elif member.role != ChatMemberRole.ADMIN:
            member.admin_rights = {}
            member.restricted_until = None

    if custom_title is not None:
        member.custom_title = custom_title[:32] or None
    if admin_rights is not None and member.role == ChatMemberRole.ADMIN:
        # An admin can never grant a right they do not themselves hold.
        actor_member = await session.execute(
            select(ChatMember).where(ChatMember.chat_id == chat.id, ChatMember.user_id == actor.id)
        )
        actor_row = actor_member.scalar_one_or_none()
        actor_rights = (
            dict(DEFAULT_ADMIN_RIGHTS)
            if actor_row and actor_row.role == ChatMemberRole.OWNER
            else (actor_row.admin_rights if actor_row else {})
        )
        member.admin_rights = {
            key: bool(value) and bool(actor_rights.get(key, False))
            for key, value in admin_rights.items()
        }
    if permission_overrides is not None:
        member.permission_overrides = {k: bool(v) for k, v in permission_overrides.items()}
    return member


# --------------------------------------------------------------------- chat list
def chat_list_query(user_id: uuid.UUID, *, archived: bool = False) -> Select:
    return (
        select(Chat, ChatMember)
        .join(ChatMember, ChatMember.chat_id == Chat.id)
        .where(
            ChatMember.user_id == user_id,
            ChatMember.role.not_in([ChatMemberRole.LEFT, ChatMemberRole.BANNED]),
            ChatMember.is_archived.is_(archived),
            Chat.deleted_at.is_(None),
        )
        .order_by(
            ChatMember.is_pinned.desc(),
            func.coalesce(Chat.last_message_at, Chat.created_at).desc(),
            Chat.id.desc(),
        )
    )


async def load_last_messages(session: AsyncSession, chats: list[Chat]) -> dict[uuid.UUID, Message]:
    """One query for every chat's last message.

    ``Chat.last_message_id`` is denormalised precisely so this is an ``IN (...)`` on the
    primary key rather than a correlated ``MAX(seq)`` subquery per chat.
    """
    ids = [chat.last_message_id for chat in chats if chat.last_message_id]
    if not ids:
        return {}
    result = await session.execute(select(Message).where(Message.id.in_(ids)))
    return {message.id: message for message in result.scalars().all()}


async def load_direct_peers(
    session: AsyncSession, chats: list[Chat], viewer_id: uuid.UUID
) -> dict[uuid.UUID, User]:
    """The "other person" for each direct chat, in one query."""
    direct_ids = [chat.id for chat in chats if chat.kind == ChatKind.DIRECT]
    if not direct_ids:
        return {}
    result = await session.execute(
        select(ChatMember.chat_id, User)
        .join(User, User.id == ChatMember.user_id)
        .where(ChatMember.chat_id.in_(direct_ids), ChatMember.user_id != viewer_id)
    )
    return dict(result.tuples().all())


async def total_unread(session: AsyncSession, user_id: uuid.UUID) -> int:
    result = await session.scalar(
        select(func.coalesce(func.sum(ChatMember.unread_count), 0)).where(
            ChatMember.user_id == user_id,
            ChatMember.role.not_in([ChatMemberRole.LEFT, ChatMemberRole.BANNED]),
            or_(ChatMember.mute_forever.is_(False), ChatMember.mute_forever.is_(None)),
        )
    )
    return int(result or 0)


# --------------------------------------------------------------------- settings
async def set_pinned(session: AsyncSession, member: ChatMember, *, pinned: bool) -> None:
    member.is_pinned = pinned
    await cache.invalidate_chat_list(member.user_id)


async def set_archived(session: AsyncSession, member: ChatMember, *, archived: bool) -> None:
    member.is_archived = archived
    await cache.invalidate_chat_list(member.user_id)


async def set_muted(
    session: AsyncSession, member: ChatMember, *, duration_minutes: int | None
) -> None:
    if duration_minutes is None:
        member.mute_forever = True
        member.muted_until = None
    elif duration_minutes == 0:
        member.mute_forever = False
        member.muted_until = None
    else:
        member.mute_forever = False
        member.muted_until = utcnow() + timedelta(minutes=duration_minutes)
    await cache.invalidate_chat_list(member.user_id)


def is_muted(member: ChatMember) -> bool:
    if member.mute_forever:
        return True
    return member.muted_until is not None and member.muted_until > utcnow()


async def save_draft(session: AsyncSession, member: ChatMember, text: str) -> None:
    """Cloud draft, so an unsent message follows you between devices."""
    member.draft_text = text[: settings.MAX_MESSAGE_LENGTH]
    member.draft_updated_at = utcnow()


# --------------------------------------------------------------------- invites
async def create_invite_link(
    session: AsyncSession,
    chat: Chat,
    creator: User,
    *,
    name: str = "",
    expires_in_hours: int | None = None,
    member_limit: int | None = None,
    requires_approval: bool = False,
) -> InviteLink:
    link = InviteLink(
        chat_id=chat.id,
        code=short_code(12),
        creator_id=creator.id,
        name=name[:64],
        expires_at=utcnow() + timedelta(hours=expires_in_hours) if expires_in_hours else None,
        member_limit=member_limit,
        requires_approval=requires_approval,
    )
    session.add(link)
    await session.flush()
    return link


async def join_by_invite(session: AsyncSession, actor: User, code: str) -> tuple[Chat, bool]:
    """Join via an invite link. Returns ``(chat, joined_immediately)``."""
    result = await session.execute(select(InviteLink).where(InviteLink.code == code))
    link = result.scalar_one_or_none()
    if link is None or not link.is_usable:
        raise NotFound("This invite link is no longer valid")

    chat = await session.get(Chat, link.chat_id)
    if chat is None or chat.deleted_at is not None:
        raise NotFound("Chat not found")

    member_result = await session.execute(
        select(ChatMember).where(ChatMember.chat_id == chat.id, ChatMember.user_id == actor.id)
    )
    member = member_result.scalar_one_or_none()
    if member is not None and member.role == ChatMemberRole.BANNED:
        raise PermissionDenied("You are banned from this chat")
    if member is not None and member.is_active:
        return chat, True

    if link.requires_approval or chat.join_requires_approval:
        pending = await session.execute(
            select(JoinRequest).where(
                JoinRequest.chat_id == chat.id,
                JoinRequest.user_id == actor.id,
                JoinRequest.state == "pending",
            )
        )
        if pending.scalar_one_or_none() is None:
            session.add(JoinRequest(chat_id=chat.id, user_id=actor.id, invite_link_id=link.id))
            admins = await session.execute(
                select(ChatMember.user_id).where(
                    ChatMember.chat_id == chat.id,
                    ChatMember.role.in_([ChatMemberRole.OWNER, ChatMemberRole.ADMIN]),
                )
            )
            for admin_id in admins.scalars().all():
                await notifier.create(
                    session,
                    user_id=admin_id,
                    actor_id=actor.id,
                    kind=NotificationKind.JOIN_REQUEST,
                    target_type="chat",
                    target_id=chat.id,
                    deep_link=f"/chats/{chat.id}/requests",
                )
        return chat, False

    if member is None:
        session.add(
            _new_member(chat.id, actor.id, ChatMemberRole.MEMBER, invited_by=link.creator_id)
        )
    else:
        member.role = ChatMemberRole.MEMBER
        member.left_at = None
        member.joined_at = utcnow()

    chat.member_count += 1
    link.use_count += 1
    await session.flush()
    await cache.invalidate_chat_list(actor.id)
    return chat, True


async def decide_join_request(
    session: AsyncSession, chat: Chat, actor: User, user_id: uuid.UUID, *, approve: bool
) -> None:
    result = await session.execute(
        select(JoinRequest).where(
            JoinRequest.chat_id == chat.id,
            JoinRequest.user_id == user_id,
            JoinRequest.state == "pending",
        )
    )
    request = result.scalar_one_or_none()
    if request is None:
        raise NotFound("No pending request from that user")

    request.state = "approved" if approve else "rejected"
    request.decided_at = utcnow()
    request.decided_by_id = actor.id

    if approve:
        session.add(_new_member(chat.id, user_id, ChatMemberRole.MEMBER, invited_by=actor.id))
        chat.member_count += 1
        await cache.invalidate_chat_list(user_id)


# --------------------------------------------------------------------- topics
async def create_topic(
    session: AsyncSession, chat: Chat, creator: User, *, title: str, icon_emoji: str = "💬"
) -> ChatTopic:
    if not chat.is_forum:
        raise BadRequest("Forum mode is not enabled for this chat", code="not_a_forum")
    topic = ChatTopic(
        chat_id=chat.id, title=title[:96], icon_emoji=icon_emoji[:16], creator_id=creator.id
    )
    session.add(topic)
    await session.flush()
    return topic


# --------------------------------------------------------------------- folders
async def create_folder(session: AsyncSession, owner: User, payload: dict) -> ChatFolder:
    position = await session.scalar(
        select(func.count()).select_from(ChatFolder).where(ChatFolder.user_id == owner.id)
    )
    folder = ChatFolder(
        user_id=owner.id,
        name=payload["name"][:48],
        emoji=payload.get("emoji", "📁")[:16],
        position=int(position or 0),
        include_kinds=payload.get("include_kinds") or [],
        include_chat_ids=[str(v) for v in payload.get("include_chat_ids") or []],
        exclude_chat_ids=[str(v) for v in payload.get("exclude_chat_ids") or []],
        exclude_muted=bool(payload.get("exclude_muted")),
        exclude_read=bool(payload.get("exclude_read")),
    )
    session.add(folder)
    await session.flush()
    return folder


async def delete_folder(session: AsyncSession, owner: User, folder_id: uuid.UUID) -> None:
    await session.execute(
        delete(ChatFolder).where(ChatFolder.id == folder_id, ChatFolder.user_id == owner.id)
    )
    await session.execute(
        update(ChatMember)
        .where(ChatMember.user_id == owner.id, ChatMember.folder_id == folder_id)
        .values(folder_id=None)
    )


# --------------------------------------------------------------------- service messages
async def _service_message(
    session: AsyncSession, chat: Chat, actor: User, body: str
) -> Message | None:
    """A "X joined" style system row. Direct chats have no service messages — there is nobody
    to inform."""
    if chat.kind == ChatKind.DIRECT:
        return None

    seq = chat.message_count + 1
    chat.message_count = seq
    message = Message(
        id=uuid7(),
        chat_id=chat.id,
        seq=seq,
        sender_id=actor.id,
        kind=MessageKind.SERVICE,
        body=body[:500],
        is_service=True,
        is_silent=True,
    )
    session.add(message)
    chat.last_message_id = message.id
    chat.last_message_at = utcnow()
    await session.flush()
    return message


async def channel_subscriber_ids(session: AsyncSession, chat_id: uuid.UUID) -> list[uuid.UUID]:
    result = await session.execute(
        select(ChatMember.user_id).where(
            ChatMember.chat_id == chat_id,
            ChatMember.role.not_in([ChatMemberRole.LEFT, ChatMemberRole.BANNED]),
        )
    )
    return list(result.scalars().all())
