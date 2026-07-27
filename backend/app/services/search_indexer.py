"""Unified search, with Meilisearch as the fast path and PostgreSQL as the fallback.

Meilisearch gives typo tolerance and prefix matching, which is what makes search feel good.
But a search engine is a *derived* store — it can be down, empty, or mid-reindex — and search
returning nothing is a far worse failure than search returning slightly worse results. So every
query has a PostgreSQL path using the trigram and tsvector indexes from migration 0002, and the
response says which engine answered.

Message search is special: results must be restricted to chats the caller is a member of. That
filter is applied by intersecting with the caller's chat IDs, never by trusting a search filter
alone, because a filter bug in the engine would become a privacy breach.
"""

from __future__ import annotations

import contextlib
import time
import uuid
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import func, or_, select
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logging import get_logger
from app.models import (
    Chat,
    ChatKind,
    ChatMember,
    ChatMemberRole,
    Hashtag,
    Message,
    MessageState,
    Post,
    User,
)
from app.services import visibility

logger = get_logger("search")

INDEX_USERS = "users"
INDEX_POSTS = "posts"
INDEX_MESSAGES = "messages"
INDEX_CHANNELS = "channels"

_client: Any | None = None
_available: bool | None = None


def client() -> Any | None:
    global _client
    if not settings.SEARCH_ENABLED:
        return None
    if _client is None:
        try:
            import meilisearch

            _client = meilisearch.Client(settings.MEILI_URL, settings.MEILI_MASTER_KEY)
        except Exception:
            return None
    return _client


async def engine_available() -> bool:
    """Cached health probe, so a down engine costs one failed call, not one per request."""
    global _available
    if _available is not None:
        return _available
    instance = client()
    if instance is None:
        _available = False
        return False
    try:
        import anyio

        await anyio.to_thread.run_sync(instance.health)
        _available = True
    except Exception:
        _available = False
    return _available


def reset_availability() -> None:
    global _available
    _available = None


# --------------------------------------------------------------------- indexing
async def ensure_indexes() -> None:
    """Create indexes with searchable/filterable/sortable attributes configured."""
    instance = client()
    if instance is None:
        return

    import anyio

    definitions = {
        INDEX_USERS: {
            "searchable": ["username", "display_name", "bio"],
            "filterable": ["is_private", "is_verified", "status", "account_type"],
            "sortable": ["follower_count", "created_at_ts"],
        },
        INDEX_POSTS: {
            "searchable": ["caption", "hashtags", "author_username", "location_name"],
            "filterable": ["author_id", "kind", "visibility", "is_sensitive"],
            "sortable": ["created_at_ts", "engagement_score"],
        },
        INDEX_MESSAGES: {
            "searchable": ["body", "sender_username"],
            "filterable": ["chat_id", "sender_id", "kind"],
            "sortable": ["created_at_ts", "seq"],
        },
        INDEX_CHANNELS: {
            "searchable": ["title", "about", "username"],
            "filterable": ["is_public", "kind"],
            "sortable": ["member_count"],
        },
    }

    def _configure() -> None:
        for name, config in definitions.items():
            # Creating an index that already exists is the normal case on restart.
            with contextlib.suppress(Exception):
                instance.create_index(name, {"primaryKey": "id"})
            index = instance.index(name)
            index.update_searchable_attributes(config["searchable"])
            index.update_filterable_attributes(config["filterable"])
            index.update_sortable_attributes(config["sortable"])
            index.update_typo_tolerance(
                {"enabled": True, "minWordSizeForTypos": {"oneTypo": 4, "twoTypos": 8}}
            )

    try:
        await anyio.to_thread.run_sync(_configure)
        logger.info("search.indexes_ready")
    except Exception as exc:
        logger.warning("search.index_setup_failed", error=str(exc))


async def index_documents(index_name: str, documents: list[dict]) -> bool:
    instance = client()
    if instance is None or not documents:
        return False
    import anyio

    try:
        await anyio.to_thread.run_sync(lambda: instance.index(index_name).add_documents(documents))
        return True
    except Exception as exc:
        logger.debug("search.index_failed", index=index_name, error=str(exc))
        return False


async def delete_document(index_name: str, document_id: str) -> None:
    instance = client()
    if instance is None:
        return
    import anyio

    try:
        await anyio.to_thread.run_sync(
            lambda: instance.index(index_name).delete_document(document_id)
        )
    except Exception:
        # The nightly reindex task repairs any document the live path failed to remove.
        logger.debug("search.delete_failed", index=index_name, document_id=document_id)


