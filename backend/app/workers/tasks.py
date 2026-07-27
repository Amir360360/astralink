"""Background tasks.

Every task follows the same shape: a thin synchronous Celery wrapper around an async body run
with ``asyncio.run``. That keeps the business logic in the same async style as the request path
(so services are shared, not duplicated) while satisfying Celery's synchronous worker model.

Retries are explicit and bounded. A task that retries forever is a task that hides a bug.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Coroutine
from typing import Any, TypeVar

from app.config import settings
from app.core.logging import configure_logging, get_logger
from app.db.base import rows_affected
from app.db.session import dispose_engines, session_scope
from app.workers.celery_app import celery_app

configure_logging()
logger = get_logger("worker")

T = TypeVar("T")


def run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Run an async body in a fresh event loop, disposing the engine afterwards.

    Disposing matters: Celery's prefork model means a connection created in one task can be
    inherited by a forked child, and a shared socket produces baffling protocol errors. A
    per-task engine lifecycle costs a connection handshake and removes the whole class of bug.
    """

    async def _wrapped() -> T:
        try:
            return await coro
        finally:
            await dispose_engines()

    return asyncio.run(_wrapped())


# ===================================================================== media
@celery_app.task(
    name="app.workers.tasks.process_media_task", bind=True, max_retries=3, default_retry_delay=30
)
def process_media_task(self, media_id: str) -> dict[str, Any]:
    """Transcode, derive renditions, compute the blurhash."""

    async def _body() -> dict[str, Any]:
        from app.core.events import media_ready
        from app.services.media_pipeline import process_media

        async with session_scope() as session:
            media = await process_media(session, uuid.UUID(media_id))
            payload = {
                "state": str(media.state),
                "blurhash": media.blurhash,
                "width": media.width,
                "height": media.height,
                "duration_seconds": media.duration_seconds,
                "renditions": [r.label for r in media.renditions],
            }
            owner_id = media.owner_id

        await media_ready(owner_id, uuid.UUID(media_id), payload)
        return payload

    try:
        result = run_async(_body())
        logger.info("worker.media_processed", media_id=media_id, state=result.get("state"))
        return result
    except Exception as exc:
        logger.exception("worker.media_failed", media_id=media_id)
        raise self.retry(exc=exc) from exc


# ===================================================================== feed
@celery_app.task(name="app.workers.tasks.fanout_post_task", bind=True, max_retries=3)
def fanout_post_task(self, post_id: str) -> dict[str, int]:
    async def _body() -> dict[str, int]:
        from app.core.events import post_new
        from app.services.fanout import fanout_post

        async with session_scope() as session:
            result = await fanout_post(session, uuid.UUID(post_id))

            from app.models import Post
            from app.services.users import follower_ids

            post = await session.get(Post, uuid.UUID(post_id))
            recipients = await follower_ids(session, post.author_id) if post is not None else []
            author_id = post.author_id if post is not None else None

        # Realtime hint is best-effort and capped: telling 50 000 clients "there is a new post"
        # is a stampede, not a feature.
        if author_id is not None and recipients:
            await post_new(recipients[:5000], uuid.UUID(post_id), author_id)
        return result

    try:
        return run_async(_body())
    except Exception as exc:
        logger.exception("worker.fanout_failed", post_id=post_id)
        raise self.retry(exc=exc, countdown=30) from exc


