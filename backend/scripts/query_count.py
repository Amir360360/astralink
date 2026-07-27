"""Count the SQL statements each hot endpoint issues.

The claim in `docs/PERFORMANCE.md` is that the feed, chat list and comment endpoints issue a
*bounded* number of queries regardless of page size. This script proves or disproves that by
attaching a SQLAlchemy event listener and counting real statements at two different page sizes.

If a count grows with page size, there is an N+1 and the number will say so plainly.

Run with:  PYTHONPATH=. python scripts/query_count.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections import Counter
from contextlib import contextmanager
from typing import Any

os.environ.setdefault("SEARCH_ENABLED", "false")

from sqlalchemy import event

from app.core.pagination import make_page_request
from app.db.session import get_engine, session_scope


class Recorder:
    def __init__(self) -> None:
        self.statements: list[str] = []

    @property
    def count(self) -> int:
        return len(self.statements)

    @property
    def max_repeats(self) -> int:
        """The crispest N+1 signal: how many times the *same* statement was issued.

        Eager loading legitimately fires one extra statement per relationship, but a repeat count
        that tracks row count means something is looping.
        """
        if not self.statements:
            return 0
        normalised = Counter(" ".join(s.split()) for s in self.statements)
        return max(normalised.values())

    def summary(self, limit: int = 6) -> list[tuple[str, int]]:
        kinds = Counter(
            statement.strip().split()[0].upper() + " " + _table_of(statement)
            for statement in self.statements
        )
        return kinds.most_common(limit)


def _table_of(statement: str) -> str:
    tokens = statement.replace("\n", " ").split()
    for index, token in enumerate(tokens):
        if token.upper() in ("FROM", "INTO", "UPDATE") and index + 1 < len(tokens):
            return tokens[index + 1].strip('"').split(".")[0]
    return "?"


@contextmanager
def counting() -> Any:
    recorder = Recorder()
    sync_engine = get_engine().sync_engine

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        recorder.statements.append(statement)

    event.listen(sync_engine, "before_cursor_execute", before_cursor_execute)
    try:
        yield recorder
    finally:
        event.remove(sync_engine, "before_cursor_execute", before_cursor_execute)


async def measure() -> int:
    from sqlalchemy import select

    from app.models import Chat, ChatKind, Comment, Post, User
    from app.services import chats as chat_service
    from app.services import feed_ranker, serializers
    from app.services.engagement import load_reply_previews

    failures = 0
    results: list[tuple[str, int, int, int]] = []

    async with session_scope() as session:
        viewer = (
            await session.execute(select(User).where(User.username_lower == "nadia"))
        ).scalar_one()

        # ---------------------------------------------------------- feed
        for size in (5, 25):
            with counting() as recorder:
                page = await feed_ranker.build_feed(
                    session, viewer, make_page_request(size, None), explain=True
                )
                await serializers.posts_out(session, [item.post for item in page.items], viewer)
            results.append(("GET /feed", size, len(page.items), recorder.count))
            if size == 25:
                print("  feed statement mix:", recorder.summary())
                print(f"  feed max identical-statement repeats: {recorder.max_repeats}")

        # ---------------------------------------------------------- chat list
        for size in (5, 25):
            with counting() as recorder:
                rows = list(
                    (
                        await session.execute(chat_service.chat_list_query(viewer.id).limit(size))
                    ).all()
                )
                chats = [chat for chat, _ in rows]
                last = await chat_service.load_last_messages(session, chats)
                peers = await chat_service.load_direct_peers(session, chats, viewer.id)
                await serializers.user_briefs(session, list(peers.values()))
                senders = list(
                    (
                        await session.execute(
                            select(User).where(
                                User.id.in_({m.sender_id for m in last.values() if m.sender_id})
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                await serializers.user_briefs(session, senders)
            results.append(("GET /chats", size, len(rows), recorder.count))

        # ---------------------------------------------------------- comments
        post = (
            (
                await session.execute(
                    select(Post).where(Post.comment_count > 0).order_by(Post.comment_count.desc())
                )
            )
            .scalars()
            .first()
        )
        if post is not None:
            for size in (5, 25):
                with counting() as recorder:
                    comment_rows = list(
                        (
                            await session.execute(
                                select(Comment)
                                .where(Comment.post_id == post.id, Comment.parent_id.is_(None))
                                .limit(size)
                            )
                        )
                        .scalars()
                        .all()
                    )
                    replies = await load_reply_previews(session, [c.id for c in comment_rows])
                    await serializers.comments_out(
                        session, comment_rows, viewer, replies_by_parent=replies
                    )
                results.append(
                    ("GET /posts/{id}/comments", size, len(comment_rows), recorder.count)
                )

        # ---------------------------------------------------------- messages
        chat = (
            (
                await session.execute(
                    select(Chat)
                    .where(Chat.kind == ChatKind.DIRECT)
                    .order_by(Chat.message_count.desc())
                )
            )
            .scalars()
            .first()
        )
        if chat is not None:
            from app.api.v1.chats import _messages_out
            from app.services import messages as message_service

            for size in (5, 25):
                with counting() as recorder:
                    history, _, _ = await message_service.history(
                        session, chat, viewer, make_page_request(size, None)
                    )
                    await _messages_out(session, history, viewer, chat)
                results.append(("GET /chats/{id}/messages", size, len(history), recorder.count))

    print(f"\n{'endpoint':30} {'page':>5} {'rows':>5} {'queries':>8}  verdict")
    print("-" * 68)
    grouped: dict[str, list[tuple[int, int, int]]] = {}
    for name, size, rows, queries in results:
        grouped.setdefault(name, []).append((size, rows, queries))

    for name, samples in grouped.items():
        for size, rows, queries in samples:
            print(f"{name:30} {size:>5} {rows:>5} {queries:>8}")
        if len(samples) == 2:
            (small_size, small_rows, small_q), (large_size, large_rows, large_q) = samples
            grew = large_q - small_q
            row_growth = max(1, large_rows - small_rows)
            per_row = grew / row_growth
            if per_row >= 0.5 and large_rows > small_rows:
                print(
                    f"{'':30} ⚠️  N+1: +{grew} queries for +{row_growth} rows "
                    f"({per_row:.2f}/row)"
                )
                failures += 1
            else:
                print(f"{'':30} ✅ bounded (+{grew} queries for +{row_growth} rows)")
        print()

    return failures


async def main() -> None:
    from app.db.session import dispose_engines

    try:
        failures = await measure()
    finally:
        await dispose_engines()
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