def user_document(user: User) -> dict:
    return {
        "id": str(user.id),
        "username": user.username,
        "display_name": user.display_name,
        "bio": user.bio[:500],
        "is_private": user.is_private,
        "is_verified": user.is_verified,
        "status": str(user.status),
        "account_type": str(user.account_type),
        "follower_count": user.follower_count,
        "created_at_ts": int(user.created_at.timestamp()),
    }


def post_document(post: Post, author_username: str, hashtags: list[str]) -> dict:
    return {
        "id": str(post.id),
        "caption": post.caption[:2200],
        "hashtags": hashtags,
        "author_id": str(post.author_id),
        "author_username": author_username,
        "kind": str(post.kind),
        "visibility": str(post.visibility),
        "is_sensitive": post.is_sensitive,
        "location_name": post.location_name or "",
        "engagement_score": post.engagement_score,
        "created_at_ts": int(post.created_at.timestamp()),
    }


def message_document(message: Message, sender_username: str) -> dict:
    return {
        "id": str(message.id),
        "body": message.body[:4096],
        "chat_id": str(message.chat_id),
        "sender_id": str(message.sender_id) if message.sender_id else "",
        "sender_username": sender_username,
        "kind": str(message.kind),
        "seq": message.seq,
        "created_at_ts": int(message.created_at.timestamp()),
    }


def channel_document(chat: Chat) -> dict:
    return {
        "id": str(chat.id),
        "title": chat.title,
        "about": chat.about[:500],
        "username": chat.username or "",
        "is_public": chat.is_public,
        "kind": str(chat.kind),
        "member_count": chat.member_count,
    }


# --------------------------------------------------------------------- searching
@dataclass
class SearchOutcome:
    users: list[User]
    hashtags: list[Hashtag]
    posts: list[Post]
    channels: list[Chat]
    messages: list[Message]
    engine: str
    took_ms: int


async def unified_search(
    session: AsyncSession,
    viewer: User,
    query_text: str,
    *,
    types: list[str],
    limit: int = 10,
) -> SearchOutcome:
    started = time.perf_counter()
    cleaned = query_text.strip()[:128]
    if not cleaned:
        return SearchOutcome([], [], [], [], [], "none", 0)

    use_engine = await engine_available()
    engine_name = "meilisearch" if use_engine else "postgres"

    users = await _search_users(session, viewer, cleaned, limit) if "user" in types else []
    hashtags = await _search_hashtags(session, cleaned, limit) if "hashtag" in types else []
    posts = (
        await _search_posts(session, viewer, cleaned, limit, use_engine) if "post" in types else []
    )
    channels = await _search_channels(session, cleaned, limit) if "channel" in types else []
    messages = (
        await search_messages(session, viewer, cleaned, limit=limit) if "message" in types else []
    )

    return SearchOutcome(
        users=users,
        hashtags=hashtags,
        posts=posts,
        channels=channels,
        messages=messages,
        engine=engine_name,
        took_ms=int((time.perf_counter() - started) * 1000),
    )


async def _search_users(
    session: AsyncSession, viewer: User, query_text: str, limit: int
) -> list[User]:
    """Exact prefix first, then trigram similarity.

    Ordering by whether the username *starts with* the query is what makes typing "nad" surface
    "nadia" rather than "bernadette".
    """
    lowered = query_text.lower().lstrip("@")
    pattern = f"%{lowered}%"
    result = await session.execute(
        visibility.visible_users_query(viewer.id)
        .where(
            or_(
                User.username_lower.like(pattern),
                func.lower(User.display_name).like(pattern),
            )
        )
        .order_by(
            User.username_lower.like(f"{lowered}%").desc(),
            User.is_verified.desc(),
            User.follower_count.desc(),
        )
        .limit(limit)
    )
    return list(result.scalars().all())


