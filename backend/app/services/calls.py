"""Call signalling.

The server does three things: authorise the call, relay SDP/ICE over WebSocket, and record the
log. Media never touches it — peers connect directly, or through a TURN relay when NAT prevents
that.

Honest scope: no SFU is bundled, so group calls beyond a handful of participants would need a
media server. Stated in ROADMAP rather than implied.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.events import call_incoming, call_signal
from app.core.exceptions import BadRequest, Conflict, NotFound, PermissionDenied
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models import (
    Call,
    CallKind,
    CallParticipant,
    CallState,
    Chat,
    ChatKind,
    ChatMember,
    ChatMemberRole,
    NotificationKind,
    User,
)
from app.services import affinity, notifier, visibility
from app.utils.ids import uuid7

logger = get_logger("calls")

RING_TIMEOUT_SECONDS = 45


def ice_servers() -> list[dict]:
    """ICE configuration handed to the client.

    A public STUN server is enough for most home networks. Symmetric NAT needs TURN, which is
    deployment-specific credentials — hence configurable rather than hard-coded.
    """
    servers: list[dict] = [{"urls": ["stun:stun.l.google.com:19302"]}]
    turn_url = getattr(settings, "TURN_URL", "")
    if turn_url:
        servers.append(
            {
                "urls": [turn_url],
                "username": getattr(settings, "TURN_USERNAME", ""),
                "credential": getattr(settings, "TURN_CREDENTIAL", ""),
            }
        )
    return servers


async def start_call(
    session: AsyncSession,
    initiator: User,
    *,
    chat_id: uuid.UUID | None = None,
    peer_id: uuid.UUID | None = None,
    kind: CallKind = CallKind.AUDIO,
) -> Call:
    if chat_id is None and peer_id is None:
        raise BadRequest("Provide a chat or a user to call")

    participants: list[uuid.UUID] = []
    resolved_chat: Chat | None = None

    if peer_id is not None:
        peer = await session.get(User, peer_id)
        if peer is None or peer.deleted_at is not None:
            raise NotFound("User not found")
        allowed, reason = await visibility.can_message(session, initiator, peer)
        if not allowed:
            raise PermissionDenied("You cannot call this account", code=reason)

        from app.services.chats import open_direct_chat

        resolved_chat, _ = await open_direct_chat(session, initiator, peer)
        participants = [peer_id]
    else:
        from app.core.permissions import get_chat_membership, require_admin_right

        resolved_chat, member = await get_chat_membership(session, chat_id, initiator.id)  # type: ignore[arg-type]
        if resolved_chat.kind == ChatKind.CHANNEL:
            require_admin_right(resolved_chat, member, "manage_call")
        result = await session.execute(
            select(ChatMember.user_id).where(
                ChatMember.chat_id == resolved_chat.id,
                ChatMember.user_id != initiator.id,
                ChatMember.role.not_in([ChatMemberRole.LEFT, ChatMemberRole.BANNED]),
            )
        )
        participants = list(result.scalars().all())
        kind = CallKind.GROUP_VIDEO if kind == CallKind.VIDEO else CallKind.GROUP_AUDIO

    # One live call per chat: a second concurrent call would split the room.
    active = await session.execute(
        select(Call).where(
            Call.chat_id == resolved_chat.id,
            Call.state.in_([CallState.RINGING, CallState.ACTIVE]),
        )
    )
    if active.scalar_one_or_none() is not None:
        raise Conflict("A call is already in progress in this chat")

    call = Call(
        id=uuid7(),
        chat_id=resolved_chat.id,
        initiator_id=initiator.id,
        kind=kind,
        state=CallState.RINGING,
        is_video=kind in (CallKind.VIDEO, CallKind.GROUP_VIDEO),
    )
    session.add(call)
    await session.flush()

    now = utcnow()
    session.add(
        CallParticipant(
            call_id=call.id,
            user_id=initiator.id,
            joined_at=now,
            answered=True,
            is_video_enabled=call.is_video,
            created_at=now,
        )
    )
    for participant_id in participants:
        session.add(CallParticipant(call_id=call.id, user_id=participant_id, created_at=now))
    await session.flush()

    await call_incoming(
        participants,
        {
            "call_id": str(call.id),
            "chat_id": str(resolved_chat.id),
            "from": str(initiator.id),
            "kind": str(kind),
            "is_video": call.is_video,
        },
    )
    logger.info("calls.started", call_id=str(call.id), kind=str(kind))
    return call


async def answer_call(session: AsyncSession, call: Call, actor: User) -> Call:
    participant = await _participant(session, call, actor.id)
    if call.state not in (CallState.RINGING, CallState.ACTIVE):
        raise BadRequest("This call is no longer active", code="call_not_active")

    now = utcnow()
    participant.answered = True
    participant.joined_at = now
    if call.state == CallState.RINGING:
        call.state = CallState.ACTIVE
        call.started_at = now

    await call_signal(call.id, "call.answered", {"call_id": str(call.id), "user_id": str(actor.id)})
    await affinity.record(session, actor.id, call.initiator_id, signal="call")
    return call


async def decline_call(session: AsyncSession, call: Call, actor: User) -> Call:
    participant = await _participant(session, call, actor.id)
    participant.left_at = utcnow()

    # A 1:1 decline ends the call; in a group it just means one person passed.
    others = await session.execute(
        select(CallParticipant).where(
            CallParticipant.call_id == call.id,
            CallParticipant.user_id != actor.id,
            CallParticipant.answered.is_(True),
        )
    )
    if len(list(others.scalars().all())) <= 1 and call.state == CallState.RINGING:
        call.state = CallState.DECLINED
        call.ended_at = utcnow()
        call.end_reason = "declined"
        await notifier.create(
            session,
            user_id=call.initiator_id,
            actor_id=actor.id,
            kind=NotificationKind.CALL_MISSED,
            body="declined your call",
            deep_link=f"/chats/{call.chat_id}",
        )

    await call_signal(call.id, "call.declined", {"call_id": str(call.id), "user_id": str(actor.id)})
    return call


async def end_call(
    session: AsyncSession, call: Call, actor: User, *, reason: str = "hangup"
) -> Call:
    await _participant(session, call, actor.id)
    now = utcnow()

    if call.state in (CallState.ENDED, CallState.DECLINED, CallState.MISSED):
        return call

    was_answered = call.started_at is not None
    call.state = CallState.ENDED if was_answered else CallState.MISSED
    call.ended_at = now
    call.end_reason = reason
    if was_answered and call.started_at is not None:
        call.duration_seconds = int((now - call.started_at).total_seconds())

    result = await session.execute(
        select(CallParticipant).where(
            CallParticipant.call_id == call.id, CallParticipant.left_at.is_(None)
        )
    )
    for participant in result.scalars().all():
        participant.left_at = now

    if not was_answered:
        # A missed call is worth a notification; a completed one is already in the chat log.
        missed = await session.execute(
            select(CallParticipant.user_id).where(
                CallParticipant.call_id == call.id,
                CallParticipant.answered.is_(False),
            )
        )
        for user_id in missed.scalars().all():
            await notifier.create(
                session,
                user_id=user_id,
                actor_id=call.initiator_id,
                kind=NotificationKind.CALL_MISSED,
                body="called you",
                deep_link=f"/chats/{call.chat_id}",
            )

    await _write_call_log_message(session, call)
    await call_signal(
        call.id,
        "call.ended",
        {
            "call_id": str(call.id),
            "reason": reason,
            "duration": call.duration_seconds,
        },
    )
    logger.info("calls.ended", call_id=str(call.id), duration=call.duration_seconds)
    return call


async def _write_call_log_message(session: AsyncSession, call: Call) -> None:
    """Leave a record in the chat, the way every messaging app does."""
    from app.models import Message, MessageKind

    if call.chat_id is None:
        return
    chat = await session.get(Chat, call.chat_id)
    if chat is None:
        return

    label = {
        CallState.ENDED: f"Call · {call.duration_seconds // 60}m {call.duration_seconds % 60}s",
        CallState.MISSED: "Missed call",
        CallState.DECLINED: "Call declined",
    }.get(call.state, "Call")

    seq = chat.message_count + 1
    chat.message_count = seq
    message = Message(
        id=uuid7(),
        chat_id=chat.id,
        seq=seq,
        sender_id=call.initiator_id,
        kind=MessageKind.CALL,
        body=label,
        is_service=True,
        is_silent=True,
        payload={
            "call_id": str(call.id),
            "state": str(call.state),
            "duration_seconds": call.duration_seconds,
            "is_video": call.is_video,
        },
    )
    session.add(message)
    chat.last_message_id = message.id
    chat.last_message_at = utcnow()


async def _participant(session: AsyncSession, call: Call, user_id: uuid.UUID) -> CallParticipant:
    result = await session.execute(
        select(CallParticipant).where(
            CallParticipant.call_id == call.id, CallParticipant.user_id == user_id
        )
    )
    participant = result.scalar_one_or_none()
    if participant is None:
        raise PermissionDenied("You are not part of this call")
    return participant


async def relay_signal(
    session: AsyncSession, call_id: uuid.UUID, actor: User, *, event: str, payload: dict
) -> None:
    """Relay an SDP offer/answer or ICE candidate to the other peers.

    Membership is re-checked on *every* frame. Checking only at call setup would let a
    participant who was removed keep injecting candidates.
    """
    call = await session.get(Call, call_id)
    if call is None:
        raise NotFound("Call not found")
    if call.state in (CallState.ENDED, CallState.DECLINED):
        raise BadRequest("This call has ended", code="call_ended")
    await _participant(session, call, actor.id)

    await call_signal(call.id, event, {**payload, "from": str(actor.id), "call_id": str(call.id)})


async def expire_ringing(session: AsyncSession) -> int:
    """Mark long-ringing calls as missed. Run by the beat schedule."""
    cutoff = utcnow() - timedelta(seconds=RING_TIMEOUT_SECONDS)
    result = await session.execute(
        select(Call).where(Call.state == CallState.RINGING, Call.created_at < cutoff)
    )
    stale = list(result.scalars().all())
    for call in stale:
        call.state = CallState.MISSED
        call.ended_at = utcnow()
        call.end_reason = "timeout"
        await _write_call_log_message(session, call)
        await call_signal(
            call.id, "call.ended", {"call_id": str(call.id), "reason": "timeout", "duration": 0}
        )
    return len(stale)


async def history(session: AsyncSession, user: User, *, limit: int = 50) -> list[Call]:
    result = await session.execute(
        select(Call)
        .join(CallParticipant, CallParticipant.call_id == Call.id)
        .where(CallParticipant.user_id == user.id)
        .order_by(Call.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars().unique().all())
