"""WebSocket wire protocol.

Frames are compact JSON: ``{"t": type, "d": data, "id": correlation, "ts": millis}``. Short keys
matter on mobile — a chat that sends a typing frame every keystroke pays for every byte.

Frames carry a **priority**. Under backpressure the server drops low-priority frames (typing,
presence) rather than disconnecting or blocking, and never drops an ``ack``, because losing an
ack leaves the client's optimistic message stuck forever.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

import orjson

from app.db.base import utcnow


class Priority(enum.IntEnum):
    CRITICAL = 0  # ack, error, hello — never dropped
    HIGH = 1  # messages, notifications, call signalling
    NORMAL = 2  # chat updates, reactions, read receipts
    LOW = 3  # typing, presence


# Client → server
class ClientFrame(enum.StrEnum):
    PING = "ping"
    SUBSCRIBE = "subscribe"
    UNSUBSCRIBE = "unsubscribe"
    MESSAGE_SEND = "message.send"
    MESSAGE_EDIT = "message.edit"
    MESSAGE_DELETE = "message.delete"
    MESSAGE_READ = "message.read"
    TYPING_START = "typing.start"
    TYPING_STOP = "typing.stop"
    REACTION_TOGGLE = "reaction.toggle"
    PRESENCE_SET = "presence.set"
    CALL_OFFER = "call.offer"
    CALL_ANSWER = "call.answer"
    CALL_ICE = "call.ice"
    CALL_END = "call.end"


# Server → client
class ServerFrame(enum.StrEnum):
    HELLO = "hello"
    PONG = "pong"
    ACK = "ack"
    ERROR = "error"
    RESYNC = "resync"
    MESSAGE_NEW = "message.new"
    MESSAGE_EDITED = "message.edited"
    MESSAGE_DELETED = "message.deleted"
    MESSAGE_READ = "message.read"
    TYPING = "typing"
    PRESENCE = "presence"
    REACTION = "reaction"
    CHAT_UPDATED = "chat.updated"
    NOTIFICATION_NEW = "notification.new"
    MEDIA_READY = "media.ready"
    POST_NEW = "post.new"
    STORY_NEW = "story.new"
    CALL_INCOMING = "call.incoming"
    CALL_OFFER = "call.offer"
    CALL_ANSWER = "call.answer"
    CALL_ICE = "call.ice"
    CALL_ANSWERED = "call.answered"
    CALL_DECLINED = "call.declined"
    CALL_ENDED = "call.ended"


FRAME_PRIORITY: dict[str, Priority] = {
    ServerFrame.HELLO.value: Priority.CRITICAL,
    ServerFrame.ACK.value: Priority.CRITICAL,
    ServerFrame.ERROR.value: Priority.CRITICAL,
    ServerFrame.PONG.value: Priority.CRITICAL,
    ServerFrame.RESYNC.value: Priority.CRITICAL,
    ServerFrame.MESSAGE_NEW.value: Priority.HIGH,
    ServerFrame.MESSAGE_EDITED.value: Priority.HIGH,
    ServerFrame.MESSAGE_DELETED.value: Priority.HIGH,
    ServerFrame.NOTIFICATION_NEW.value: Priority.HIGH,
    ServerFrame.CALL_INCOMING.value: Priority.HIGH,
    ServerFrame.CALL_OFFER.value: Priority.HIGH,
    ServerFrame.CALL_ANSWER.value: Priority.HIGH,
    ServerFrame.CALL_ICE.value: Priority.HIGH,
    ServerFrame.CALL_ENDED.value: Priority.HIGH,
    ServerFrame.MESSAGE_READ.value: Priority.NORMAL,
    ServerFrame.REACTION.value: Priority.NORMAL,
    ServerFrame.CHAT_UPDATED.value: Priority.NORMAL,
    ServerFrame.MEDIA_READY.value: Priority.NORMAL,
    ServerFrame.POST_NEW.value: Priority.LOW,
    ServerFrame.STORY_NEW.value: Priority.LOW,
    ServerFrame.TYPING.value: Priority.LOW,
    ServerFrame.PRESENCE.value: Priority.LOW,
}


@dataclass
class Frame:
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    correlation_id: str | None = None

    @property
    def priority(self) -> Priority:
        return FRAME_PRIORITY.get(self.type, Priority.NORMAL)

    def encode(self) -> str:
        payload: dict[str, Any] = {
            "t": self.type,
            "d": self.data,
            "ts": int(utcnow().timestamp() * 1000),
        }
        if self.correlation_id:
            payload["id"] = self.correlation_id
        return orjson.dumps(payload).decode()


def parse(raw: str) -> Frame:
    """Parse an inbound frame. Raises ``ValueError`` on anything malformed."""
    if len(raw) > 256 * 1024:
        raise ValueError("Frame exceeds the maximum size")
    try:
        payload = orjson.loads(raw)
    except orjson.JSONDecodeError as exc:
        raise ValueError("Frame is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("Frame must be a JSON object")

    frame_type = payload.get("t")
    if not isinstance(frame_type, str):
        raise ValueError("Frame is missing its type")

    data = payload.get("d") or {}
    if not isinstance(data, dict):
        raise ValueError("Frame payload must be an object")

    correlation = payload.get("id")
    return Frame(
        type=frame_type,
        data=data,
        correlation_id=str(correlation) if correlation is not None else None,
    )


def error_frame(code: str, message: str, correlation_id: str | None = None) -> Frame:
    return Frame(
        type=ServerFrame.ERROR.value,
        data={"code": code, "message": message},
        correlation_id=correlation_id,
    )


def hello_frame(user_id: str, session_id: str, topics: list[str]) -> Frame:
    return Frame(
        type=ServerFrame.HELLO.value,
        data={
            "user_id": user_id,
            "session_id": session_id,
            "server_time": int(utcnow().timestamp() * 1000),
            "topics": topics,
            "heartbeat_seconds": 25,
        },
    )


def ack_frame(correlation_id: str | None, message_id: str, chat_id: str, created_at: str) -> Frame:
    return Frame(
        type=ServerFrame.ACK.value,
        data={"message_id": message_id, "chat_id": chat_id, "created_at": created_at},
        correlation_id=correlation_id,
    )


def resync_frame(scope: str) -> Frame:
    return Frame(type=ServerFrame.RESYNC.value, data={"scope": scope})