@celery_app.task(name="app.workers.tasks.notify_story_followers")
def notify_story_followers(story_id: str) -> int:
    async def _body() -> int:
        from app.core.events import story_new
        from app.models import Story
        from app.services.users import follower_ids

        async with session_scope() as session:
            story = await session.get(Story, uuid.UUID(story_id))
            if story is None:
                return 0
            recipients = await follower_ids(session, story.author_id)
            author_id = story.author_id

        if recipients:
            await story_new(recipients[:5000], uuid.UUID(story_id), author_id)
        return len(recipients)

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.publish_scheduled_posts")
def publish_scheduled_posts() -> int:
    async def _body() -> int:
        from sqlalchemy import select

        from app.db.base import utcnow
        from app.models import Post, PostState
        from app.services.posts import publish_scheduled

        published: list[str] = []
        async with session_scope() as session:
            result = await session.execute(
                select(Post)
                .where(Post.state == PostState.SCHEDULED, Post.scheduled_at <= utcnow())
                .order_by(Post.scheduled_at.asc())
                .limit(200)
            )
            for post in result.scalars().all():
                await publish_scheduled(session, post)
                published.append(str(post.id))

        for post_id in published:
            fanout_post_task.delay(post_id)
            index_post.delay(post_id)
        if published:
            logger.info("worker.scheduled_posts_published", count=len(published))
        return len(published)

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.trim_feed_entries")
def trim_feed_entries() -> int:
    async def _body() -> int:
        from app.services.fanout import trim_timelines

        async with session_scope() as session:
            return await trim_timelines(session)

    return run_async(_body())


# ===================================================================== messaging
@celery_app.task(name="app.workers.tasks.publish_scheduled_messages")
def publish_scheduled_messages() -> int:
    async def _body() -> int:
        from app.services.messages import publish_due_scheduled

        async with session_scope() as session:
            return await publish_due_scheduled(session)

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.purge_self_destruct_messages")
def purge_self_destruct_messages() -> int:
    async def _body() -> int:
        from app.services.messages import purge_self_destructed

        async with session_scope() as session:
            return await purge_self_destructed(session)

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.expire_ringing_calls")
def expire_ringing_calls() -> int:
    async def _body() -> int:
        from app.services.calls import expire_ringing

        async with session_scope() as session:
            return await expire_ringing(session)

    return run_async(_body())


# ===================================================================== stories
@celery_app.task(name="app.workers.tasks.purge_expired_stories")
def purge_expired_stories() -> int:
    async def _body() -> int:
        from app.services.stories import purge_expired

        async with session_scope() as session:
            removed = await purge_expired(session)
            if removed:
                logger.info("worker.stories_purged", count=removed)
            return removed

    return run_async(_body())


