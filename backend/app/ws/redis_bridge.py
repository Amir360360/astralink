"""Redis Pub/Sub → local sockets bridge.

One task per process subscribes to a pattern (``chat:*``, ``user:*``, ``call:*``, ``live:*``) and
forwards each message to whichever local sockets are subscribed to that topic. This is the only
thing needed to make the WebSocket layer horizontally scalable: no pod needs to know that other
pods exist.

Pattern subscription (``PSUBSCRIBE``) rather than per-topic ``SUBSCRIBE`` is deliberate. With one
subscription per chat, a pod holding 10 000 chats would need 10 000 Redis subscriptions and would
have to churn them on every join and leave. Four patterns cost four, forever; the filtering
happens locally against an in-memory map, which is free.
"""

from __future__ import annotations

import asyncio
import contextlib

import orjson

from app.core.logging import get_logger
from app.core.redis_client import get_pubsub_redis
from app.ws.connection_manager import manager
from app.ws.protocol import Frame

logger = get_logger("ws.bridge")

PATTERNS = ("chat:*", "user:*", "call:*", "live:*")


class RedisBridge:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stopping = False

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stopping = False
        self._task = asyncio.create_task(self._run())
        logger.info("ws.bridge_started", patterns=list(PATTERNS))

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        logger.info("ws.bridge_stopped")

    async def _run(self) -> None:
        """Subscribe and forward, reconnecting with backoff on failure.

        A Redis blip must not permanently sever realtime delivery, so the loop is resilient and
        the durable data path (PostgreSQL + REST) covers the gap while it recovers.
        """
        backoff = 0.5
        while not self._stopping:
            pubsub = None
            try:
                pubsub = get_pubsub_redis().pubsub(ignore_subscribe_messages=True)
                await pubsub.psubscribe(*PATTERNS)
                backoff = 0.5
                async for message in pubsub.listen():
                    if self._stopping:
                        break
                    if message.get("type") not in ("pmessage", "message"):
                        continue
                    self._dispatch(message)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("ws.bridge_error", error=str(exc), retry_in=backoff)
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2)
            finally:
                if pubsub is not None:
                    with contextlib.suppress(Exception):
                        await pubsub.aclose()

    def _dispatch(self, message: dict) -> None:
        channel = message.get("channel")
        payload = message.get("data")
        if channel is None or payload is None:
            return

        topic = channel.decode() if isinstance(channel, bytes) else str(channel)
        try:
            decoded = orjson.loads(payload)
        except orjson.JSONDecodeError:
            logger.debug("ws.bridge_bad_payload", topic=topic)
            return

        frame = Frame(
            type=str(decoded.get("t", "")),
            data=decoded.get("d") or {},
            correlation_id=decoded.get("id"),
        )
        if not frame.type:
            return

        delivered = manager.send_to_topic(topic, frame)
        if delivered:
            logger.debug("ws.bridge_delivered", topic=topic, frame=frame.type, count=delivered)


bridge = RedisBridge()
