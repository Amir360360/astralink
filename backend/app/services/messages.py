"""Message send, edit, delete, forward, react, read.

Three mechanisms carry most of the weight:

**Sequence allocation.** ``UPDATE chats SET message_count = message_count + 1 RETURNING`` is a
single atomic statement. Two concurrent sends therefore serialise on that row and get distinct,
gapless sequence numbers, with no application-level lock and no chance of a duplicate.

**Idempotency.** ``client_id`` is a unique index over ``(chat_id, sender_id, client_id)``. A
client replaying its offline queue after a reconnect gets the *original* message back rather
than a duplicate — which is the difference between a robust offline mode and a chat full of
double-sent messages.

**Unread counters.** One ``UPDATE ... WHERE chat_id = ? AND user_id <> sender`` bumps every
recipient's counter. In a 200 000-member group that is one statement, not 200 000.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.core.events import (
    message_deleted,
    message_edited,
    message_new,
    message_read,
    reaction_changed,
)
from app.core.exceptions import BadRequest, NotFound, PermissionDenied
from app.core.logging import get_logger
from app.core.pagination import PageRequest, encode_cursor
from app.db.base import utcnow
from app.models import (
    Chat,
    ChatKind,
    ChatMember,
    ChatMemberRole,
    ChatTopic,
    EntityKind,
    Media,
    MediaState,
    Message,
    MessageDeletion,
    MessageEntity,
    MessageKind,
    MessageMedia,
    MessageState,
    NotificationKind,
    Reaction,
    ReadReceipt,
    StarredMessage,
    User,
)
from app.services import affinity, cache, notifier
from app.services import chats as chat_service
from app.utils import text as text_utils
from app.utils.ids import uuid7

logger = get_logger("messages")

MAX_ENTITIES_PER_MESSAGE = 200


def message_query():
    return select(Message).options(
        selectinload(Message.entities),
        selectinload(Message.attachments)
        .selectinload(MessageMedia.media)
        .selectinload(Media.renditions),
        selectinload(Message.reactions),
    )


async def load_message(session: AsyncSession, message_id: uuid.UUID) -> Message:
    """Re-read a message with every relationship eagerly loaded.

    Needed after a create or edit: a freshly ``session.add()``-ed object has unloaded
    relationships, and touching one outside a greenlet context raises ``MissingGreenlet``. One
    extra indexed primary-key read is a small price for a correctly hydrated response.
    """
    result = await session.execute(message_query().where(Message.id == message_id))
    loaded = result.scalars().first()
    if loaded is None:
        raise NotFound("Message not found")
    return loaded


async def _allocate_seq(session: AsyncSession, chat_id: uuid.UUID) -> int:
    """Atomic per-chat sequence allocation."""
    result = await session.execute(
        update(Chat)
        .where(Chat.id == chat_id)
        .values(message_count=Chat.message_count + 1)
        .returning(Chat.message_count)
    )
    seq = result.scalar_one_or_none()
    if seq is None:
        raise NotFound("Chat not found")
    return int(seq)


def _resolve_kind(
    declared: str, media_kinds: list[str], has_sticker: bool, has_post: bool
) -> MessageKind:
    """Infer the message kind from its content so clients cannot mislabel it."""
    if has_sticker:
        return MessageKind.STICKER
    if has_post:
        return MessageKind.POST_SHARE
    if len(media_kinds) > 1:
        return MessageKind.ALBUM
    if media_kinds:
        mapping = {
            "image": MessageKind.PHOTO,
            "gif": MessageKind.GIF,
            "video": MessageKind.VIDEO,
            "video_note": MessageKind.VIDEO_NOTE,
            "voice": MessageKind.VOICE,
            "audio": MessageKind.FILE,
            "file": MessageKind.FILE,
            "sticker": MessageKind.STICKER,
        }
        return mapping.get(media_kinds[0], MessageKind.FILE)
    try:
        return MessageKind(declared)
    except ValueError:
        return MessageKind.TEXT


async def send_message(
    session: AsyncSession,
    chat: Chat,
    member: ChatMember,
    sender: User,
    *,
    text: str = "",
    entities: list[dict] | None = None,
    kind: str = "text",
    media_ids: list[uuid.UUID] | None = None,
    reply_to_id: uuid.UUID | None = None,
    topic_id: uuid.UUID | None = None,
    sticker_id: uuid.UUID | None = None,
    shared_post_id: uuid.UUID | None = None,
    silent: bool = False,
    spoiler: bool = False,
    client_id: str | None = None,
    scheduled_at: datetime | None = None,
    location: dict | None = None,
    payload: dict | None = None,
    bot_id: uuid.UUID | None = None,
    inline_keyboard: list | None = None,
) -> Message:
    # Idempotency: a replayed offline queue must not duplicate.
    if client_id:
        existing = await session.execute(
            message_query().where(
                Message.chat_id == chat.id,
                Message.sender_id == sender.id,
                Message.client_id == client_id,
            )
        )
        duplicate = existing.scalars().first()
        if duplicate is not None:
            logger.info("messages.idempotent_replay", message_id=str(duplicate.id))
            return duplicate

    media: list[Media] = []
    if media_ids:
        result = await session.execute(
            select(Media).where(Media.id.in_(media_ids), Media.owner_id == sender.id)
        )
        media = list(result.scalars().all())
        if len(media) != len(set(media_ids)):
            raise NotFound("Some attachments do not exist or are not yours")
        unready = [str(m.id) for m in media if m.state != MediaState.READY]
        if unready:
            raise BadRequest(
                "Attachments are still processing",
                code="media_not_ready",
                detail={"media_ids": unready},
            )
        media.sort(key=lambda m: media_ids.index(m.id))

    if topic_id is not None:
        topic = await session.get(ChatTopic, topic_id)
        if topic is None or topic.chat_id != chat.id:
            raise NotFound("Topic not found")
        if topic.is_closed and not member.is_admin:
            raise PermissionDenied("This topic is closed")

    if reply_to_id is not None:
        parent = await session.get(Message, reply_to_id)
        if parent is None or parent.chat_id != chat.id:
            raise NotFound("The message you are replying to was not found")

    cleaned = text_utils.strip_control_chars(text)[: settings.MAX_MESSAGE_LENGTH]
    is_scheduled = scheduled_at is not None and scheduled_at > utcnow()

    seq = await _allocate_seq(session, chat.id)
    message = Message(
        id=uuid7(),
        chat_id=chat.id,
        seq=seq,
        sender_id=sender.id,
        bot_id=bot_id,
        topic_id=topic_id,
        kind=_resolve_kind(
            kind, [str(m.kind) for m in media], sticker_id is not None, shared_post_id is not None
        ),
        state=MessageState.SCHEDULED if is_scheduled else MessageState.SENT,
        body=cleaned,
        client_id=client_id,
        reply_to_id=reply_to_id,
        sticker_id=sticker_id,
        shared_post_id=shared_post_id,
        is_silent=silent,
        scheduled_at=scheduled_at if is_scheduled else None,
        payload=payload or {},
        inline_keyboard=inline_keyboard,
    )
    if location:
        message.location_lat = location.get("lat")
        message.location_lng = location.get("lng")
        message.kind = MessageKind.LOCATION

    if len(media) > 1:
        message.album_id = uuid7()

    # Secret-chat self-destruct timer.
    if chat.self_destruct_seconds > 0:
        message.self_destruct_at = utcnow() + timedelta(seconds=chat.self_destruct_seconds)

    session.add(message)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        if client_id:
            existing = await session.execute(
                message_query().where(
                    Message.chat_id == chat.id,
                    Message.sender_id == sender.id,
                    Message.client_id == client_id,
                )
            )
            duplicate = existing.scalars().first()
            if duplicate is not None:
                return duplicate
        raise

    _attach_entities(session, message, cleaned, entities)

    for position, item in enumerate(media):
        session.add(
            MessageMedia(
                message_id=message.id, media_id=item.id, position=position, spoiler=spoiler
            )
        )

    if is_scheduled:
        await session.flush()
        return message

    await _finalise_send(session, chat, member, sender, message, topic_id)
    return message


def _attach_entities(
    session: AsyncSession, message: Message, body: str, provided: list[dict] | None
) -> None:
    """Persist client-supplied formatting plus server-derived auto-entities.

    Auto-entities are always recomputed server-side: a client that "forgets" to mark a URL must
    not produce a message where the link is dead for everyone else.
    """
    combined: list[dict] = list(provided or [])
    known = {(e.get("type"), e.get("offset"), e.get("length")) for e in combined}
    for auto in text_utils.auto_entities(body):
        if (auto["type"], auto["offset"], auto["length"]) not in known:
            combined.append(auto)

    body_length = text_utils.utf16_len(body)
    for entity in combined[:MAX_ENTITIES_PER_MESSAGE]:
        try:
            kind = EntityKind(entity["type"])
        except (KeyError, ValueError):
            continue
        offset = int(entity.get("offset", 0))
        length = int(entity.get("length", 0))
        # Reject ranges that fall outside the text: a bad offset would corrupt rendering.
        if length <= 0 or offset < 0 or offset + length > body_length:
            continue
        session.add(
            MessageEntity(
                message_id=message.id,
                kind=kind,
                offset=offset,
                length=length,
                url=(entity.get("url") or None),
                language=(entity.get("language") or None),
            )
        )


async def _finalise_send(
    session: AsyncSession,
    chat: Chat,
    member: ChatMember,
    sender: User,
    message: Message,
    topic_id: uuid.UUID | None,
) -> None:
    """Post-send bookkeeping: chat pointers, unread counts, notifications, realtime."""
    now = utcnow()
    chat.last_message_id = message.id
    chat.last_message_at = now
    member.last_message_sent_at = now
    member.last_read_message_id = message.id
    member.last_read_at = now

    if topic_id is not None:
        await session.execute(
            update(ChatTopic)
            .where(ChatTopic.id == topic_id)
            .values(message_count=ChatTopic.message_count + 1, last_message_at=now)
        )

    if not message.is_silent:
        # One statement for every recipient's unread counter.
        await session.execute(
            update(ChatMember)
            .where(
                ChatMember.chat_id == chat.id,
                ChatMember.user_id != sender.id,
                ChatMember.role.not_in([ChatMemberRole.LEFT, ChatMemberRole.BANNED]),
            )
            .values(unread_count=ChatMember.unread_count + 1)
        )

    mentioned_ids = await _resolve_mentions(session, chat, message.body)
    if mentioned_ids:
        await session.execute(
            update(ChatMember)
            .where(ChatMember.chat_id == chat.id, ChatMember.user_id.in_(mentioned_ids))
            .values(unread_mention_count=ChatMember.unread_mention_count + 1)
        )

    await session.flush()

    recipient_ids = await chat_service.channel_subscriber_ids(session, chat.id)
    others = [uid for uid in recipient_ids if uid != sender.id]

    await message_new(
        chat.id,
        recipient_ids,
        {
            "id": str(message.id),
            "chat_id": str(chat.id),
            "seq": message.seq,
            "kind": str(message.kind),
            "sender_id": str(sender.id),
            "body": message.body,
            "client_id": message.client_id,
            "topic_id": str(topic_id) if topic_id else None,
            "reply_to_id": str(message.reply_to_id) if message.reply_to_id else None,
            "created_at": message.created_at.isoformat(),
        },
    )
    await cache.invalidate_chat_list(*recipient_ids)

    # Notification policy: DMs always notify; groups only on mention or reply, because a busy
    # group would otherwise generate a notification per message.
    if not message.is_silent:
        if chat.kind == ChatKind.DIRECT:
            for recipient_id in others:
                await notifier.create(
                    session,
                    user_id=recipient_id,
                    actor_id=sender.id,
                    kind=NotificationKind.MESSAGE,
                    target_type="chat",
                    target_id=chat.id,
                    body=chat_service.preview_for(message),
                    deep_link=f"/chats/{chat.id}",
                )
                await affinity.record(session, sender.id, recipient_id, signal="dm")
        elif chat.kind == ChatKind.CHANNEL:
            await notifier.create_bulk(
                session,
                user_ids=others,
                actor_id=sender.id,
                kind=NotificationKind.CHANNEL_POST,
                target_type="chat",
                target_id=chat.id,
                body=chat_service.preview_for(message),
                deep_link=f"/chats/{chat.id}",
            )
        else:
            targets = set(mentioned_ids)
            if message.reply_to_id:
                parent = await session.get(Message, message.reply_to_id)
                if parent is not None and parent.sender_id and parent.sender_id != sender.id:
                    targets.add(parent.sender_id)
            for recipient_id in targets:
                await notifier.create(
                    session,
                    user_id=recipient_id,
                    actor_id=sender.id,
                    kind=NotificationKind.MENTION,
                    target_type="chat",
                    target_id=chat.id,
                    body=chat_service.preview_for(message),
                    deep_link=f"/chats/{chat.id}",
                )

    from app.workers.tasks import index_message

    index_message.delay(str(message.id))


async def _resolve_mentions(session: AsyncSession, chat: Chat, body: str) -> list[uuid.UUID]:
    """Only *members* of the chat can be mentioned — otherwise @-mentioning a stranger would
    push a notification for a conversation they cannot even read."""
    usernames = text_utils.extract_mentions(body)[:20]
    if not usernames:
        return []
    result = await session.execute(
        select(User.id)
        .join(ChatMember, ChatMember.user_id == User.id)
        .where(
            User.username_lower.in_(usernames),
            ChatMember.chat_id == chat.id,
            ChatMember.role.not_in([ChatMemberRole.LEFT, ChatMemberRole.BANNED]),
        )
    )
    return list(result.scalars().all())


# --------------------------------------------------------------------- history
async def history(
    session: AsyncSession,
    chat: Chat,
    viewer: User,
    page: PageRequest,
    *,
    topic_id: uuid.UUID | None = None,
    direction: str = "older",
) -> tuple[list[Message], str | None, bool]:
    """Keyset-paginated history, bidirectional.

    ``direction=newer`` supports "jump to message" — the client loads around a target sequence
    by paging both ways from it.
    """
    deleted_for_me = select(MessageDeletion.message_id).where(MessageDeletion.user_id == viewer.id)
    query = (
        message_query()
        .where(
            Message.chat_id == chat.id,
            Message.state != MessageState.SCHEDULED,
            Message.id.not_in(deleted_for_me),
        )
        .limit(page.fetch_limit)
    )
    if topic_id is not None:
        query = query.where(Message.topic_id == topic_id)

    cursor_seq = page.cursor_value("q")
    if direction == "newer":
        query = query.order_by(Message.seq.asc())
        if cursor_seq is not None:
            query = query.where(Message.seq > int(cursor_seq))
    else:
        query = query.order_by(Message.seq.desc())
        if cursor_seq is not None:
            query = query.where(Message.seq < int(cursor_seq))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    next_cursor = encode_cursor({"q": visible[-1].seq}) if has_more and visible else None
    return visible, next_cursor, has_more


async def around_message(
    session: AsyncSession, chat: Chat, viewer: User, message_id: uuid.UUID, *, radius: int = 20
) -> list[Message]:
    """Context window around a message, for "jump to message" from search."""
    anchor = await session.get(Message, message_id)
    if anchor is None or anchor.chat_id != chat.id:
        raise NotFound("Message not found")

    deleted_for_me = select(MessageDeletion.message_id).where(MessageDeletion.user_id == viewer.id)
    result = await session.execute(
        message_query()
        .where(
            Message.chat_id == chat.id,
            Message.seq.between(anchor.seq - radius, anchor.seq + radius),
            Message.state != MessageState.SCHEDULED,
            Message.id.not_in(deleted_for_me),
        )
        .order_by(Message.seq.asc())
    )
    return list(result.scalars().all())


# --------------------------------------------------------------------- mutate
async def edit_message(
    session: AsyncSession, message: Message, actor: User, *, text: str, entities: list[dict] | None
) -> Message:
    if message.sender_id != actor.id:
        raise PermissionDenied("You can only edit your own messages")
    if message.state == MessageState.DELETED:
        raise BadRequest("This message was deleted", code="message_deleted")

    cleaned = text_utils.strip_control_chars(text)[: settings.MAX_MESSAGE_LENGTH]
    message.body = cleaned
    message.edited_at = utcnow()
    message.state = MessageState.EDITED

    await session.execute(delete(MessageEntity).where(MessageEntity.message_id == message.id))
    _attach_entities(session, message, cleaned, entities)
    await session.flush()

    await message_edited(
        message.chat_id,
        {
            "message_id": str(message.id),
            "chat_id": str(message.chat_id),
            "text": cleaned,
            "edited_at": message.edited_at.isoformat(),
        },
    )
    return message


async def delete_message(
    session: AsyncSession,
    message: Message,
    chat: Chat,
    member: ChatMember,
    actor: User,
    *,
    for_everyone: bool,
) -> bool:
    if for_everyone:
        is_author = message.sender_id == actor.id
        can_moderate = member.is_admin and (member.admin_rights or {}).get("delete_messages")
        if not (is_author or can_moderate or actor.is_staff):
            raise PermissionDenied("You cannot delete this message for everyone")

        message.state = MessageState.DELETED
        message.body = ""
        await session.execute(delete(MessageEntity).where(MessageEntity.message_id == message.id))
        await session.execute(delete(MessageMedia).where(MessageMedia.message_id == message.id))
        await session.flush()
        await message_deleted(chat.id, message.id, for_everyone=True)
    else:
        session.add(MessageDeletion(message_id=message.id, user_id=actor.id, created_at=utcnow()))
        await session.flush()

    await cache.invalidate_chat_list(*await chat_service.channel_subscriber_ids(session, chat.id))
    return True


async def forward_messages(
    session: AsyncSession,
    source: Message,
    actor: User,
    target_chat_ids: list[uuid.UUID],
    *,
    hide_sender: bool = False,
) -> list[Message]:
    """Forward with attribution.

    Attribution is copied from the *original* author, not the forwarder, and chained forwards
    keep pointing at the true origin — otherwise a quote could be laundered through a chain of
    forwards until it looks like someone else said it.
    """
    from app.core.permissions import get_chat_membership, require_can_send

    original_user_id = source.forward_from_user_id or source.sender_id
    original_chat_id = source.forward_from_chat_id or source.chat_id
    original_message_id = source.forward_from_message_id or source.id

    # Read the source's entities and attachments explicitly. The caller may hold a message that
    # was just created (relationships unloaded), and a lazy load here would raise MissingGreenlet.
    source_entities = list(
        (await session.execute(select(MessageEntity).where(MessageEntity.message_id == source.id)))
        .scalars()
        .all()
    )
    source_attachments = list(
        (
            await session.execute(
                select(MessageMedia)
                .where(MessageMedia.message_id == source.id)
                .order_by(MessageMedia.position)
            )
        )
        .scalars()
        .all()
    )

    created: list[Message] = []
    for chat_id in target_chat_ids[:20]:
        chat, member = await get_chat_membership(session, chat_id, actor.id)
        await require_can_send(session, chat, member)

        seq = await _allocate_seq(session, chat.id)
        copy = Message(
            id=uuid7(),
            chat_id=chat.id,
            seq=seq,
            sender_id=actor.id,
            kind=source.kind,
            body=source.body,
            forward_from_message_id=original_message_id,
            forward_from_user_id=None if hide_sender else original_user_id,
            forward_from_chat_id=None if hide_sender else original_chat_id,
            shared_post_id=source.shared_post_id,
            sticker_id=source.sticker_id,
            payload=source.payload,
        )
        session.add(copy)
        await session.flush()

        for entity in source_entities:
            session.add(
                MessageEntity(
                    message_id=copy.id,
                    kind=entity.kind,
                    offset=entity.offset,
                    length=entity.length,
                    url=entity.url,
                    language=entity.language,
                )
            )
        for attachment in source_attachments:
            session.add(
                MessageMedia(
                    message_id=copy.id,
                    media_id=attachment.media_id,
                    position=attachment.position,
                    spoiler=attachment.spoiler,
                    caption=attachment.caption,
                )
            )

        await _finalise_send(session, chat, member, actor, copy, None)
        created.append(copy)
    return created


async def toggle_reaction(
    session: AsyncSession, message: Message, actor: User, emoji: str
) -> tuple[bool, int]:
    """Toggle a reaction. Returns ``(added, total_reaction_count)``."""
    trimmed = emoji.strip()[:32]
    if not trimmed:
        raise BadRequest("Reaction emoji is required")

    existing = await session.execute(
        select(Reaction).where(
            Reaction.message_id == message.id,
            Reaction.user_id == actor.id,
            Reaction.emoji == trimmed,
        )
    )
    record = existing.scalar_one_or_none()

    if record is not None:
        await session.delete(record)
        message.reaction_count = max(0, message.reaction_count - 1)
        added = False
    else:
        session.add(
            Reaction(message_id=message.id, user_id=actor.id, emoji=trimmed, created_at=utcnow())
        )
        message.reaction_count += 1
        added = True
        if message.sender_id and message.sender_id != actor.id:
            await affinity.record(session, actor.id, message.sender_id, signal="like")

    await session.flush()
    await reaction_changed(message.chat_id, message.id, actor.id, trimmed, added=added)
    return added, message.reaction_count


async def reaction_summary(
    session: AsyncSession, message_ids: list[uuid.UUID], viewer_id: uuid.UUID
) -> dict[uuid.UUID, list[dict]]:
    """Grouped reaction counts for a page of messages, in one aggregate query."""
    if not message_ids:
        return {}
    result = await session.execute(
        select(
            Reaction.message_id,
            Reaction.emoji,
            func.count().label("total"),
            # bool_or over the group tells us whether the viewer is among the reactors,
            # without a second query or a self-join.
            func.bool_or(Reaction.user_id == viewer_id).label("mine"),
        )
        .where(Reaction.message_id.in_(message_ids))
        .group_by(Reaction.message_id, Reaction.emoji)
        .order_by(func.count().desc())
    )
    grouped: dict[uuid.UUID, list[dict]] = {}
    for message_id, emoji, total, mine in result.all():
        grouped.setdefault(message_id, []).append(
            {"emoji": emoji, "count": int(total), "reacted_by_me": bool(mine)}
        )
    return grouped


async def mark_read(
    session: AsyncSession,
    chat: Chat,
    member: ChatMember,
    actor: User,
    *,
    up_to_seq: int,
) -> int:
    """Advance the read watermark. Idempotent and monotonic."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    now = utcnow()
    await session.execute(
        pg_insert(ReadReceipt)
        .values(
            id=uuid7(),
            chat_id=chat.id,
            user_id=actor.id,
            up_to_seq=up_to_seq,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[ReadReceipt.chat_id, ReadReceipt.user_id],
            # GREATEST so an out-of-order request cannot move the watermark backwards.
            set_={"up_to_seq": func.greatest(ReadReceipt.up_to_seq, up_to_seq), "updated_at": now},
        )
    )

    remaining = await session.scalar(
        select(func.count())
        .select_from(Message)
        .where(
            Message.chat_id == chat.id,
            Message.seq > up_to_seq,
            Message.sender_id != actor.id,
            Message.state != MessageState.SCHEDULED,
        )
    )
    member.unread_count = int(remaining or 0)
    member.unread_mention_count = 0 if member.unread_count == 0 else member.unread_mention_count
    member.last_read_at = now

    anchor = await session.execute(
        select(Message.id).where(Message.chat_id == chat.id, Message.seq == up_to_seq)
    )
    anchor_id = anchor.scalar_one_or_none()
    if anchor_id is not None:
        member.last_read_message_id = anchor_id

    await cache.invalidate_chat_list(actor.id)
    if actor.read_receipts_enabled:
        await message_read(chat.id, actor.id, up_to_seq)
    return member.unread_count