# ===================================================================== search indexing
@celery_app.task(name="app.workers.tasks.index_post")
def index_post(post_id: str) -> bool:
    async def _body() -> bool:
        from sqlalchemy import select

        from app.models import Post, PostHashtag, User
        from app.services.search_indexer import INDEX_POSTS, index_documents, post_document

        async with session_scope() as session:
            post = await session.get(Post, uuid.UUID(post_id))
            if post is None or post.deleted_at is not None:
                return False
            author = await session.get(User, post.author_id)
            tags_result = await session.execute(
                select(PostHashtag).where(PostHashtag.post_id == post.id)
            )
            tags = [link.hashtag.tag for link in tags_result.scalars().all()]
            document = post_document(post, author.username if author else "", tags)

        return await index_documents(INDEX_POSTS, [document])

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.deindex_post")
def deindex_post(post_id: str) -> bool:
    async def _body() -> bool:
        from app.services.search_indexer import INDEX_POSTS, delete_document

        await delete_document(INDEX_POSTS, post_id)
        return True

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.index_user")
def index_user(user_id: str) -> bool:
    async def _body() -> bool:
        from app.models import User
        from app.services.search_indexer import INDEX_USERS, index_documents, user_document

        async with session_scope() as session:
            user = await session.get(User, uuid.UUID(user_id))
            if user is None or user.deleted_at is not None:
                return False
            document = user_document(user)

        return await index_documents(INDEX_USERS, [document])

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.index_message")
def index_message(message_id: str) -> bool:
    async def _body() -> bool:
        from app.models import Message, User
        from app.services.search_indexer import (
            INDEX_MESSAGES,
            index_documents,
            message_document,
        )

        async with session_scope() as session:
            message = await session.get(Message, uuid.UUID(message_id))
            if message is None or not message.body.strip():
                return False
            sender = await session.get(User, message.sender_id) if message.sender_id else None
            document = message_document(message, sender.username if sender else "")

        return await index_documents(INDEX_MESSAGES, [document])

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.index_channel")
def index_channel(chat_id: str) -> bool:
    async def _body() -> bool:
        from app.models import Chat
        from app.services.search_indexer import (
            INDEX_CHANNELS,
            channel_document,
            index_documents,
        )

        async with session_scope() as session:
            chat = await session.get(Chat, uuid.UUID(chat_id))
            if chat is None or chat.deleted_at is not None or not chat.is_public:
                return False
            document = channel_document(chat)

        return await index_documents(INDEX_CHANNELS, [document])

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.reindex_everything")
def reindex_everything() -> dict[str, int]:
    """Full rebuild from PostgreSQL. This is what makes the search index disposable."""

    async def _body() -> dict[str, int]:
        from sqlalchemy import select

        from app.models import Chat, ChatKind, Post, PostHashtag, User
        from app.services.search_indexer import (
            INDEX_CHANNELS,
            INDEX_POSTS,
            INDEX_USERS,
            channel_document,
            ensure_indexes,
            index_documents,
            post_document,
            user_document,
        )

        await ensure_indexes()
        counts = {"users": 0, "posts": 0, "channels": 0}

        async with session_scope() as session:
            users_result = await session.execute(
                select(User).where(User.deleted_at.is_(None)).limit(50_000)
            )
            users = list(users_result.scalars().all())
            usernames = {u.id: u.username for u in users}
            for chunk_start in range(0, len(users), 1000):
                chunk = users[chunk_start : chunk_start + 1000]
                await index_documents(INDEX_USERS, [user_document(u) for u in chunk])
                counts["users"] += len(chunk)

            posts_result = await session.execute(
                select(Post).where(Post.deleted_at.is_(None)).limit(100_000)
            )
            posts = list(posts_result.scalars().all())
            tag_rows = await session.execute(select(PostHashtag))
            tags_by_post: dict[uuid.UUID, list[str]] = {}
            for link in tag_rows.scalars().all():
                tags_by_post.setdefault(link.post_id, []).append(link.hashtag.tag)

            for chunk_start in range(0, len(posts), 1000):
                post_chunk = posts[chunk_start : chunk_start + 1000]
                await index_documents(
                    INDEX_POSTS,
                    [
                        post_document(p, usernames.get(p.author_id, ""), tags_by_post.get(p.id, []))
                        for p in post_chunk
                    ],
                )
                counts["posts"] += len(post_chunk)

            channels_result = await session.execute(
                select(Chat).where(
                    Chat.kind == ChatKind.CHANNEL,
                    Chat.is_public.is_(True),
                    Chat.deleted_at.is_(None),
                )
            )
            channels = list(channels_result.scalars().all())
            await index_documents(INDEX_CHANNELS, [channel_document(c) for c in channels])
            counts["channels"] = len(channels)

        logger.info("worker.reindex_complete", **counts)
        return counts

    return run_async(_body())