async def _search_hashtags(session: AsyncSession, query_text: str, limit: int) -> list[Hashtag]:
    lowered = query_text.lower().lstrip("#")
    result = await session.execute(
        select(Hashtag)
        .where(Hashtag.tag.like(f"%{lowered}%"), Hashtag.is_blocked.is_(False))
        .order_by(Hashtag.tag.like(f"{lowered}%").desc(), Hashtag.post_count.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def _search_posts(
    session: AsyncSession, viewer: User, query_text: str, limit: int, use_engine: bool
) -> list[Post]:
    """Engine path returns IDs; the database still enforces visibility.

    This is the important half: we let Meilisearch decide *relevance* but never *permission*.
    """
    from app.services.posts import post_query_with_relations

    if use_engine:
        instance = client()
        if instance is not None:
            import anyio

            try:
                response = await anyio.to_thread.run_sync(
                    lambda: instance.index(INDEX_POSTS).search(
                        query_text, {"limit": limit * 3, "attributesToRetrieve": ["id"]}
                    )
                )
                ids = [uuid.UUID(hit["id"]) for hit in response.get("hits", [])]
                if ids:
                    result = await session.execute(
                        post_query_with_relations()
                        .where(Post.id.in_(ids))
                        .where(
                            Post.id.in_(
                                select(Post.id).where(
                                    Post.id.in_(
                                        select(
                                            visibility.visible_posts_query(viewer.id)
                                            .subquery()
                                            .c.id
                                        )
                                    )
                                )
                            )
                        )
                        .limit(limit)
                    )
                    posts = list(result.scalars().all())
                    order = {pid: index for index, pid in enumerate(ids)}
                    posts.sort(key=lambda p: order.get(p.id, 999))
                    return posts
            except Exception as exc:
                logger.debug("search.engine_query_failed", error=str(exc))
                reset_availability()

    visible_ids = select(visibility.visible_posts_query(viewer.id).subquery().c.id)
    result = await session.execute(
        post_query_with_relations()
        .where(
            Post.id.in_(visible_ids),
            or_(
                sql_text("caption_tsv @@ plainto_tsquery('simple', :q)").bindparams(q=query_text),
                Post.caption.ilike(f"%{query_text}%"),
            ),
        )
        .order_by(Post.engagement_score.desc(), Post.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def _search_channels(session: AsyncSession, query_text: str, limit: int) -> list[Chat]:
    pattern = f"%{query_text.lower().lstrip('@')}%"
    result = await session.execute(
        select(Chat)
        .where(
            Chat.kind == ChatKind.CHANNEL,
            Chat.is_public.is_(True),
            Chat.deleted_at.is_(None),
            or_(func.lower(Chat.title).like(pattern), func.lower(Chat.username).like(pattern)),
        )
        .order_by(Chat.member_count.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def search_messages(
    session: AsyncSession, viewer: User, query_text: str, *, limit: int = 20
) -> list[Message]:
    """Message search, hard-scoped to the caller's own chats.

    The chat-membership subquery is not an optimisation — it is the security boundary. Even if
    the search engine returned every message in the system, this filter would discard anything
    the caller cannot see.
    """
    my_chats = select(ChatMember.chat_id).where(
        ChatMember.user_id == viewer.id,
        ChatMember.role.not_in([ChatMemberRole.LEFT, ChatMemberRole.BANNED]),
    )
    result = await session.execute(
        select(Message)
        .where(
            Message.chat_id.in_(my_chats),
            Message.state != MessageState.DELETED,
            Message.state != MessageState.SCHEDULED,
            or_(
                sql_text("body_tsv @@ plainto_tsquery('simple', :q)").bindparams(q=query_text),
                Message.body.ilike(f"%{query_text}%"),
            ),
        )
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


# --------------------------------------------------------------------- recent searches
async def add_recent(user_id: uuid.UUID, term: str) -> None:
    from app.core.redis_client import get_redis

    key = f"recent_search:{user_id}"
    try:
        redis = get_redis()
        async with redis.pipeline(transaction=True) as pipe:
            pipe.lrem(key, 0, term)
            pipe.lpush(key, term)
            pipe.ltrim(key, 0, 19)
            pipe.expire(key, 86400 * 90)
            await pipe.execute()
    except Exception:
        # Recent-search history is a convenience; losing an entry is invisible.
        logger.debug("search.recent_push_failed", user_id=str(user_id))


async def recent_searches(user_id: uuid.UUID) -> list[str]:
    from app.core.redis_client import get_redis

    try:
        return cast("list[str]", await get_redis().lrange(f"recent_search:{user_id}", 0, 19))
    except Exception:
        return []


async def clear_recent(user_id: uuid.UUID) -> None:
    from app.core.redis_client import get_redis

    with contextlib.suppress(Exception):
        await get_redis().delete(f"recent_search:{user_id}")