async def read_receipts_for(
    session: AsyncSession, chat: Chat, up_to_seq: int
) -> list[tuple[User, ReadReceipt]]:
    result = await session.execute(
        select(User, ReadReceipt)
        .join(ReadReceipt, ReadReceipt.user_id == User.id)
        .where(
            ReadReceipt.chat_id == chat.id,
            ReadReceipt.up_to_seq >= up_to_seq,
            User.read_receipts_enabled.is_(True),
        )
        .order_by(ReadReceipt.updated_at.desc())
        .limit(100)
    )
    return [(user, receipt) for user, receipt in result.all()]


async def toggle_star(
    session: AsyncSession, message: Message, actor: User, *, note: str = ""
) -> bool:
    existing = await session.execute(
        select(StarredMessage).where(
            StarredMessage.user_id == actor.id, StarredMessage.message_id == message.id
        )
    )
    record = existing.scalar_one_or_none()
    if record is not None:
        await session.delete(record)
        return False
    session.add(
        StarredMessage(
            user_id=actor.id, message_id=message.id, note=note[:1000], created_at=utcnow()
        )
    )
    return True


async def set_pinned(session: AsyncSession, chat: Chat, message: Message, *, pinned: bool) -> None:
    message.is_pinned = pinned
    chat.pinned_message_id = message.id if pinned else None