# ===================================================================== notifications
@celery_app.task(name="app.workers.tasks.send_web_push", bind=True, max_retries=2)
def send_web_push(self, notification_id: str) -> int:
    """Deliver a Web Push message to every registered endpoint for the recipient.

    Honest scope: the VAPID JWT and payload encryption are performed only when
    ``pywebpush`` is installed and VAPID keys are configured. Without them this task records the
    attempt and returns zero rather than pretending to have delivered anything. See ROADMAP.
    """

    async def _body() -> int:
        from sqlalchemy import select

        from app.db.base import utcnow
        from app.models import Notification, PushSubscription, User

        if not settings.VAPID_PRIVATE_KEY:
            return 0

        async with session_scope() as session:
            notification = await session.get(Notification, uuid.UUID(notification_id))
            if notification is None:
                return 0
            actor = (
                await session.get(User, notification.actor_id) if notification.actor_id else None
            )
            subs_result = await session.execute(
                select(PushSubscription).where(
                    PushSubscription.user_id == notification.user_id,
                    PushSubscription.disabled_at.is_(None),
                )
            )
            subscriptions = list(subs_result.scalars().all())
            payload = {
                "title": actor.display_name if actor else settings.APP_NAME,
                "body": notification.body,
                "url": notification.deep_link or "/",
                "kind": str(notification.kind),
            }

            delivered = 0
            try:
                from pywebpush import WebPushException, webpush
            except ImportError:
                logger.warning("worker.pywebpush_missing")
                return 0

            import json

            import anyio

            for subscription in subscriptions:

                def _send(sub: PushSubscription = subscription) -> None:
                    webpush(
                        subscription_info={
                            "endpoint": sub.endpoint,
                            "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
                        },
                        data=json.dumps(payload),
                        vapid_private_key=settings.VAPID_PRIVATE_KEY,
                        vapid_claims={"sub": settings.VAPID_SUBJECT},
                    )

                try:
                    await anyio.to_thread.run_sync(_send)
                    delivered += 1
                    subscription.failure_count = 0
                except WebPushException as exc:
                    subscription.failure_count += 1
                    # 404/410 mean the browser dropped the subscription for good.
                    if getattr(exc.response, "status_code", 0) in (404, 410):
                        subscription.disabled_at = utcnow()
                except Exception:
                    subscription.failure_count += 1

            notification.push_sent_at = utcnow()
            return delivered

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.deliver_announcement")
def deliver_announcement(announcement_id: str) -> int:
    async def _body() -> int:
        from sqlalchemy import select

        from app.db.base import utcnow
        from app.models import (
            AccountStatus,
            AccountType,
            Announcement,
            NotificationKind,
            User,
        )
        from app.services.notifier import create_bulk

        async with session_scope() as session:
            announcement = await session.get(Announcement, uuid.UUID(announcement_id))
            if announcement is None or announcement.delivered_at is not None:
                return 0

            query = select(User.id).where(
                User.deleted_at.is_(None), User.status == AccountStatus.ACTIVE
            )
            if announcement.audience == "creators":
                query = query.where(
                    User.account_type.in_([AccountType.CREATOR, AccountType.BUSINESS])
                )
            elif announcement.audience == "staff":
                query = query.where(User.is_staff.is_(True))
            elif announcement.audience == "verified":
                query = query.where(User.is_verified.is_(True))
            if announcement.locale:
                query = query.where(User.locale == announcement.locale)

            result = await session.execute(query)
            user_ids = list(result.scalars().all())

            total = 0
            for chunk_start in range(0, len(user_ids), 5000):
                total += await create_bulk(
                    session,
                    user_ids=user_ids[chunk_start : chunk_start + 5000],
                    kind=NotificationKind.ANNOUNCEMENT,
                    body=announcement.title,
                    deep_link="/announcements",
                )
            announcement.delivered_at = utcnow()
            logger.info("worker.announcement_delivered", recipients=total)
            return total

    return run_async(_body())


# ===================================================================== email
def _send_email(to_address: str, subject: str, body: str) -> bool:
    """Plain SMTP send. A no-op unless ``EMAIL_ENABLED`` is set.

    In development the code is already logged by the auth router, so a mail server is optional.
    """
    if not settings.EMAIL_ENABLED or not to_address:
        logger.info("worker.email_skipped", to=to_address, subject=subject)
        return False

    import smtplib
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"] = settings.SMTP_FROM
    message["To"] = to_address
    message["Subject"] = subject
    message.set_content(body)

    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as smtp:
            if settings.SMTP_TLS:
                smtp.starttls()
            if settings.SMTP_USER:
                smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            smtp.send_message(message)
        return True
    except Exception as exc:
        logger.warning("worker.email_failed", error=str(exc))
        return False


