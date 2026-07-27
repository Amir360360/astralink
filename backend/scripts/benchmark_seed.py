"""Bulk synthetic data for performance measurement.

Separate from ``app/db/seed.py``, which exists to make the app look alive and is
deliberately small and readable. This one exists to make the *query planner* behave the
way it will in production, and nothing else.

That distinction matters. On 60 posts PostgreSQL correctly chooses a sequential scan —
reading the whole table is genuinely cheaper than an index lookup at that size. Every
`EXPLAIN` against the demo seed therefore proves nothing about whether the indexes are
right. To measure an index you need enough rows that using it actually wins.

Uses raw multi-row INSERTs rather than the ORM: 200 000 ORM objects would spend all their
time in Python building instances nobody reads.

    PYTHONPATH=. python scripts/benchmark_seed.py --users 2000 --posts 50000
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
import time
from datetime import timedelta

from sqlalchemy import text

from app.db.base import utcnow
from app.db.session import dispose_engines, get_engine
from app.utils.ids import uuid7_at

BATCH = 5_000


async def bulk_load(users: int, posts: int, follows_per_user: int, messages: int) -> None:
    engine = get_engine()
    now = utcnow()
    started = time.perf_counter()

    async with engine.begin() as conn:
        existing = (await conn.execute(text("SELECT count(*) FROM users"))).scalar_one()
        print(f"existing users: {existing}")

        # ------------------------------------------------------------ users
        print(f"→ inserting {users} users")
        user_ids: list[str] = []
        for offset in range(0, users, BATCH):
            rows = []
            for index in range(offset, min(offset + BATCH, users)):
                created = now - timedelta(days=random.randint(1, 400))
                uid = str(uuid7_at(created))
                user_ids.append(uid)
                name = f"bench{index}"
                # Only the columns without a server default — migration 0003 covers the rest,
                # which is exactly what makes a hand-written bulk INSERT viable at all.
                rows.append(
                    f"('{uid}', '{name}', '{name}', '{name}@bench.invalid', 'BENCH-NO-LOGIN', "
                    f"'{name}', '{created.isoformat()}', '{created.isoformat()}', "
                    f"{random.randint(0, 5000)}, {random.randint(0, 500)})"
                )
            await conn.execute(
                text(
                    "INSERT INTO users (id, username, username_lower, email, password_hash, "
                    "display_name, created_at, updated_at, follower_count, following_count) "
                    "VALUES " + ",".join(rows) + " ON CONFLICT DO NOTHING"
                )
            )
        print(f"  {len(user_ids)} users")

        # ------------------------------------------------------------ follows
        print(f"→ inserting ~{users * follows_per_user} follow edges")
        edge_count = 0
        pending: list[str] = []
        for follower in user_ids:
            for followee in random.sample(user_ids, min(follows_per_user, len(user_ids))):
                if follower == followee:
                    continue
                created = now - timedelta(days=random.randint(1, 200))
                pending.append(
                    f"('{uuid7_at(created)}', '{follower}', '{followee}', "
                    f"'{created.isoformat()}', '{created.isoformat()}', '{created.isoformat()}')"
                )
                edge_count += 1
                if len(pending) >= BATCH:
                    await _flush_follows(conn, pending)
                    pending = []
        if pending:
            await _flush_follows(conn, pending)
        print(f"  {edge_count} edges")

        # ------------------------------------------------------------ posts
        print(f"→ inserting {posts} posts")
        post_ids: list[tuple[str, str]] = []
        for offset in range(0, posts, BATCH):
            rows = []
            for _ in range(offset, min(offset + BATCH, posts)):
                created = now - timedelta(hours=random.randint(0, 24 * 60))
                pid = str(uuid7_at(created))
                author = random.choice(user_ids)
                post_ids.append((pid, author))
                likes = random.randint(0, 5000)
                rows.append(
                    f"('{pid}', '{author}', 'image', 'benchmark caption', "
                    f"'{created.isoformat()}', '{created.isoformat()}', '{created.isoformat()}', "
                    f"{likes}, {random.randint(0, 400)}, {random.randint(0, 200)}, "
                    f"{random.randint(0, 60)}, {random.randint(0, 90000)}, "
                    f"{round(random.uniform(0, 9), 4)})"
                )
            await conn.execute(
                text(
                    "INSERT INTO posts (id, author_id, kind, caption, created_at, "
                    "updated_at, published_at, like_count, comment_count, save_count, "
                    "share_count, view_count, engagement_score) "
                    "VALUES " + ",".join(rows) + " ON CONFLICT DO NOTHING"
                )
            )
        print(f"  {len(post_ids)} posts")

        # ------------------------------------------------------------ feed entries
        # The table the home feed reads. Sized to a realistic fan-out so the
        # (user_id, score) index has something to prove itself against.
        print("→ inserting feed entries")
        entry_count = 0
        pending = []
        for pid, author in post_ids:
            for recipient in random.sample(user_ids, min(8, len(user_ids))):
                created = now - timedelta(hours=random.randint(0, 24 * 30))
                pending.append(
                    f"('{uuid7_at(created)}', '{recipient}', '{pid}', '{author}', "
                    f"{round(random.uniform(0, 4), 6)}, '{created.isoformat()}')"
                )
                entry_count += 1
                if len(pending) >= BATCH:
                    await _flush_entries(conn, pending)
                    pending = []
        if pending:
            await _flush_entries(conn, pending)
        print(f"  {entry_count} feed entries")

        # ------------------------------------------------------------ messages
        chat_ids = list(
            (await conn.execute(text("SELECT id::text FROM chats LIMIT 50"))).scalars().all()
        )
        if chat_ids and messages:
            print(f"→ inserting {messages} messages across {len(chat_ids)} chats")
            per_chat = max(1, messages // len(chat_ids))
            for chat_id in chat_ids:
                start_seq = (
                    await conn.execute(
                        text("SELECT coalesce(max(seq), 0) FROM messages WHERE chat_id = :c"),
                        {"c": chat_id},
                    )
                ).scalar_one()
                rows = []
                for step in range(1, per_chat + 1):
                    created = now - timedelta(minutes=(per_chat - step) * 3)
                    rows.append(
                        f"('{uuid7_at(created)}', '{chat_id}', {start_seq + step}, "
                        f"'{random.choice(user_ids)}', 'benchmark message', "
                        f"'{created.isoformat()}', '{created.isoformat()}')"
                    )
                    if len(rows) >= BATCH:
                        await _flush_messages(conn, rows)
                        rows = []
                if rows:
                    await _flush_messages(conn, rows)
                await conn.execute(
                    text("UPDATE chats SET message_count = :n WHERE id = :c"),
                    {"n": start_seq + per_chat, "c": chat_id},
                )

        # ------------------------------------------------------------ statistics
        # Without ANALYZE the planner is working from stale row estimates and will pick a
        # plan for the table as it *was*, which makes every EXPLAIN below meaningless.
        print("→ ANALYZE")
        await conn.execute(
            text("ANALYZE users, posts, feed_entries, follows, messages, chat_members")
        )

    print(f"\ndone in {time.perf_counter() - started:.1f}s")


async def _flush_follows(conn, rows: list[str]) -> None:
    await conn.execute(
        text(
            "INSERT INTO follows (id, follower_id, followee_id, created_at, updated_at, "
            "accepted_at) VALUES " + ",".join(rows) + " ON CONFLICT DO NOTHING"
        )
    )


async def _flush_entries(conn, rows: list[str]) -> None:
    await conn.execute(
        text(
            "INSERT INTO feed_entries (id, user_id, post_id, author_id, score, created_at) "
            "VALUES " + ",".join(rows) + " ON CONFLICT DO NOTHING"
        )
    )


async def _flush_messages(conn, rows: list[str]) -> None:
    await conn.execute(
        text(
            "INSERT INTO messages (id, chat_id, seq, sender_id, body, created_at, updated_at) "
            "VALUES " + ",".join(rows) + " ON CONFLICT DO NOTHING"
        )
    )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=2000)
    parser.add_argument("--posts", type=int, default=50_000)
    parser.add_argument("--follows-per-user", type=int, default=30)
    parser.add_argument("--messages", type=int, default=50_000)
    args = parser.parse_args()

    try:
        await bulk_load(args.users, args.posts, args.follows_per_user, args.messages)
    finally:
        await dispose_engines()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