async def search_in_chat(
    session: AsyncSession, chat: Chat, viewer: User, query_text: str, *, limit: int = 40
) -> list[Message]:
    """In-chat search using the PostgreSQL GIN index from migration 0002.

    Local rather than via Meilisearch: the result set is bounded by one chat, the index is
    already there, and skipping a network hop makes this feel instant.
    """
    from sqlalchemy import text as sql_text

    deleted_for_me = select(MessageDeletion.message_id).where(MessageDeletion.user_id == viewer.id)
    result = await session.execute(
        message_query()
        .where(
            Message.chat_id == chat.id,
            Message.state != MessageState.SCHEDULED,
            Message.id.not_in(deleted_for_me),
            or_(
                sql_text("body_tsv @@ plainto_tsquery('simple', :q)").bindparams(q=query_text),
                Message.body.ilike(f"%{query_text}%"),
            ),
        )
        .order_by(Message.seq.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def publish_due_scheduled(session: AsyncSession, *, limit: int = 200) -> int:
    """Send messages whose scheduled time has arrived. Called by the beat schedule."""
    result = await session.execute(
        select(Message)
        .where(Message.state == MessageState.SCHEDULED, Message.scheduled_at <= utcnow())
        .order_by(Message.scheduled_at.asc())
        .limit(limit)
    )
    due = list(result.scalars().all())
    sent = 0
    for message in due:
        chat = await session.get(Chat, message.chat_id)
        if chat is None or chat.deleted_at is not None or message.sender_id is None:
            continue
        member_row = await session.execute(
            select(ChatMember).where(
                ChatMember.chat_id == chat.id, ChatMember.user_id == message.sender_id
            )
        )
        member = member_row.scalar_one_or_none()
        sender = await session.get(User, message.sender_id)
        if member is None or sender is None or not member.is_active:
            continue
        message.state = MessageState.SENT
        message.scheduled_at = None
        await _finalise_send(session, chat, member, sender, message, message.topic_id)
        sent += 1
    return sent


async def purge_self_destructed(session: AsyncSession, *, limit: int = 500) -> int:
    """Erase expired secret-chat messages.

    The row survives (so the sequence stays gapless) but the content is gone. Deleting the row
    outright would create sequence gaps that clients read as "missing messages".
    """
    result = await session.execute(
        select(Message)
        .where(
            Message.self_destruct_at.is_not(None),
            Message.self_destruct_at <= utcnow(),
            Message.state != MessageState.DELETED,
        )
        .limit(limit)
    )
    expired = list(result.scalars().all())
    for message in expired:
        message.state = MessageState.DELETED
        message.body = ""
        await session.execute(delete(MessageEntity).where(MessageEntity.message_id == message.id))
        await session.execute(delete(MessageMedia).where(MessageMedia.message_id == message.id))
        await message_deleted(message.chat_id, message.id, for_everyone=True)
    return len(expired)