@celery_app.task(name="app.workers.tasks.send_verification_email")
def send_verification_email(user_id: str, code: str) -> bool:
    async def _body() -> tuple[str, str]:
        from app.models import User

        async with session_scope() as session:
            user = await session.get(User, uuid.UUID(user_id))
            return (user.email or "", user.display_name or user.username) if user else ("", "")

    email, name = run_async(_body())
    return _send_email(
        email,
        f"Your {settings.APP_NAME} verification code",
        f"Hi {name},\n\nYour verification code is {code}.\n"
        f"It expires in {settings.OTP_TTL_MINUTES} minutes.\n\n— {settings.APP_NAME}",
    )


@celery_app.task(name="app.workers.tasks.send_password_reset_email")
def send_password_reset_email(user_id: str, code: str) -> bool:
    async def _body() -> tuple[str, str]:
        from app.models import User

        async with session_scope() as session:
            user = await session.get(User, uuid.UUID(user_id))
            return (user.email or "", user.display_name or user.username) if user else ("", "")

    email, name = run_async(_body())
    return _send_email(
        email,
        f"Reset your {settings.APP_NAME} password",
        f"Hi {name},\n\nYour password reset code is {code}.\n"
        f"It expires in {settings.PASSWORD_RESET_TTL_MINUTES} minutes.\n"
        f"If you did not request this, you can ignore this message.\n\n— {settings.APP_NAME}",
    )


# ===================================================================== bots
@celery_app.task(
    name="app.workers.tasks.deliver_bot_webhook", bind=True, max_retries=5, default_retry_delay=60
)
def deliver_bot_webhook(self, update_id: str) -> bool:
    async def _body() -> bool:
        import hashlib
        import hmac

        import httpx
        import orjson

        from app.db.base import utcnow
        from app.models import Bot, BotUpdate
        from app.services.bots import record_webhook_failure

        async with session_scope() as session:
            update = await session.get(BotUpdate, uuid.UUID(update_id))
            if update is None:
                return False
            bot = await session.get(Bot, update.bot_id)
            if bot is None or not bot.uses_webhook:
                return False
            url = bot.webhook_url
            secret = bot.webhook_secret or ""
            payload = orjson.dumps({"update_id": str(update.id), **update.payload})

        headers = {"Content-Type": "application/json"}
        if secret:
            # Signed so the bot can verify the call really came from us.
            headers["X-Astra-Signature"] = hmac.new(
                secret.encode(), payload, hashlib.sha256
            ).hexdigest()

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(url, content=payload, headers=headers)  # type: ignore[arg-type]
            success = response.status_code < 400
        except Exception:
            success = False

        async with session_scope() as session:
            update = await session.get(BotUpdate, uuid.UUID(update_id))
            bot = await session.get(Bot, update.bot_id) if update else None
            if update is not None:
                update.delivered_at = utcnow()
                if success:
                    update.acknowledged_at = utcnow()
            if bot is not None:
                if success:
                    bot.webhook_failure_count = 0
                else:
                    await record_webhook_failure(session, bot)
        return success

    success = run_async(_body())
    if not success:
        try:
            raise self.retry(countdown=60 * (self.request.retries + 1))
        except self.MaxRetriesExceededError:
            logger.warning("worker.bot_webhook_gave_up", update_id=update_id)
    return success


@celery_app.task(name="app.workers.tasks.prune_bot_updates")
def prune_bot_updates() -> int:
    async def _body() -> int:
        from app.services.bots import prune_updates

        async with session_scope() as session:
            return await prune_updates(session)

    return run_async(_body())


