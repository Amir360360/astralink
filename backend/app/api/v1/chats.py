"""Chat, channel and message endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select

from app.core.exceptions import BadRequest, NotFound, PermissionDenied
from app.core.pagination import encode_cursor
from app.core.permissions import (
    get_chat_membership,
    get_message_for_actor,
    get_user_or_404,
    require_admin_right,
    require_can_send,
    require_chat_permission,
    require_owner,
)
from app.core.rate_limit import limit_write
from app.db.base import rows_affected
from app.deps import CurrentUser, Pagination, SessionDep, VerifiedUser
from app.models import (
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
    ReadReceipt,
    StarredMessage,
    User,
)
from app.schemas.common import CursorPage, OkResponse, UserBrief
from app.schemas.messaging import (
    AddMembersRequest,
    BanMemberRequest,
    ChatFolderOut,
    ChatMemberOut,
    ChatOut,
    ChatPermissions,
    CreateChannelRequest,
    CreateDirectChatRequest,
    CreateFolderRequest,
    CreateGroupRequest,
    CreateInviteLinkRequest,
    CreateTopicRequest,
    DeleteMessageResponse,
    DraftRequest,
    EditMessageRequest,
    ForwardInfo,
    ForwardMessageRequest,
    InviteLinkOut,
    MessageBrief,
    MessageOut,
    MuteChatRequest,
    MuteMemberRequest,
    ReactionRequest,
    ReactionSummary,
    ReadReceiptOut,
    ReadRequest,
    SelfDestructRequest,
    SendMessageRequest,
    StarMessageRequest,
    TopicOut,
    UpdateChatRequest,
    UpdateMemberRequest,
    UpdateTopicRequest,
    WallpaperRequest,
)
from app.services import (
    chats as chat_service,
)
from app.services import (
    messages as message_service,
)
from app.services import (
    presence,
    serializers,
    storage,
)

router = APIRouter(tags=["chats"])


# --------------------------------------------------------------------- serialisation
async def _chat_out(
    session: SessionDep,
    chat: Chat,
    member: ChatMember,
    viewer: User,
    *,
    last_message: Message | None = None,
    peer: User | None = None,
    peer_brief: UserBrief | None = None,
    sender_briefs: dict[uuid.UUID, UserBrief] | None = None,
) -> ChatOut:
    photo_url = photo_blurhash = None
    if chat.photo_media_id:
        media = await session.get(Media, chat.photo_media_id)
        if media is not None and media.state == MediaState.READY:
            photo_url = storage.public_url(media.object_key)
            photo_blurhash = media.blurhash

    brief: MessageBrief | None = None
    if last_message is not None:
        sender_brief = (
            (sender_briefs or {}).get(last_message.sender_id) if last_message.sender_id else None
        )
        brief = MessageBrief(
            id=last_message.id,
            seq=last_message.seq,
            kind=str(last_message.kind),
            preview=chat_service.preview_for(last_message),
            sender=sender_brief,
            created_at=last_message.created_at,
            is_service=last_message.is_service,
        )

    peer_online = False
    peer_last_seen = None
    if peer is not None:
        peer_online, peer_last_seen = await presence.visible_presence(session, viewer, peer)

    # Direct chats have no title of their own — they are named after the other person.
    title = chat.title
    if chat.kind == ChatKind.DIRECT and peer_brief is not None:
        title = peer_brief.display_name or peer_brief.username

    return ChatOut(
        id=chat.id,
        kind=str(chat.kind),
        title=title,
        about=chat.about,
        username=chat.username,
        photo_url=photo_url or (peer_brief.avatar_url if peer_brief else None),
        photo_blurhash=photo_blurhash or (peer_brief.avatar_blurhash if peer_brief else None),
        is_public=chat.is_public,
        is_forum=chat.is_forum,
        is_broadcast=chat.is_broadcast,
        is_paid=chat.is_paid,
        member_count=chat.member_count,
        slow_mode_seconds=chat.slow_mode_seconds,
        self_destruct_seconds=chat.self_destruct_seconds,
        e2e_enabled=chat.e2e_enabled,
        last_message=brief,
        pinned_message_id=chat.pinned_message_id,
        linked_chat_id=chat.linked_chat_id,
        my_role=str(member.role),
        my_permissions=ChatPermissions(**member.effective_permissions(chat.default_permissions)),
        unread_count=member.unread_count,
        unread_mention_count=member.unread_mention_count,
        is_pinned=member.is_pinned,
        is_archived=member.is_archived,
        is_muted=chat_service.is_muted(member),
        draft_text=member.draft_text,
        wallpaper=member.wallpaper,
        folder_id=member.folder_id,
        peer=peer_brief,
        peer_online=peer_online,
        peer_last_seen_at=peer_last_seen,
        created_at=chat.created_at,
    )


async def _message_out(
    session: SessionDep,
    message: Message,
    viewer: User,
    *,
    sender_briefs: dict[uuid.UUID, UserBrief],
    reactions: dict[uuid.UUID, list[dict]],
    starred: set[uuid.UUID],
    read_watermark: int = 0,
    reply_briefs: dict[uuid.UUID, MessageBrief] | None = None,
) -> MessageOut:
    media_out = []
    spoilers: list[uuid.UUID] = []
    for attachment in message.attachments:
        serialised = await serializers.media_out(attachment.media)
        if serialised is not None:
            media_out.append(serialised)
            if attachment.spoiler:
                spoilers.append(attachment.media_id)

    forward = None
    if message.forward_from_user_id or message.forward_from_chat_id:
        forward = ForwardInfo(
            from_user=(
                sender_briefs.get(message.forward_from_user_id)
                if message.forward_from_user_id
                else None
            ),
            from_chat_id=message.forward_from_chat_id,
            signature=message.forward_signature,
        )

    return MessageOut(
        id=message.id,
        chat_id=message.chat_id,
        seq=message.seq,
        kind=str(message.kind),
        state=str(message.state),
        sender=sender_briefs.get(message.sender_id) if message.sender_id else None,
        body=message.body,
        entities=[
            {
                "type": str(entity.kind),
                "offset": entity.offset,
                "length": entity.length,
                "url": entity.url,
                "user_id": entity.user_id,
                "language": entity.language,
            }
            for entity in message.entities
        ],
        media=media_out,
        spoiler_media=spoilers,
        reply_to=(reply_briefs or {}).get(message.reply_to_id) if message.reply_to_id else None,
        forward=forward,
        topic_id=message.topic_id,
        album_id=message.album_id,
        shared_post_id=message.shared_post_id,
        reactions=[ReactionSummary(**item) for item in reactions.get(message.id, [])],
        inline_keyboard=message.inline_keyboard,
        is_pinned=message.is_pinned,
        is_silent=message.is_silent,
        is_service=message.is_service,
        is_starred=message.id in starred,
        view_count=message.view_count,
        read=message.seq <= read_watermark,
        client_id=message.client_id,
        payload=message.payload,
        self_destruct_at=message.self_destruct_at,
        created_at=message.created_at,
        edited_at=message.edited_at,
    )


async def _messages_out(
    session: SessionDep, messages: list[Message], viewer: User, chat: Chat
) -> list[MessageOut]:
    """Bulk-serialise a page of messages with a bounded number of queries."""
    if not messages:
        return []

    sender_ids = {m.sender_id for m in messages if m.sender_id}
    sender_ids |= {m.forward_from_user_id for m in messages if m.forward_from_user_id}
    reply_ids = {m.reply_to_id for m in messages if m.reply_to_id}

    replies: dict[uuid.UUID, MessageBrief] = {}
    if reply_ids:
        reply_rows = await session.execute(select(Message).where(Message.id.in_(reply_ids)))
        reply_messages = list(reply_rows.scalars().all())
        sender_ids |= {m.sender_id for m in reply_messages if m.sender_id}

    users: list[User] = []
    if sender_ids:
        user_rows = await session.execute(select(User).where(User.id.in_(sender_ids)))
        users = list(user_rows.scalars().all())
    briefs = await serializers.user_briefs(session, users)

    if reply_ids:
        for reply in reply_messages:  # type: ignore[possibly-undefined]
            replies[reply.id] = MessageBrief(
                id=reply.id,
                seq=reply.seq,
                kind=str(reply.kind),
                preview=chat_service.preview_for(reply),
                sender=briefs.get(reply.sender_id) if reply.sender_id else None,
                created_at=reply.created_at,
                is_service=reply.is_service,
            )

    reactions = await message_service.reaction_summary(session, [m.id for m in messages], viewer.id)
    starred_rows = await session.execute(
        select(StarredMessage.message_id).where(
            StarredMessage.user_id == viewer.id,
            StarredMessage.message_id.in_([m.id for m in messages]),
        )
    )
    starred = set(starred_rows.scalars().all())

    watermark = await session.scalar(
        select(ReadReceipt.up_to_seq).where(
            ReadReceipt.chat_id == chat.id, ReadReceipt.user_id == viewer.id
        )
    )

    return [
        await _message_out(
            session,
            message,
            viewer,
            sender_briefs=briefs,
            reactions=reactions,
            starred=starred,
            read_watermark=int(watermark or 0),
            reply_briefs=replies,
        )
        for message in messages
    ]


# --------------------------------------------------------------------- chat list
@router.get("/chats", response_model=CursorPage[ChatOut], summary="Your chat list")
async def list_chats(
    session: SessionDep,
    page: Pagination,
    user: CurrentUser,
    archived: Annotated[bool, Query()] = False,
    folder_id: uuid.UUID | None = None,
) -> CursorPage[ChatOut]:
    query = chat_service.chat_list_query(user.id, archived=archived).limit(page.fetch_limit)
    if folder_id is not None:
        query = query.where(ChatMember.folder_id == folder_id)

    cursor_id = page.cursor_value("i")
    if cursor_id:
        query = query.where(Chat.id < uuid.UUID(cursor_id))

    rows = list((await session.execute(query)).all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]

    chats = [chat for chat, _ in visible]
    last_messages = await chat_service.load_last_messages(session, chats)
    peers = await chat_service.load_direct_peers(session, chats, user.id)

    sender_users = list(
        (
            await session.execute(
                select(User).where(
                    User.id.in_({m.sender_id for m in last_messages.values() if m.sender_id})
                )
            )
        )
        .scalars()
        .all()
    )
    sender_briefs = await serializers.user_briefs(session, sender_users)
    peer_briefs = await serializers.user_briefs(session, list(peers.values()))

    items = [
        await _chat_out(
            session,
            chat,
            member,
            user,
            last_message=last_messages.get(chat.last_message_id) if chat.last_message_id else None,
            peer=peers.get(chat.id),
            peer_brief=peer_briefs.get(peers[chat.id].id) if chat.id in peers else None,
            sender_briefs=sender_briefs,
        )
        for chat, member in visible
    ]
    return CursorPage[ChatOut](
        items=items,
        next_cursor=encode_cursor({"i": str(visible[-1][0].id)}) if has_more and visible else None,
        has_more=has_more,
    )


@router.post(
    "/chats/direct",
    response_model=ChatOut,
    status_code=status.HTTP_201_CREATED,
    summary="Open (or reuse) a direct chat",
)
async def create_direct_chat(
    payload: CreateDirectChatRequest, session: SessionDep, user: VerifiedUser
) -> ChatOut:
    peer = await get_user_or_404(session, payload.user_id)
    chat, _created = await chat_service.open_direct_chat(session, user, peer)
    await session.commit()

    _, member = await get_chat_membership(session, chat.id, user.id)
    peer_brief = await serializers.user_brief(session, peer)
    return await _chat_out(session, chat, member, user, peer=peer, peer_brief=peer_brief)


@router.post(
    "/chats/group",
    response_model=ChatOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a group",
)
async def create_group(
    payload: CreateGroupRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> ChatOut:
    chat = await chat_service.create_group(
        session,
        user,
        title=payload.title,
        about=payload.about,
        member_ids=payload.member_ids,
        photo_media_id=payload.photo_media_id,
        is_forum=payload.is_forum,
    )
    await session.commit()
    _created_chat, member = await get_chat_membership(session, chat.id, user.id)
    return await _chat_out(session, chat, member, user)


@router.post(
    "/channels",
    response_model=ChatOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a channel",
)
async def create_channel(
    payload: CreateChannelRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> ChatOut:
    chat = await chat_service.create_channel(
        session,
        user,
        title=payload.title,
        about=payload.about,
        username=payload.username,
        is_public=payload.is_public,
        photo_media_id=payload.photo_media_id,
    )
    await session.commit()

    from app.workers.tasks import index_channel

    index_channel.delay(str(chat.id))
    _created_channel, member = await get_chat_membership(session, chat.id, user.id)
    return await _chat_out(session, chat, member, user)


@router.get("/chats/{chat_id}", response_model=ChatOut, summary="Chat detail")
async def get_chat(chat_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> ChatOut:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    last_message = (
        await session.get(Message, chat.last_message_id) if chat.last_message_id else None
    )
    peers = await chat_service.load_direct_peers(session, [chat], user.id)
    peer = peers.get(chat.id)
    peer_brief = await serializers.user_brief(session, peer) if peer else None
    sender_briefs = {}
    if last_message is not None and last_message.sender_id:
        sender = await session.get(User, last_message.sender_id)
        if sender is not None:
            sender_briefs = await serializers.user_briefs(session, [sender])

    return await _chat_out(
        session,
        chat,
        member,
        user,
        last_message=last_message,
        peer=peer,
        peer_brief=peer_brief,
        sender_briefs=sender_briefs,
    )


@router.get(
    "/channels/{username}", response_model=ChatOut, summary="View a public channel by username"
)
async def get_channel_by_username(username: str, session: SessionDep, user: CurrentUser) -> ChatOut:
    from sqlalchemy import func

    result = await session.execute(
        select(Chat).where(
            func.lower(Chat.username) == username.lower(),
            Chat.kind == ChatKind.CHANNEL,
            Chat.deleted_at.is_(None),
        )
    )
    chat = result.scalar_one_or_none()
    if chat is None or (not chat.is_public):
        raise NotFound("Channel not found")
    _, member = await get_chat_membership(session, chat.id, user.id)
    return await _chat_out(session, chat, member, user)


@router.patch("/chats/{chat_id}", response_model=ChatOut, summary="Update chat settings")
async def update_chat(
    chat_id: uuid.UUID,
    payload: UpdateChatRequest,
    session: SessionDep,
    user: CurrentUser,
) -> ChatOut:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_admin_right(chat, member, "change_info")

    changes = payload.model_dump(exclude_unset=True)
    if changes.get("username") and changes["username"] != chat.username:
        from sqlalchemy import func

        clash = await session.execute(
            select(Chat.id).where(
                func.lower(Chat.username) == changes["username"].lower(), Chat.id != chat.id
            )
        )
        if clash.scalar_one_or_none() is not None:
            raise BadRequest("That channel username is taken", code="username_taken")

    for key in (
        "title",
        "about",
        "username",
        "slow_mode_seconds",
        "join_requires_approval",
        "anti_spam_enabled",
        "is_forum",
    ):
        if changes.get(key) is not None:
            setattr(chat, key, changes[key])

    if changes.get("photo_media_id") is not None:
        from app.core.permissions import get_own_media

        media = await get_own_media(session, changes["photo_media_id"], user)
        chat.photo_media_id = media.id

    if changes.get("default_permissions") is not None:
        merged = dict(chat.default_permissions)
        merged.update({k: bool(v) for k, v in changes["default_permissions"].items()})
        chat.default_permissions = merged

    await session.commit()
    return await get_chat(chat_id, session, user)


@router.delete("/chats/{chat_id}", response_model=OkResponse, summary="Leave or delete a chat")
async def delete_chat(chat_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    if member.role == ChatMemberRole.OWNER and chat.kind != ChatKind.DIRECT:
        chat.soft_delete()
        await session.commit()
        return OkResponse(message="Chat deleted")
    await chat_service.leave_chat(session, chat, member, user)
    await session.commit()
    return OkResponse(message="You left the chat")


@router.post("/chats/{chat_id}/leave", response_model=OkResponse, summary="Leave a chat")
async def leave_chat(chat_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    await chat_service.leave_chat(session, chat, member, user)
    await session.commit()
    return OkResponse(message="You left the chat")


# --------------------------------------------------------------------- members
@router.get(
    "/chats/{chat_id}/members", response_model=CursorPage[ChatMemberOut], summary="Chat members"
)
async def chat_members(
    chat_id: uuid.UUID,
    session: SessionDep,
    page: Pagination,
    user: CurrentUser,
    role: Annotated[str | None, Query()] = None,
) -> CursorPage[ChatMemberOut]:
    chat, _ = await get_chat_membership(session, chat_id, user.id)
    query = (
        select(ChatMember, User)
        .join(User, User.id == ChatMember.user_id)
        .where(
            ChatMember.chat_id == chat.id,
            ChatMember.role.not_in([ChatMemberRole.LEFT]),
            User.deleted_at.is_(None),
        )
        # Owner, then admins, then members — the order the UI wants.
        .order_by(
            (ChatMember.role == ChatMemberRole.OWNER).desc(),
            (ChatMember.role == ChatMemberRole.ADMIN).desc(),
            ChatMember.joined_at.asc(),
        )
        .limit(page.fetch_limit)
    )
    if role:
        query = query.where(ChatMember.role == ChatMemberRole(role))

    rows = list((await session.execute(query)).all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]

    briefs = await serializers.user_briefs(session, [u for _, u in visible])
    presences = await presence.get_presence_bulk([u.id for _, u in visible])

    return CursorPage[ChatMemberOut](
        items=[
            ChatMemberOut(
                user=briefs[member_user.id],
                role=str(member.role),
                custom_title=member.custom_title,
                admin_rights=member.admin_rights or {},
                joined_at=member.joined_at,
                is_online=presences[member_user.id].online,
                restricted_until=member.restricted_until,
            )
            for member, member_user in visible
        ],
        next_cursor=None,
        has_more=has_more,
    )


@router.post("/chats/{chat_id}/members", response_model=OkResponse, summary="Add members")
async def add_members(
    chat_id: uuid.UUID,
    payload: AddMembersRequest,
    session: SessionDep,
    user: CurrentUser,
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_chat_permission(chat, member, "add_members")
    added = await chat_service.add_members(session, chat, user, payload.user_ids)
    await session.commit()
    return OkResponse(message=f"{added} member(s) added")


@router.delete(
    "/chats/{chat_id}/members/{user_id}", response_model=OkResponse, summary="Remove a member"
)
async def remove_member(
    chat_id: uuid.UUID, user_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_admin_right(chat, member, "ban_members")
    await chat_service.remove_member(session, chat, user, user_id)
    await session.commit()
    return OkResponse(message="Member removed")


@router.patch(
    "/chats/{chat_id}/members/{user_id}",
    response_model=ChatMemberOut,
    summary="Promote, demote or retitle a member",
)
async def update_member(
    chat_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: UpdateMemberRequest,
    session: SessionDep,
    user: CurrentUser,
) -> ChatMemberOut:
    chat, actor_member = await get_chat_membership(session, chat_id, user.id)
    if payload.role is not None:
        require_admin_right(chat, actor_member, "promote_members")
    else:
        require_admin_right(chat, actor_member, "ban_members")

    updated = await chat_service.update_member(
        session,
        chat,
        user,
        user_id,
        role=payload.role,
        custom_title=payload.custom_title,
        admin_rights=payload.admin_rights,
        permission_overrides=payload.permission_overrides,
    )
    await session.commit()

    target = await session.get(User, user_id)
    briefs = await serializers.user_briefs(session, [target])  # type: ignore[list-item]
    return ChatMemberOut(
        user=briefs[user_id],
        role=str(updated.role),
        custom_title=updated.custom_title,
        admin_rights=updated.admin_rights or {},
        joined_at=updated.joined_at,
        restricted_until=updated.restricted_until,
    )


@router.post(
    "/chats/{chat_id}/members/{user_id}/ban", response_model=OkResponse, summary="Ban a member"
)
async def ban_member(
    chat_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: BanMemberRequest,
    session: SessionDep,
    user: CurrentUser,
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_admin_right(chat, member, "ban_members")
    await chat_service.ban_member(
        session, chat, user, user_id, duration_minutes=payload.duration_minutes
    )
    await session.commit()
    return OkResponse(message="Member banned")


@router.post(
    "/chats/{chat_id}/members/{user_id}/mute",
    response_model=OkResponse,
    summary="Restrict a member from posting",
)
async def mute_member(
    chat_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: MuteMemberRequest,
    session: SessionDep,
    user: CurrentUser,
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_admin_right(chat, member, "ban_members")
    await chat_service.restrict_member(
        session, chat, user_id, duration_minutes=payload.duration_minutes
    )
    await session.commit()
    return OkResponse(message="Member restricted")


# --------------------------------------------------------------------- invites
@router.post(
    "/chats/{chat_id}/invite-links",
    response_model=InviteLinkOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create an invite link",
)
async def create_invite(
    chat_id: uuid.UUID,
    payload: CreateInviteLinkRequest,
    session: SessionDep,
    user: CurrentUser,
) -> InviteLinkOut:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_admin_right(chat, member, "invite_users")
    link = await chat_service.create_invite_link(
        session,
        chat,
        user,
        name=payload.name,
        expires_in_hours=payload.expires_in_hours,
        member_limit=payload.member_limit,
        requires_approval=payload.requires_approval,
    )
    await session.commit()
    from app.config import settings

    return InviteLinkOut(
        id=link.id,
        code=link.code,
        url=f"{settings.FRONTEND_BASE_URL}/join/{link.code}",
        name=link.name,
        expires_at=link.expires_at,
        member_limit=link.member_limit,
        requires_approval=link.requires_approval,
        use_count=link.use_count,
        is_usable=link.is_usable,
        created_at=link.created_at,
    )


@router.get(
    "/chats/{chat_id}/invite-links",
    response_model=list[InviteLinkOut],
    summary="List invite links",
)
async def list_invites(
    chat_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> list[InviteLinkOut]:
    from app.config import settings

    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_admin_right(chat, member, "invite_users")
    result = await session.execute(
        select(InviteLink)
        .where(InviteLink.chat_id == chat.id)
        .order_by(InviteLink.created_at.desc())
    )
    return [
        InviteLinkOut(
            id=link.id,
            code=link.code,
            url=f"{settings.FRONTEND_BASE_URL}/join/{link.code}",
            name=link.name,
            expires_at=link.expires_at,
            member_limit=link.member_limit,
            requires_approval=link.requires_approval,
            use_count=link.use_count,
            is_usable=link.is_usable,
            created_at=link.created_at,
        )
        for link in result.scalars().all()
    ]


@router.delete(
    "/chats/invite-links/{link_id}", response_model=OkResponse, summary="Revoke an invite link"
)
async def revoke_invite(link_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    from app.db.base import utcnow

    link = await session.get(InviteLink, link_id)
    if link is None:
        raise NotFound("Invite link not found")
    chat, member = await get_chat_membership(session, link.chat_id, user.id)
    require_admin_right(chat, member, "invite_users")
    link.revoked_at = utcnow()
    await session.commit()
    return OkResponse(message="Invite link revoked")


@router.post("/chats/join/{code}", response_model=ChatOut, summary="Join by invite link")
async def join_by_invite(code: str, session: SessionDep, user: VerifiedUser) -> ChatOut:
    chat, joined = await chat_service.join_by_invite(session, user, code)
    await session.commit()
    if not joined:
        raise BadRequest("Your request to join is pending approval", code="join_request_pending")
    _, member = await get_chat_membership(session, chat.id, user.id)
    return await _chat_out(session, chat, member, user)


@router.get(
    "/chats/{chat_id}/join-requests",
    response_model=list[UserBrief],
    summary="Pending join requests",
)
async def join_requests(
    chat_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> list[UserBrief]:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_admin_right(chat, member, "invite_users")
    result = await session.execute(
        select(User)
        .join(JoinRequest, JoinRequest.user_id == User.id)
        .where(JoinRequest.chat_id == chat.id, JoinRequest.state == "pending")
        .order_by(JoinRequest.created_at.asc())
        .limit(200)
    )
    users = list(result.scalars().all())
    briefs = await serializers.user_briefs(session, users)
    return [briefs[u.id] for u in users]


@router.post(
    "/chats/{chat_id}/join-requests/{user_id}/approve",
    response_model=OkResponse,
    summary="Approve a join request",
)
async def approve_join(
    chat_id: uuid.UUID, user_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_admin_right(chat, member, "invite_users")
    await chat_service.decide_join_request(session, chat, user, user_id, approve=True)
    await session.commit()
    return OkResponse(message="Join request approved")


@router.post(
    "/chats/{chat_id}/join-requests/{user_id}/reject",
    response_model=OkResponse,
    summary="Reject a join request",
)
async def reject_join(
    chat_id: uuid.UUID, user_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_admin_right(chat, member, "invite_users")
    await chat_service.decide_join_request(session, chat, user, user_id, approve=False)
    await session.commit()
    return OkResponse(message="Join request rejected")


# --------------------------------------------------------------------- channels
@router.post(
    "/channels/{chat_id}/subscribe", response_model=OkResponse, summary="Subscribe to a channel"
)
async def subscribe_channel(
    chat_id: uuid.UUID, session: SessionDep, user: VerifiedUser
) -> OkResponse:
    chat = await session.get(Chat, chat_id)
    if chat is None or chat.kind != ChatKind.CHANNEL or chat.deleted_at is not None:
        raise NotFound("Channel not found")
    if not chat.is_public:
        raise PermissionDenied("This channel is private — you need an invite link")

    existing = await session.execute(
        select(ChatMember).where(ChatMember.chat_id == chat.id, ChatMember.user_id == user.id)
    )
    member = existing.scalar_one_or_none()
    if member is None:
        session.add(ChatMember(chat_id=chat.id, user_id=user.id, role=ChatMemberRole.MEMBER))
        chat.member_count += 1
    elif member.role == ChatMemberRole.LEFT:
        member.role = ChatMemberRole.MEMBER
        member.left_at = None
        chat.member_count += 1
    elif member.role == ChatMemberRole.BANNED:
        raise PermissionDenied("You are banned from this channel")

    await session.commit()
    return OkResponse(message=f"Subscribed to {chat.title}")


@router.delete(
    "/channels/{chat_id}/subscribe",
    response_model=OkResponse,
    summary="Unsubscribe from a channel",
)
async def unsubscribe_channel(
    chat_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    await chat_service.leave_chat(session, chat, member, user)
    await session.commit()
    return OkResponse(message="Unsubscribed")


@router.put(
    "/channels/{chat_id}/discussion",
    response_model=OkResponse,
    summary="Link a discussion group to a channel",
)
async def link_discussion(
    chat_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUser,
    group_id: Annotated[uuid.UUID | None, Query()] = None,
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_owner(member)
    if chat.kind != ChatKind.CHANNEL:
        raise BadRequest("Only channels can have a discussion group", code="not_a_channel")

    if group_id is None:
        chat.linked_chat_id = None
    else:
        group, group_member = await get_chat_membership(session, group_id, user.id)
        if group.kind != ChatKind.GROUP:
            raise BadRequest("The discussion target must be a group", code="not_a_group")
        require_owner(group_member)
        chat.linked_chat_id = group.id
        group.linked_chat_id = chat.id

    await session.commit()
    return OkResponse(message="Discussion group updated")


# --------------------------------------------------------------------- topics
@router.get("/chats/{chat_id}/topics", response_model=list[TopicOut], summary="Forum topics")
async def list_topics(chat_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> list[TopicOut]:
    chat, _ = await get_chat_membership(session, chat_id, user.id)
    result = await session.execute(
        select(ChatTopic)
        .where(ChatTopic.chat_id == chat.id)
        .order_by(ChatTopic.is_pinned.desc(), ChatTopic.last_message_at.desc().nullslast())
    )
    return [TopicOut.model_validate(topic) for topic in result.scalars().all()]


@router.post(
    "/chats/{chat_id}/topics",
    response_model=TopicOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a forum topic",
)
async def create_topic(
    chat_id: uuid.UUID,
    payload: CreateTopicRequest,
    session: SessionDep,
    user: CurrentUser,
) -> TopicOut:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    require_chat_permission(chat, member, "manage_topics")
    topic = await chat_service.create_topic(
        session, chat, user, title=payload.title, icon_emoji=payload.icon_emoji
    )
    await session.commit()
    return TopicOut.model_validate(topic)


@router.patch("/chats/topics/{topic_id}", response_model=TopicOut, summary="Update a topic")
async def update_topic(
    topic_id: uuid.UUID,
    payload: UpdateTopicRequest,
    session: SessionDep,
    user: CurrentUser,
) -> TopicOut:
    topic = await session.get(ChatTopic, topic_id)
    if topic is None:
        raise NotFound("Topic not found")
    chat, member = await get_chat_membership(session, topic.chat_id, user.id)
    require_chat_permission(chat, member, "manage_topics")

    for key, value in payload.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(topic, key, value)
    await session.commit()
    return TopicOut.model_validate(topic)


# --------------------------------------------------------------------- per-user state
@router.post("/chats/{chat_id}/pin", response_model=OkResponse, summary="Pin a chat")
async def pin_chat(
    chat_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUser,
    pinned: Annotated[bool, Query()] = True,
) -> OkResponse:
    _, member = await get_chat_membership(session, chat_id, user.id)
    await chat_service.set_pinned(session, member, pinned=pinned)
    await session.commit()
    return OkResponse(message="Chat pinned" if pinned else "Chat unpinned")


@router.post("/chats/{chat_id}/archive", response_model=OkResponse, summary="Archive a chat")
async def archive_chat(
    chat_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUser,
    archived: Annotated[bool, Query()] = True,
) -> OkResponse:
    _, member = await get_chat_membership(session, chat_id, user.id)
    await chat_service.set_archived(session, member, archived=archived)
    await session.commit()
    return OkResponse(message="Chat archived" if archived else "Chat unarchived")


@router.post("/chats/{chat_id}/mute", response_model=OkResponse, summary="Mute a chat")
async def mute_chat(
    chat_id: uuid.UUID, payload: MuteChatRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    _, member = await get_chat_membership(session, chat_id, user.id)
    await chat_service.set_muted(session, member, duration_minutes=payload.duration_minutes)
    await session.commit()
    return OkResponse(message="Notification setting updated")


@router.put("/chats/{chat_id}/wallpaper", response_model=OkResponse, summary="Set a chat wallpaper")
async def set_wallpaper(
    chat_id: uuid.UUID, payload: WallpaperRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    _, member = await get_chat_membership(session, chat_id, user.id)
    member.wallpaper = payload.wallpaper
    await session.commit()
    return OkResponse(message="Wallpaper updated")


@router.put(
    "/chats/{chat_id}/draft",
    response_model=OkResponse,
    summary="Save a cloud draft (synced across devices)",
)
async def save_draft(
    chat_id: uuid.UUID, payload: DraftRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    _, member = await get_chat_membership(session, chat_id, user.id)
    await chat_service.save_draft(session, member, payload.text)
    await session.commit()
    return OkResponse(message="Draft saved")


@router.put(
    "/chats/{chat_id}/self-destruct",
    response_model=OkResponse,
    summary="Set the self-destruct timer",
)
async def set_self_destruct(
    chat_id: uuid.UUID,
    payload: SelfDestructRequest,
    session: SessionDep,
    user: CurrentUser,
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    if chat.kind != ChatKind.DIRECT and not member.is_admin:
        raise PermissionDenied("Only admins can change this in a group")
    chat.self_destruct_seconds = payload.seconds
    await session.commit()
    return OkResponse(
        message=(
            f"Messages will now disappear after {payload.seconds}s"
            if payload.seconds
            else "Self-destruct disabled"
        )
    )


@router.get("/chats/folders", response_model=list[ChatFolderOut], summary="Your chat folders")
async def list_folders(session: SessionDep, user: CurrentUser) -> list[ChatFolderOut]:
    from sqlalchemy import func

    result = await session.execute(
        select(ChatFolder).where(ChatFolder.user_id == user.id).order_by(ChatFolder.position.asc())
    )
    folders = list(result.scalars().all())

    counts = await session.execute(
        select(
            ChatMember.folder_id,
            func.count(),
            func.coalesce(func.sum(ChatMember.unread_count), 0),
        )
        .where(ChatMember.user_id == user.id, ChatMember.folder_id.is_not(None))
        .group_by(ChatMember.folder_id)
    )
    stats = {folder_id: (int(total), int(unread)) for folder_id, total, unread in counts.all()}

    return [
        ChatFolderOut(
            id=folder.id,
            name=folder.name,
            emoji=folder.emoji,
            position=folder.position,
            chat_count=stats.get(folder.id, (0, 0))[0],
            unread_count=stats.get(folder.id, (0, 0))[1],
        )
        for folder in folders
    ]


@router.post(
    "/chats/folders",
    response_model=ChatFolderOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a chat folder",
)
async def create_folder(
    payload: CreateFolderRequest, session: SessionDep, user: CurrentUser
) -> ChatFolderOut:
    folder = await chat_service.create_folder(session, user, payload.model_dump())
    await session.commit()
    return ChatFolderOut(
        id=folder.id,
        name=folder.name,
        emoji=folder.emoji,
        position=folder.position,
        chat_count=0,
        unread_count=0,
    )


@router.delete(
    "/chats/folders/{folder_id}", response_model=OkResponse, summary="Delete a chat folder"
)
async def delete_folder(folder_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    await chat_service.delete_folder(session, user, folder_id)
    await session.commit()
    return OkResponse(message="Folder deleted")


# --------------------------------------------------------------------- messages
@router.get(
    "/chats/{chat_id}/messages",
    response_model=CursorPage[MessageOut],
    summary="Message history (bidirectional keyset pagination)",
)
async def message_history(
    session: SessionDep,
    page: Pagination,
    user: CurrentUser,
    chat_id: uuid.UUID,
    topic_id: uuid.UUID | None = None,
    direction: Annotated[str, Query(pattern=r"^(older|newer)$")] = "older",
) -> CursorPage[MessageOut]:
    chat, _ = await get_chat_membership(session, chat_id, user.id)
    rows, cursor, has_more = await message_service.history(
        session, chat, user, page, topic_id=topic_id, direction=direction
    )
    return CursorPage[MessageOut](
        items=await _messages_out(session, rows, user, chat),
        next_cursor=cursor,
        has_more=has_more,
    )


@router.post(
    "/chats/{chat_id}/messages",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
    summary="Send a message",
    description=(
        "Supply `client_id` for idempotency — replaying the same `client_id` returns the "
        "original message rather than creating a duplicate."
    ),
)
async def send_message(
    chat_id: uuid.UUID,
    payload: SendMessageRequest,
    session: SessionDep,
    user: VerifiedUser,
) -> MessageOut:
    chat, member = await get_chat_membership(session, chat_id, user.id)
    await require_can_send(session, chat, member)

    message = await message_service.send_message(
        session,
        chat,
        member,
        user,
        text=payload.text,
        entities=[entity.model_dump() for entity in payload.entities],
        kind=payload.kind,
        media_ids=payload.media_ids,
        reply_to_id=payload.reply_to_id,
        topic_id=payload.topic_id,
        sticker_id=payload.sticker_id,
        shared_post_id=payload.shared_post_id,
        silent=payload.silent,
        spoiler=payload.spoiler,
        client_id=payload.client_id,
        scheduled_at=payload.scheduled_at,
        location=payload.location,
        payload=payload.payload,
    )
    await session.commit()

    from app.services import bots as bot_service

    await bot_service.notify_bots_in_chat(session, chat, message)
    await session.commit()

    hydrated = await message_service.load_message(session, message.id)
    items = await _messages_out(session, [hydrated], user, chat)
    return items[0]


@router.get("/messages/{message_id}", response_model=MessageOut, summary="A single message")
async def get_message(message_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> MessageOut:
    message, chat, _ = await get_message_for_actor(session, message_id, user)
    items = await _messages_out(session, [message], user, chat)
    return items[0]


@router.patch("/messages/{message_id}", response_model=MessageOut, summary="Edit a message")
async def edit_message(
    message_id: uuid.UUID,
    payload: EditMessageRequest,
    session: SessionDep,
    user: CurrentUser,
) -> MessageOut:
    message, chat, _ = await get_message_for_actor(session, message_id, user, require_author=True)
    await message_service.edit_message(
        session,
        message,
        user,
        text=payload.text,
        entities=[entity.model_dump() for entity in payload.entities],
    )
    await session.commit()
    hydrated = await message_service.load_message(session, message.id)
    items = await _messages_out(session, [hydrated], user, chat)
    return items[0]


@router.delete(
    "/messages/{message_id}", response_model=DeleteMessageResponse, summary="Delete a message"
)
async def delete_message(
    message_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUser,
    for_everyone: Annotated[bool, Query()] = False,
) -> DeleteMessageResponse:
    message, chat, member = await get_message_for_actor(session, message_id, user)
    await message_service.delete_message(
        session, message, chat, member, user, for_everyone=for_everyone
    )
    await session.commit()
    return DeleteMessageResponse(deleted=True, for_everyone=for_everyone)


@router.post(
    "/messages/{message_id}/forward", response_model=list[MessageOut], summary="Forward a message"
)
async def forward_message(
    message_id: uuid.UUID,
    payload: ForwardMessageRequest,
    session: SessionDep,
    user: VerifiedUser,
) -> list[MessageOut]:
    source, source_chat, _ = await get_message_for_actor(session, message_id, user)
    created = await message_service.forward_messages(
        session, source, user, payload.chat_ids, hide_sender=payload.hide_sender
    )
    await session.commit()
    hydrated = [await message_service.load_message(session, m.id) for m in created]
    return await _messages_out(session, hydrated, user, source_chat)


@router.post("/messages/{message_id}/pin", response_model=OkResponse, summary="Pin a message")
async def pin_message(
    message_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUser,
    pinned: Annotated[bool, Query()] = True,
) -> OkResponse:
    message, chat, member = await get_message_for_actor(session, message_id, user)
    require_chat_permission(chat, member, "pin_messages")
    await message_service.set_pinned(session, chat, message, pinned=pinned)
    await session.commit()
    return OkResponse(message="Message pinned" if pinned else "Message unpinned")


@router.post(
    "/messages/{message_id}/star", response_model=OkResponse, summary="Save to Saved Messages"
)
async def star_message(
    message_id: uuid.UUID,
    payload: StarMessageRequest,
    session: SessionDep,
    user: CurrentUser,
) -> OkResponse:
    message, _chat, _member = await get_message_for_actor(session, message_id, user)
    starred = await message_service.toggle_star(session, message, user, note=payload.note)
    await session.commit()
    return OkResponse(message="Saved" if starred else "Removed from Saved Messages")


@router.post(
    "/messages/{message_id}/reactions", response_model=OkResponse, summary="Toggle a reaction"
)
async def add_reaction(
    message_id: uuid.UUID,
    payload: ReactionRequest,
    session: SessionDep,
    user: VerifiedUser,
) -> OkResponse:
    message, _chat, _member = await get_message_for_actor(session, message_id, user)
    added, total = await message_service.toggle_reaction(session, message, user, payload.emoji)
    await session.commit()
    return OkResponse(message=f"{'Added' if added else 'Removed'} — {total} reaction(s)")


@router.delete(
    "/messages/{message_id}/reactions", response_model=OkResponse, summary="Remove a reaction"
)
async def remove_reaction(
    message_id: uuid.UUID,
    payload: ReactionRequest,
    session: SessionDep,
    user: CurrentUser,
) -> OkResponse:
    from sqlalchemy import delete as sql_delete

    from app.models import Reaction

    message, _chat, _member = await get_message_for_actor(session, message_id, user)
    result = await session.execute(
        sql_delete(Reaction).where(
            Reaction.message_id == message.id,
            Reaction.user_id == user.id,
            Reaction.emoji == payload.emoji.strip()[:32],
        )
    )
    if rows_affected(result):
        message.reaction_count = max(0, message.reaction_count - 1)
    await session.commit()
    return OkResponse(message="Reaction removed")


@router.get(
    "/messages/{message_id}/reactions",
    response_model=list[ReactionSummary],
    summary="Who reacted",
)
async def list_reactions(
    message_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> list[ReactionSummary]:
    message, _chat, _member = await get_message_for_actor(session, message_id, user)
    grouped = await message_service.reaction_summary(session, [message.id], user.id)
    return [ReactionSummary(**item) for item in grouped.get(message.id, [])]


@router.post("/chats/{chat_id}/read", response_model=OkResponse, summary="Mark messages read")
async def mark_read(
    chat_id: uuid.UUID, payload: ReadRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    chat, member = await get_chat_membership(session, chat_id, user.id)

    up_to_seq = payload.up_to_seq
    if up_to_seq is None and payload.up_to_message_id is not None:
        anchor = await session.get(Message, payload.up_to_message_id)
        if anchor is None or anchor.chat_id != chat.id:
            raise NotFound("Message not found")
        up_to_seq = anchor.seq

    remaining = await message_service.mark_read(
        session, chat, member, user, up_to_seq=int(up_to_seq or 0)
    )
    await session.commit()
    return OkResponse(message=f"{remaining} unread remaining")


@router.get(
    "/messages/{message_id}/read-by",
    response_model=list[ReadReceiptOut],
    summary="Per-member read receipts",
)
async def read_by(
    message_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> list[ReadReceiptOut]:
    message, chat, _ = await get_message_for_actor(session, message_id, user)
    rows = await message_service.read_receipts_for(session, chat, message.seq)
    briefs = await serializers.user_briefs(session, [u for u, _ in rows])
    return [
        ReadReceiptOut(
            user=briefs[reader.id], up_to_seq=receipt.up_to_seq, updated_at=receipt.updated_at
        )
        for reader, receipt in rows
    ]


@router.get(
    "/chats/{chat_id}/messages/scheduled",
    response_model=list[MessageOut],
    summary="Your scheduled messages",
)
async def scheduled_messages(
    chat_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> list[MessageOut]:
    from app.models import MessageState

    chat, _ = await get_chat_membership(session, chat_id, user.id)
    result = await session.execute(
        message_service.message_query()
        .where(
            Message.chat_id == chat.id,
            Message.sender_id == user.id,
            Message.state == MessageState.SCHEDULED,
        )
        .order_by(Message.scheduled_at.asc())
    )
    return await _messages_out(session, list(result.scalars().all()), user, chat)


@router.get(
    "/chats/{chat_id}/messages/search",
    response_model=list[MessageOut],
    summary="Search inside a chat",
)
async def search_in_chat(
    chat_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUser,
    _: Annotated[None, Depends(limit_write)],
    q: Annotated[str, Query(min_length=1, max_length=128)] = "",
) -> list[MessageOut]:
    chat, _searcher = await get_chat_membership(session, chat_id, user.id)
    rows = await message_service.search_in_chat(session, chat, user, q)
    return await _messages_out(session, rows, user, chat)


@router.get(
    "/chats/{chat_id}/messages/around/{message_id}",
    response_model=list[MessageOut],
    summary="Context around a message (jump-to-message)",
)
async def messages_around(
    chat_id: uuid.UUID,
    message_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUser,
    radius: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[MessageOut]:
    chat, _ = await get_chat_membership(session, chat_id, user.id)
    rows = await message_service.around_message(session, chat, user, message_id, radius=radius)
    return await _messages_out(session, rows, user, chat)


@router.get(
    "/messages/starred",
    response_model=CursorPage[MessageOut],
    summary="Your Saved Messages",
)
async def starred_messages(
    session: SessionDep, page: Pagination, user: CurrentUser
) -> CursorPage[MessageOut]:
    result = await session.execute(
        message_service.message_query()
        .join(StarredMessage, StarredMessage.message_id == Message.id)
        .where(StarredMessage.user_id == user.id)
        .order_by(StarredMessage.created_at.desc())
        .limit(page.fetch_limit)
    )
    rows = list(result.scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]

    items: list[MessageOut] = []
    for message in visible:
        chat = await session.get(Chat, message.chat_id)
        if chat is None:
            continue
        items.extend(await _messages_out(session, [message], user, chat))
    return CursorPage[MessageOut](items=items, next_cursor=None, has_more=has_more)


@router.get(
    "/chats/{chat_id}/typing",
    response_model=list[UserBrief],
    summary="Who is typing right now",
)
async def who_is_typing(
    chat_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> list[UserBrief]:
    await get_chat_membership(session, chat_id, user.id)
    typing = await presence.get_typing(chat_id)
    typing.pop(user.id, None)
    if not typing:
        return []
    result = await session.execute(select(User).where(User.id.in_(list(typing))))
    users = list(result.scalars().all())
    briefs = await serializers.user_briefs(session, users)
    return [briefs[u.id] for u in users]
