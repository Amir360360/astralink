"""Per-process socket registry with bounded outbound queues.

Each socket gets a **writer task** and a bounded queue. Handlers never write to a socket
directly; they enqueue. This matters for two reasons:

1. **A slow client cannot block a fast handler.** Writing directly means awaiting the TCP send
   buffer of the slowest phone on the worst network, inside the code path that just persisted a
   message for everyone else.
2. **Backpressure becomes a policy decision.** When the queue is full we drop by priority —
   typing indicators first, ``ack`` never — and then tell the client to resynchronise over REST.
   The alternative, unbounded buffering, converts a slow consumer into an out-of-memory kill.

The registry is per-process. Cross-process delivery is Redis Pub/Sub (``redis_bridge``), which is
what lets us run N API pods without any pod knowing about the others.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections import defaultdict
from dataclasses import dataclass, field

from fastapi import WebSocket

from app.config import settings
from app.core.logging import get_logger
from app.db.base import utcnow
from app.ws.protocol import Frame, Priority, resync_frame

logger = get_logger("ws")


@dataclass(eq=False)
class Connection:
    """One live socket.

    ``eq=False`` keeps the default identity-based ``__hash__``: connections are stored in sets,
    and two distinct sockets from the same user must never compare or hash as equal. A dataclass
    with generated ``__eq__`` is unhashable, which is the bug this replaces.
    """

    socket: WebSocket
    user_id: uuid.UUID
    connection_id: uuid.UUID
    session_id: str | None = None
    topics: set[str] = field(default_factory=set)
    queue: asyncio.Queue[Frame] = field(
        default_factory=lambda: asyncio.Queue(maxsize=settings.WS_SEND_QUEUE_SIZE)
    )
    writer: asyncio.Task | None = None
    last_seen_ms: int = field(default_factory=lambda: int(utcnow().timestamp() * 1000))
    dropped_frames: int = 0
    needs_resync: bool = False

    def enqueue(self, frame: Frame) -> bool:
        """Non-blocking enqueue with priority-aware shedding."""
        try:
            self.queue.put_nowait(frame)
            return True
        except asyncio.QueueFull:
            if frame.priority <= Priority.HIGH and self._evict_low_priority():
                try:
                    self.queue.put_nowait(frame)
                    return True
                except asyncio.QueueFull:
                    pass
            self.dropped_frames += 1
            self.needs_resync = True
            return False

    def _evict_low_priority(self) -> bool:
        """Drain the queue, discard the lowest-priority item, refill.

        ``asyncio.Queue`` has no random removal, so this is the honest way to do it. It is only
        reached when a client is already badly behind, so the cost is acceptable.
        """
        drained: list[Frame] = []
        while not self.queue.empty():
            drained.append(self.queue.get_nowait())

        drained.sort(key=lambda item: item.priority)
        evicted = False
        if drained and drained[-1].priority >= Priority.LOW:
            drained.pop()
            evicted = True

        for item in drained:
            try:
                self.queue.put_nowait(item)
            except asyncio.QueueFull:
                break
        return evicted


class ConnectionManager:
    def __init__(self) -> None:
        self._by_user: dict[uuid.UUID, set[Connection]] = defaultdict(set)
        self._by_topic: dict[str, set[Connection]] = defaultdict(set)
        self._connections: dict[uuid.UUID, Connection] = {}
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ lifecycle
    async def register(
        self, socket: WebSocket, user_id: uuid.UUID, session_id: str | None
    ) -> Connection:
        connection = Connection(
            socket=socket,
            user_id=user_id,
            connection_id=uuid.uuid4(),
            session_id=session_id,
        )
        async with self._lock:
            self._by_user[user_id].add(connection)
            self._connections[connection.connection_id] = connection

        connection.writer = asyncio.create_task(self._writer_loop(connection))
        # Every socket is implicitly subscribed to its own user topic — that is how
        # notifications, presence and media-ready frames arrive.
        await self.subscribe(connection, [f"user:{user_id}"])
        logger.info(
            "ws.connected",
            user_id=str(user_id),
            connection_id=str(connection.connection_id),
            local_sockets=len(self._by_user[user_id]),
        )
        return connection

    async def unregister(self, connection: Connection) -> None:
        async with self._lock:
            self._by_user.get(connection.user_id, set()).discard(connection)
            if not self._by_user.get(connection.user_id):
                self._by_user.pop(connection.user_id, None)
            for topic in list(connection.topics):
                self._by_topic.get(topic, set()).discard(connection)
                if not self._by_topic.get(topic):
                    self._by_topic.pop(topic, None)
            self._connections.pop(connection.connection_id, None)

        if connection.writer is not None:
            connection.writer.cancel()
        logger.info(
            "ws.disconnected",
            user_id=str(connection.user_id),
            dropped=connection.dropped_frames,
        )

    async def _writer_loop(self, connection: Connection) -> None:
        """Single writer per socket, so frames cannot interleave mid-message."""
        try:
            while True:
                frame = await connection.queue.get()
                await connection.socket.send_text(frame.encode())
                if connection.needs_resync and connection.queue.empty():
                    # Caught up after shedding: tell the client to refetch what it missed.
                    connection.needs_resync = False
                    await connection.socket.send_text(resync_frame("all").encode())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("ws.writer_stopped", error=str(exc))

    # ------------------------------------------------------------ topics
    async def subscribe(self, connection: Connection, topics: list[str]) -> int:
        added = 0
        async with self._lock:
            for topic in topics:
                if len(connection.topics) >= settings.WS_MAX_TOPICS_PER_SOCKET:
                    break
                if topic in connection.topics:
                    continue
                connection.topics.add(topic)
                self._by_topic[topic].add(connection)
                added += 1
        return added

    async def unsubscribe(self, connection: Connection, topics: list[str]) -> int:
        removed = 0
        async with self._lock:
            for topic in topics:
                if topic in connection.topics and topic != f"user:{connection.user_id}":
                    connection.topics.discard(topic)
                    self._by_topic.get(topic, set()).discard(connection)
                    if not self._by_topic.get(topic):
                        self._by_topic.pop(topic, None)
                    removed += 1
        return removed

    # ------------------------------------------------------------ delivery
    def send_to_connection(self, connection: Connection, frame: Frame) -> bool:
        return connection.enqueue(frame)

    def send_to_user(self, user_id: uuid.UUID, frame: Frame) -> int:
        """Deliver to every socket this user has open *on this pod*."""
        delivered = 0
        for connection in list(self._by_user.get(user_id, set())):
            if connection.enqueue(frame):
                delivered += 1
        return delivered

    def send_to_topic(
        self, topic: str, frame: Frame, *, exclude_connection: uuid.UUID | None = None
    ) -> int:
        delivered = 0
        for connection in list(self._by_topic.get(topic, set())):
            if exclude_connection is not None and connection.connection_id == exclude_connection:
                continue
            if connection.enqueue(frame):
                delivered += 1
        return delivered

    # ------------------------------------------------------------ introspection
    def is_online_locally(self, user_id: uuid.UUID) -> bool:
        return bool(self._by_user.get(user_id))

    def stats(self) -> dict[str, int]:
        return {
            "connections": len(self._connections),
            "users": len(self._by_user),
            "topics": len(self._by_topic),
            "queued_frames": sum(c.queue.qsize() for c in self._connections.values()),
            "dropped_frames": sum(c.dropped_frames for c in self._connections.values()),
        }

    async def close_all(self, *, code: int = 1001) -> None:
        """Graceful shutdown: close every socket so clients reconnect elsewhere immediately
        instead of waiting for a heartbeat to time out."""
        for connection in list(self._connections.values()):
            # The peer may already be gone; unregister regardless.
            with contextlib.suppress(Exception):
                await connection.socket.close(code=code)
            await self.unregister(connection)

    async def reap_idle(self) -> int:
        """Close sockets that have stopped sending heartbeats."""
        cutoff = int(utcnow().timestamp() * 1000) - settings.WS_IDLE_TIMEOUT_SECONDS * 1000
        stale = [c for c in self._connections.values() if c.last_seen_ms < cutoff]
        for connection in stale:
            with contextlib.suppress(Exception):
                await connection.socket.close(code=1001)
            await self.unregister(connection)
        return len(stale)


manager = ConnectionManager()