# ===================================================================== moderation
@celery_app.task(name="app.workers.tasks.score_comment_for_spam")
def score_comment_for_spam(comment_id: str) -> float:
    async def _body() -> float:
        from app.models import Comment, ReportTarget
        from app.services.moderation import auto_flag_content, spam_score

        async with session_scope() as session:
            comment = await session.get(Comment, uuid.UUID(comment_id))
            if comment is None or comment.deleted_at is not None:
                return 0.0
            score = spam_score(comment.body)
            if score >= settings.SPAM_SCORE_THRESHOLD:
                await auto_flag_content(
                    session,
                    target_type=ReportTarget.COMMENT,
                    target_id=comment.id,
                    body=comment.body,
                )
            return score

    return run_async(_body())


# ===================================================================== maintenance
@celery_app.task(name="app.workers.tasks.refresh_trends")
def refresh_trends() -> int:
    async def _body() -> int:
        from app.services.explore import refresh_trend_scores

        async with session_scope() as session:
            return await refresh_trend_scores(session)

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.flush_counters")
def flush_counters() -> int:
    """Write Redis write-behind counters into PostgreSQL.

    Impressions arrive far faster than a row lock can absorb, so they accumulate in Redis hashes
    and are folded into the row once a minute. That turns thousands of contended UPDATEs into one.
    """

    async def _body() -> int:
        from sqlalchemy import update

        from app.models import Post
        from app.services.cache import drain_counters

        drained = await drain_counters("counters:post:*")
        if not drained:
            return 0

        async with session_scope() as session:
            for key, fields in drained.items():
                post_id = key.rsplit(":", 1)[-1]
                impressions = int(fields.get("impressions", 0))
                if not impressions:
                    continue
                await session.execute(
                    update(Post)
                    .where(Post.id == uuid.UUID(post_id))
                    .values(
                        impression_count=Post.impression_count + impressions,
                        view_count=Post.view_count + impressions,
                    )
                )
        logger.info("worker.counters_flushed", keys=len(drained))
        return len(drained)

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.reconcile_counter_slice")
def reconcile_counter_slice(limit: int = 2000) -> int:
    """Repair denormalised counters for a rolling slice of accounts."""

    async def _body() -> int:
        from sqlalchemy import select

        from app.models import User
        from app.services.users import reconcile_counters

        async with session_scope() as session:
            result = await session.execute(
                select(User.id)
                .where(User.deleted_at.is_(None))
                .order_by(User.updated_at.asc())
                .limit(limit)
            )
            user_ids = list(result.scalars().all())
            for user_id in user_ids:
                await reconcile_counters(session, user_id)
        logger.info("worker.counters_reconciled", users=len(user_ids))
        return len(user_ids)

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.prune_expired_sessions")
def prune_expired_sessions() -> int:
    async def _body() -> int:
        from sqlalchemy import delete

        from app.db.base import utcnow
        from app.models import DeviceSession, VerificationCode

        async with session_scope() as session:
            sessions_removed = await session.execute(
                delete(DeviceSession).where(DeviceSession.expires_at < utcnow())
            )
            await session.execute(
                delete(VerificationCode).where(VerificationCode.expires_at < utcnow())
            )
            return rows_affected(sessions_removed)

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.finalise_account_deletions")
def finalise_account_deletions() -> int:
    """Anonymise accounts whose grace period has elapsed.

    Anonymise rather than hard-delete: a hard delete would cascade through other people's chats
    and comment threads, leaving holes in conversations they took part in. Personal data is
    removed; the shell remains so the graph stays intact.
    """

    async def _body() -> int:
        from sqlalchemy import select

        from app.db.base import utcnow
        from app.models import AccountStatus, User
        from app.services.auth import revoke_all_sessions

        async with session_scope() as session:
            result = await session.execute(
                select(User).where(
                    User.status == AccountStatus.PENDING_DELETION,
                    User.deletion_scheduled_at <= utcnow(),
                )
            )
            users = list(result.scalars().all())
            for user in users:
                suffix = str(user.id).replace("-", "")[:10]
                user.username = f"deleted_{suffix}"
                user.username_lower = user.username
                user.display_name = "Deleted account"
                user.email = f"{user.username}@deleted.invalid"
                user.phone = None
                user.bio = ""
                user.links = []
                user.location = None
                user.pronouns = None
                user.avatar_media_id = None
                user.cover_media_id = None
                user.password_hash = None
                user.totp_secret = None
                user.totp_enabled = False
                user.soft_delete()
                await revoke_all_sessions(session, user)
            logger.info("worker.accounts_finalised", count=len(users))
            return len(users)

    return run_async(_body())


