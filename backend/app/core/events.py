"""Realtime event publishing over Redis Pub/Sub.

This is the seam that lets the WebSocket gateway scale horizontally. A handler running on pod
A publishes to a Redis channel; the gateway on every pod is subscribed, and each delivers to
whichever sockets it happens to hold. No pod needs to know about any other pod.

Channels are *logical topics*, not connections:

* ``chat:{chat_id}``  — messages, typing, reactions, read receipts
* ``user:{user_id}``  — notifications, presence, media-ready, feed hints
* ``call:{call_id}``  — WebRTC signalling
* ``live:{stream_id}``— live-stream chat and hearts

Publishing is deliberately fire-and-forget. A realtime frame is a *nicety*: the durable copy
is already in PostgreSQL and the client can always refetch over REST. So a Redis hiccup must
never fail the HTTP request that triggered it.
"""

from __future__ import annotations

import uuid
from typing import Any

import orjson

from app.core.logging import get_logger
from app.core.redis_client import get_pubsub_redis
from app.db.base import utcnow

logger = get_logger("events")


def chat_topic(chat_id: uuid.UUID) -> str:
    return f"chat:{chat_id}"


def user_topic(user_id: uuid.UUID) -> str:
    return f"user:{user_id}"


def call_topic(call_id: uuid.UUID) -> str:
    return f"call:{call_id}"


def live_topic(stream_id: uuid.UUID) -> str:
    return f"live:{stream_id}"


def frame(event_type: str, data: dict[str, Any], *, correlation_id: str | None = None) -> bytes:
    """Build a wire frame. Compact keys (``t``/``d``/``ts``) keep mobile payloads small."""
    payload: dict[str, Any] = {
        "t": event_type,
        "d": data,
        "ts": int(utcnow().timestamp() * 1000),
    }
    if correlation_id:
        payload["id"] = correlation_id
    return orjson.dumps(payload, default=str)


async def publish(topic: str, event_type: str, data: dict[str, Any]) -> None:
    try:
        await get_pubsub_redis().publish(topic, frame(event_type, data))
    except Exception as exc:
        logger.debug("events.publish_failed", topic=topic, event=event_type, error=str(exc))


async def publish_many(topics: list[str], event_type: str, data: dict[str, Any]) -> None:
    """Fan a single event to many topics in one pipeline.

    Used when a new message must reach every member's personal topic as well as the chat
    topic — one round trip instead of N.
    """
    if not topics:
        return
    body = frame(event_type, data)
    try:
        redis = get_pubsub_redis()
        async with redis.pipeline(transaction=False) as pipe:
            for topic in topics:
                pipe.publish(topic, body)
            await pipe.execute()
    except Exception as exc:
        logger.debug("events.publish_many_failed", count=len(topics), error=str(exc))


# --------------------------------------------------------------------- typed helpers
async def message_new(
    chat_id: uuid.UUID, member_ids: list[uuid.UUID], payload: dict[str, Any]
) -> None:
    await publish(chat_topic(chat_id), "message.new", payload)
    # Personal topics too, so a client that has not subscribed to this chat still gets a
    # badge update without a poll.
    await publish_many(
        [user_topic(uid) for uid in member_ids],
        "chat.updated",
        {"chat_id": str(chat_id), "last_message_id": payload.get("id")},
    )


async def message_edited(chat_id: uuid.UUID, payload: dict[str, Any]) -> None:
    await publish(chat_topic(chat_id), "message.edited", payload)


async def message_deleted(chat_id: uuid.UUID, message_id: uuid.UUID, *, for_everyone: bool) -> None:
    await publish(
        chat_topic(chat_id),
        "message.deleted",
        {"message_id": str(message_id), "chat_id": str(chat_id), "for_everyone": for_everyone},
    )


async def message_read(chat_id: uuid.UUID, user_id: uuid.UUID, up_to_seq: int) -> None:
    await publish(
        chat_topic(chat_id),
        "message.read",
        {"chat_id": str(chat_id), "user_id": str(user_id), "up_to_seq": up_to_seq},
    )


async def typing(chat_id: uuid.UUID, user_id: uuid.UUID, kind: str, until_ms: int) -> None:
    await publish(
        chat_topic(chat_id),
        "typing",
        {"chat_id": str(chat_id), "user_id": str(user_id), "kind": kind, "until": until_ms},
    )


async def reaction_changed(
    chat_id: uuid.UUID, message_id: uuid.UUID, user_id: uuid.UUID, emoji: str, *, added: bool
) -> None:
    await publish(
        chat_topic(chat_id),
        "reaction",
        {
            "message_id": str(message_id),
            "user_id": str(user_id),
            "emoji": emoji,
            "added": added,
        },
    )


async def presence_changed(user_id: uuid.UUID, watcher_ids: list[uuid.UUID], state: str) -> None:
    await publish_many(
        [user_topic(uid) for uid in watcher_ids],
        "presence",
        {"user_id": str(user_id), "state": state},
    )


async def notification_new(user_id: uuid.UUID, payload: dict[str, Any]) -> None:
    await publish(user_topic(user_id), "notification.new", payload)


async def media_ready(user_id: uuid.UUID, media_id: uuid.UUID, payload: dict[str, Any]) -> None:
    await publish(user_topic(user_id), "media.ready", {"media_id": str(media_id), **payload})


async def post_new(follower_ids: list[uuid.UUID], post_id: uuid.UUID, author_id: uuid.UUID) -> None:
    await publish_many(
        [user_topic(uid) for uid in follower_ids],
        "post.new",
        {"post_id": str(post_id), "author_id": str(author_id)},
    )


async def story_new(
    follower_ids: list[uuid.UUID], story_id: uuid.UUID, author_id: uuid.UUID
) -> None:
    await publish_many(
        [user_topic(uid) for uid in follower_ids],
        "story.new",
        {"story_id": str(story_id), "author_id": str(author_id)},
    )


async def chat_updated(member_ids: list[uuid.UUID], payload: dict[str, Any]) -> None:
    await publish_many([user_topic(uid) for uid in member_ids], "chat.updated", payload)


async def call_signal(call_id: uuid.UUID, event_type: str, payload: dict[str, Any]) -> None:
    await publish(call_topic(call_id), event_type, payload)


async def call_incoming(user_ids: list[uuid.UUID], payload: dict[str, Any]) -> None:
    await publish_many([user_topic(uid) for uid in user_ids], "call.incoming", payload)
