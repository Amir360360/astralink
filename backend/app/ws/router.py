"""The ``/ws`` endpoint and its frame handlers.

Authentication happens *before* ``accept()`` where possible; a socket that cannot prove who it is
never gets upgraded. The query-parameter token exists because the browser WebSocket API cannot
send custom headers — a genuine platform limitation, mitigated by short access-token lifetimes.

Every handler that touches the database opens its own short-lived session. A socket can live for
hours; holding one database connection for that whole time would exhaust the pool with a few
hundred idle users.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from typing import Any

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.config import settings
from app.core.exceptions import AstraError, Unauthorized
from app.core.logging import get_logger
from app.core.security import decode_token
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import User
from app.ws.connection_manager import Connection, manager
from app.ws.protocol import (
    ClientFrame,
    Frame,
    ServerFrame,
    ack_frame,
    error_frame,
    hello_frame,
    parse,
)

logger = get_logger("ws.router")
router = APIRouter()


async def _authenticate(token: str | None) -> tuple[uuid.UUID, str | None]:
    if not token:
        raise Unauthorized("A token is required to open a socket")
    payload = decode_token(token, expected_type="access")
    try:
        return uuid.UUID(payload["sub"]), payload.get("sid")
    except (KeyError, ValueError) as exc:
        raise Unauthorized("Malformed token") from exc


@router.websocket("/ws")
async def websocket_endpoint(
    socket: WebSocket,
    token: str | None = Query(default=None, description="Access token"),
) -> None:
    try:
        user_id, session_id = await _authenticate(token)
    except AstraError:
        # 1008 = policy violation. Closing before accept avoids a half-open upgrade.
        await socket.close(code=1008)
        return

    async with session_scope() as session:
        user = await session.get(User, user_id)
        if user is None or user.deleted_at is not None or not user.is_active:
            await socket.close(code=1008)
            return
        username = user.username

    await socket.accept()
    connection = await manager.register(socket, user_id, session_id)

    from app.services import presence

    await presence.mark_online(user_id)
    manager.send_to_connection(
        connection,
        hello_frame(str(user_id), str(connection.connection_id), sorted(connection.topics)),
    )

    reaper = asyncio.create_task(_idle_watchdog(connection))
    try:
        while True:
            raw = await socket.receive_text()
            connection.last_seen_ms = int(utcnow().timestamp() * 1000)
            try:
                frame = parse(raw)
            except ValueError as exc:
                manager.send_to_connection(connection, error_frame("bad_frame", str(exc)))
                continue

            try:
                await _handle(connection, frame, user_id, username)
            except AstraError as exc:
                manager.send_to_connection(
                    connection, error_frame(exc.code, exc.message, frame.correlation_id)
                )
            except Exception:
                logger.exception("ws.handler_failed", frame=frame.type)
                manager.send_to_connection(
                    connection,
                    error_frame(
                        "internal_error", "Could not process that frame", frame.correlation_id
                    ),
                )
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.debug("ws.socket_error", user_id=str(user_id))
    finally:
        reaper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reaper
        await manager.unregister(connection)
        if not manager.is_online_locally(user_id):
            # Only mark offline when this pod holds no other socket for the user. Other pods'
            # heartbeats keep the Redis key alive regardless.
            await presence.mark_offline(user_id)


async def _idle_watchdog(connection: Connection) -> None:
    """Close a socket that stops heartbeating.

    Without this, a client that vanishes without a TCP FIN (mobile radio switch-off, for
    instance) would look connected indefinitely and keep receiving frames into the void.
    """
    while True:
        await asyncio.sleep(settings.WS_HEARTBEAT_SECONDS)
        idle_ms = int(utcnow().timestamp() * 1000) - connection.last_seen_ms
        if idle_ms > settings.WS_IDLE_TIMEOUT_SECONDS * 1000:
            logger.info("ws.idle_close", user_id=str(connection.user_id), idle_ms=idle_ms)
            with contextlib.suppress(Exception):
                await connection.socket.close(code=1001)
            return


# --------------------------------------------------------------------- dispatch
async def _handle(connection: Connection, frame: Frame, user_id: uuid.UUID, username: str) -> None:
    handler = _HANDLERS.get(frame.type)
    if handler is None:
        manager.send_to_connection(
            connection,
            error_frame("unknown_frame", f"Unsupported frame: {frame.type}", frame.correlation_id),
        )
        return
    await handler(connection, frame, user_id, username)


async def _on_ping(connection: Connection, frame: Frame, *_: Any) -> None:
    from app.services import presence

    await presence.heartbeat(connection.user_id)
    manager.send_to_connection(
        connection, Frame(ServerFrame.PONG.value, {"ts": int(utcnow().timestamp() * 1000)})
    )


async def _on_subscribe(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    """Subscribe to topics, but only after verifying the caller may see each one.

    This check is the security boundary of the whole realtime layer: without it, a client could
    subscribe to ``chat:<someone-else's-id>`` and read a private conversation.
    """
    requested = [str(topic) for topic in frame.data.get("topics", [])][:100]
    permitted: list[str] = []

    async with session_scope() as session:
        for topic in requested:
            if await _may_subscribe(session, user_id, topic):
                permitted.append(topic)

    added = await manager.subscribe(connection, permitted)
    rejected = sorted(set(requested) - set(permitted))
    manager.send_to_connection(
        connection,
        Frame(
            "subscribed",
            {"added": added, "topics": sorted(connection.topics), "rejected": rejected},
            frame.correlation_id,
        ),
    )


async def _may_subscribe(session: Any, user_id: uuid.UUID, topic: str) -> bool:
    kind, _, identifier = topic.partition(":")
    if not identifier:
        return False

    if kind == "user":
        return identifier == str(user_id)  # you may only listen to your own user topic

    try:
        target_id = uuid.UUID(identifier)
    except ValueError:
        return False

    if kind == "chat":
        from app.core.permissions import get_chat_membership

        try:
            await get_chat_membership(session, target_id, user_id)
            return True
        except AstraError:
            return False

    if kind == "call":
        from sqlalchemy import select

        from app.models import CallParticipant

        result = await session.execute(
            select(CallParticipant.id).where(
                CallParticipant.call_id == target_id, CallParticipant.user_id == user_id
            )
        )
        return result.scalar_one_or_none() is not None

    # Live streams are public by design; anything else is not a subscribable topic.
    return kind == "live"


async def _on_unsubscribe(connection: Connection, frame: Frame, *_: Any) -> None:
    topics = [str(topic) for topic in frame.data.get("topics", [])][:100]
    removed = await manager.unsubscribe(connection, topics)
    manager.send_to_connection(
        connection,
        Frame(
            "unsubscribed",
            {"removed": removed, "topics": sorted(connection.topics)},
            frame.correlation_id,
        ),
    )


async def _on_message_send(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    """Send a message over the socket.

    The ``ack`` is what lets the client replace its optimistic row with the real one. Combined
    with ``client_id`` idempotency, a reconnect-and-replay cannot duplicate.
    """
    from app.core.permissions import get_chat_membership, require_can_send
    from app.services import messages as message_service

    chat_id = frame.data.get("chat_id")
    if not chat_id:
        raise AstraError("chat_id is required", code="missing_chat_id")

    async with session_scope() as session:
        user = await session.get(User, user_id)
        if user is None:
            raise Unauthorized()
        chat, member = await get_chat_membership(session, uuid.UUID(str(chat_id)), user_id)
        await require_can_send(session, chat, member)

        message = await message_service.send_message(
            session,
            chat,
            member,
            user,
            text=str(frame.data.get("text", ""))[: settings.MAX_MESSAGE_LENGTH],
            entities=frame.data.get("entities"),
            media_ids=[uuid.UUID(str(m)) for m in frame.data.get("media_ids", [])][:10],
            reply_to_id=(
                uuid.UUID(str(frame.data["reply_to_id"])) if frame.data.get("reply_to_id") else None
            ),
            topic_id=(
                uuid.UUID(str(frame.data["topic_id"])) if frame.data.get("topic_id") else None
            ),
            silent=bool(frame.data.get("silent")),
            client_id=(str(frame.data["client_id"])[:64] if frame.data.get("client_id") else None),
        )

        # Bots have to be told about messages that arrive this way too. The WebSocket is the
        # primary send path — the REST endpoint is the fallback for a degraded connection — so
        # notifying only from REST meant a bot in a chat saw almost nothing.
        from app.services import bots as bot_service

        await bot_service.notify_bots_in_chat(session, chat, message)

        payload = ack_frame(
            frame.correlation_id or frame.data.get("client_id"),
            str(message.id),
            str(chat.id),
            message.created_at.isoformat(),
        )

    manager.send_to_connection(connection, payload)


async def _on_message_edit(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    from app.core.permissions import get_message_for_actor
    from app.services import messages as message_service

    async with session_scope() as session:
        user = await session.get(User, user_id)
        message, _chat, _member = await get_message_for_actor(
            session, uuid.UUID(str(frame.data["message_id"])), user, require_author=True  # type: ignore[arg-type]
        )
        await message_service.edit_message(
            session,
            message,
            user,  # type: ignore[arg-type]
            text=str(frame.data.get("text", "")),
            entities=frame.data.get("entities"),
        )


async def _on_message_delete(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    from app.core.permissions import get_message_for_actor
    from app.services import messages as message_service

    async with session_scope() as session:
        user = await session.get(User, user_id)
        message, chat, member = await get_message_for_actor(
            session, uuid.UUID(str(frame.data["message_id"])), user  # type: ignore[arg-type]
        )
        await message_service.delete_message(
            session,
            message,
            chat,
            member,
            user,  # type: ignore[arg-type]
            for_everyone=bool(frame.data.get("for_everyone")),
        )


async def _on_message_read(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    from app.core.permissions import get_chat_membership
    from app.services import messages as message_service

    async with session_scope() as session:
        user = await session.get(User, user_id)
        chat, member = await get_chat_membership(
            session, uuid.UUID(str(frame.data["chat_id"])), user_id
        )
        await message_service.mark_read(
            session, chat, member, user, up_to_seq=int(frame.data.get("up_to_seq", 0))  # type: ignore[arg-type]
        )


async def _on_typing_start(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    """Typing indicators are broadcast without a database write.

    Persisting "is typing" would be a write per keystroke. It lives in Redis with a 6-second TTL
    and is published straight to the chat topic.
    """
    from app.core.events import typing as publish_typing
    from app.services import presence

    chat_id = uuid.UUID(str(frame.data["chat_id"]))
    topic = f"chat:{chat_id}"
    if topic not in connection.topics:
        raise AstraError("Subscribe to the chat first", code="not_subscribed")

    kind = str(frame.data.get("kind", "text"))[:16]
    await presence.set_typing(chat_id, user_id, kind)
    await publish_typing(
        chat_id,
        user_id,
        kind,
        int(utcnow().timestamp() * 1000) + settings.TYPING_TTL_SECONDS * 1000,
    )


async def _on_typing_stop(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    from app.services import presence

    await presence.clear_typing(uuid.UUID(str(frame.data["chat_id"])), user_id)


async def _on_reaction_toggle(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    from app.core.permissions import get_message_for_actor
    from app.services import messages as message_service

    async with session_scope() as session:
        user = await session.get(User, user_id)
        message, _chat, _member = await get_message_for_actor(
            session, uuid.UUID(str(frame.data["message_id"])), user  # type: ignore[arg-type]
        )
        await message_service.toggle_reaction(
            session, message, user, str(frame.data.get("emoji", "👍"))  # type: ignore[arg-type]
        )


async def _on_presence_set(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    from app.services import presence

    state = str(frame.data.get("state", "online"))
    await presence.mark_online(user_id, state if state in ("online", "away") else "online")


async def _on_call_signal(
    connection: Connection, frame: Frame, user_id: uuid.UUID, _username: str
) -> None:
    from app.services import calls as call_service

    call_id = uuid.UUID(str(frame.data["call_id"]))
    async with session_scope() as session:
        user = await session.get(User, user_id)
        if frame.type == ClientFrame.CALL_END.value:
            from app.models import Call

            call = await session.get(Call, call_id)
            if call is not None:
                await call_service.end_call(session, call, user)  # type: ignore[arg-type]
            return

        event_map = {
            ClientFrame.CALL_OFFER.value: ServerFrame.CALL_OFFER.value,
            ClientFrame.CALL_ANSWER.value: ServerFrame.CALL_ANSWER.value,
            ClientFrame.CALL_ICE.value: ServerFrame.CALL_ICE.value,
        }
        payload = {key: frame.data[key] for key in ("sdp", "candidate") if key in frame.data}
        await call_service.relay_signal(
            session, call_id, user, event=event_map[frame.type], payload=payload  # type: ignore[arg-type]
        )


_HANDLERS: dict[str, Any] = {
    ClientFrame.PING.value: _on_ping,
    ClientFrame.SUBSCRIBE.value: _on_subscribe,
    ClientFrame.UNSUBSCRIBE.value: _on_unsubscribe,
    ClientFrame.MESSAGE_SEND.value: _on_message_send,
    ClientFrame.MESSAGE_EDIT.value: _on_message_edit,
    ClientFrame.MESSAGE_DELETE.value: _on_message_delete,
    ClientFrame.MESSAGE_READ.value: _on_message_read,
    ClientFrame.TYPING_START.value: _on_typing_start,
    ClientFrame.TYPING_STOP.value: _on_typing_stop,
    ClientFrame.REACTION_TOGGLE.value: _on_reaction_toggle,
    ClientFrame.PRESENCE_SET.value: _on_presence_set,
    ClientFrame.CALL_OFFER.value: _on_call_signal,
    ClientFrame.CALL_ANSWER.value: _on_call_signal,
    ClientFrame.CALL_ICE.value: _on_call_signal,
    ClientFrame.CALL_END.value: _on_call_signal,
}