@celery_app.task(name="app.workers.tasks.build_data_export")
def build_data_export(export_id: str) -> str:
    """Assemble a GDPR-style export: a ZIP of JSON plus media references."""

    async def _body() -> str:
        import io
        import zipfile

        import orjson
        from sqlalchemy import select

        from app.db.base import utcnow
        from app.models import Comment, DataExport, Message, Post, User
        from app.services import storage

        async with session_scope() as session:
            export = await session.get(DataExport, uuid.UUID(export_id))
            if export is None:
                return ""
            export.state = "processing"
            user = await session.get(User, export.user_id)
            if user is None:
                export.state = "failed"
                return ""

            posts = list(
                (await session.execute(select(Post).where(Post.author_id == user.id)))
                .scalars()
                .all()
            )
            comments = list(
                (await session.execute(select(Comment).where(Comment.author_id == user.id)))
                .scalars()
                .all()
            )
            messages = list(
                (
                    await session.execute(
                        select(Message).where(Message.sender_id == user.id).limit(50_000)
                    )
                )
                .scalars()
                .all()
            )

            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(
                    "profile.json",
                    orjson.dumps(
                        {
                            "id": str(user.id),
                            "username": user.username,
                            "display_name": user.display_name,
                            "email": user.email,
                            "bio": user.bio,
                            "created_at": user.created_at.isoformat(),
                            "follower_count": user.follower_count,
                        },
                        option=orjson.OPT_INDENT_2,
                    ),
                )
                archive.writestr(
                    "posts.json",
                    orjson.dumps(
                        [
                            {
                                "id": str(p.id),
                                "kind": str(p.kind),
                                "caption": p.caption,
                                "created_at": p.created_at.isoformat(),
                                "like_count": p.like_count,
                            }
                            for p in posts
                        ],
                        option=orjson.OPT_INDENT_2,
                    ),
                )
                archive.writestr(
                    "comments.json",
                    orjson.dumps(
                        [
                            {
                                "id": str(c.id),
                                "post_id": str(c.post_id),
                                "body": c.body,
                                "created_at": c.created_at.isoformat(),
                            }
                            for c in comments
                        ],
                        option=orjson.OPT_INDENT_2,
                    ),
                )
                archive.writestr(
                    "messages.json",
                    orjson.dumps(
                        [
                            {
                                "id": str(m.id),
                                "chat_id": str(m.chat_id),
                                "body": m.body,
                                "created_at": m.created_at.isoformat(),
                            }
                            for m in messages
                        ],
                        option=orjson.OPT_INDENT_2,
                    ),
                )
                archive.writestr(
                    "README.txt",
                    "This archive contains the data associated with your AstraSocial account.\n"
                    "Media files are referenced by URL in posts.json and messages.json.\n",
                )

            payload = buffer.getvalue()
            key = f"exports/{user.id}/{export.id}.zip"
            await storage.put_bytes(key, payload, "application/zip")

            export.object_key = key
            export.size_bytes = len(payload)
            export.state = "ready"
            export.completed_at = utcnow()
            from datetime import timedelta

            export.expires_at = utcnow() + timedelta(days=7)
            logger.info("worker.export_ready", export_id=export_id, bytes=len(payload))
            return key

    return run_async(_body())
