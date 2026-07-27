"""Bots: registration, token lifecycle, webhook and polling delivery.

A bot is a real ``User`` row with ``is_bot = true`` plus a ``Bot`` row holding the credentials.
That choice means every existing code path — chat membership, message sending, mentions,
permissions — works for bots with no special-casing.

Two delivery modes, exactly as Telegram: **webhook** (we POST to the bot) and **polling** (the
bot reads from a durable queue). Webhooks disable themselves after repeated failures so a dead
endpoint cannot generate infinite retries.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import Conflict, NotFound, PermissionDenied
from app.core.logging import get_logger
from app.core.security import generate_bot_token, hash_token
from app.db.base import rows_affected, utcnow
from app.models import (
    AccountStatus,
    Bot,
    BotCommand,
    BotUpdate,
    Chat,
    ChatMember,
    ChatMemberRole,
    Message,
    User,
)
from app.services import audit
from app.services.auth import validate_username
from app.utils.ids import uuid7

logger = get_logger("bots")

MAX_BOTS_PER_USER = 20
WEBHOOK_FAILURE_LIMIT = 20


async def create_bot(
    session: AsyncSession,
    owner: User,
    *,
    username: str,
    name: str,
    description: str = "",
    can_join_groups: bool = True,
    supports_inline: bool = False,
) -> tuple[Bot, str]:
    """Register a bot. Returns ``(bot, plaintext_token)`` — the token is shown once."""
    existing_count = await session.scalar(
        select(func.count()).select_from(Bot).where(Bot.owner_id == owner.id)
    )
    if int(existing_count or 0) >= MAX_BOTS_PER_USER:
        raise PermissionDenied(f"You can own at most {MAX_BOTS_PER_USER} bots", code="bot_limit")

    clean_username = validate_username(username)
    if not clean_username.lower().endswith("bot"):
        clean_username = f"{clean_username}bot"[:30]

    clash = await session.execute(
        select(User.id).where(User.username_lower == clean_username.lower())
    )
    if clash.scalar_one_or_none() is not None:
        raise Conflict("That bot username is taken")

    bot_user = User(
        id=uuid7(),
        username=clean_username,
        username_lower=clean_username.lower(),
        email=f"{clean_username.lower()}@bots.astrasocial.invalid",
        display_name=name[:64],
        bio=description[:500],
        is_bot=True,
        status=AccountStatus.ACTIVE,
        email_verified_at=utcnow(),
    )
    session.add(bot_user)
    await session.flush()

    bot_id = uuid7()
    plaintext, token_hash = generate_bot_token(str(bot_id))
    bot = Bot(
        id=bot_id,
        user_id=bot_user.id,
        owner_id=owner.id,
        name=name[:64],
        description=description[:1000],
        token_hash=token_hash,
        can_join_groups=can_join_groups,
        supports_inline=supports_inline,
    )
    session.add(bot)
    await session.flush()

    await audit.record(
        session, actor_id=owner.id, action="bot.created", target_type="bot", target_id=bot.id
    )
    return bot, plaintext


async def rotate_token(session: AsyncSession, bot: Bot, actor: User) -> str:
    if bot.owner_id != actor.id and not actor.is_staff:
        raise PermissionDenied("This bot is not yours")
    plaintext, token_hash = generate_bot_token(str(bot.id))
    bot.token_hash = token_hash
    bot.token_rotated_at = utcnow()
    await audit.record(
        session,
        actor_id=actor.id,
        action="bot.token_rotated",
        target_type="bot",
        target_id=bot.id,
    )
    return plaintext


async def update_bot(session: AsyncSession, bot: Bot, actor: User, changes: dict) -> Bot:
    if bot.owner_id != actor.id and not actor.is_staff:
        raise PermissionDenied("This bot is not yours")

    for key in (
        "name",
        "description",
        "can_join_groups",
        "can_read_all_group_messages",
        "supports_inline",
        "is_active",
    ):
        if changes.get(key) is not None:
            setattr(bot, key, changes[key])

    if changes.get("commands") is not None:
        await session.execute(delete(BotCommand).where(BotCommand.bot_id == bot.id))
        for command in changes["commands"][:100]:
            session.add(
                BotCommand(
                    bot_id=bot.id,
                    command=command["command"][:32],
                    description=command.get("description", "")[:256],
                )
            )

    bot_user = await session.get(User, bot.user_id)
    if bot_user is not None:
        if changes.get("name"):
            bot_user.display_name = changes["name"][:64]
        if changes.get("description") is not None:
            bot_user.bio = changes["description"][:500]
    return bot


async def set_webhook(
    session: AsyncSession, bot: Bot, actor: User, *, url: str | None, secret: str | None
) -> Bot:
    """Set or clear the webhook.

    HTTPS is required: a bot token travelling to an HTTP endpoint is a token in plaintext on the
    wire. Localhost is allowed for development only.
    """
    if bot.owner_id != actor.id and not actor.is_staff:
        raise PermissionDenied("This bot is not yours")

    if url:
        from app.config import settings

        is_local = url.startswith(("http://localhost", "http://127.0.0.1"))
        if not url.startswith("https://") and not (is_local and not settings.is_production):
            raise PermissionDenied("Webhook URL must use HTTPS", code="insecure_webhook")

    bot.webhook_url = url
    bot.webhook_secret = secret
    bot.webhook_failure_count = 0
    bot.webhook_disabled_at = None
    return bot


async def enqueue_update(
    session: AsyncSession, bot: Bot, *, update_kind: str, payload: dict
) -> BotUpdate:
    """Queue an update for delivery, by webhook or by polling."""
    update = BotUpdate(bot_id=bot.id, update_kind=update_kind, payload=payload, created_at=utcnow())
    session.add(update)
    await session.flush()

    if bot.uses_webhook:
        from app.workers.tasks import deliver_bot_webhook

        deliver_bot_webhook.delay(str(update.id))
    return update


async def fetch_updates(session: AsyncSession, bot: Bot, *, limit: int = 100) -> list[BotUpdate]:
    """Long-poll style fetch. Marks rows delivered but leaves acknowledgement to the bot."""
    result = await session.execute(
        select(BotUpdate)
        .where(BotUpdate.bot_id == bot.id, BotUpdate.acknowledged_at.is_(None))
        .order_by(BotUpdate.created_at.asc())
        .limit(min(limit, 100))
    )
    updates = list(result.scalars().all())
    now = utcnow()
    for update in updates:
        update.delivered_at = now
    return updates


async def acknowledge(session: AsyncSession, bot: Bot, update_ids: list[uuid.UUID]) -> int:
    from sqlalchemy import update as sql_update

    result = await session.execute(
        sql_update(BotUpdate)
        .where(BotUpdate.bot_id == bot.id, BotUpdate.id.in_(update_ids))
        .values(acknowledged_at=utcnow())
    )
    return rows_affected(result)


async def notify_bots_in_chat(session: AsyncSession, chat: Chat, message: Message) -> int:
    """Deliver a message to bots that are members of the chat.

    Privacy rule: in a group a bot only sees messages that are commands, replies to it, or
    mention it — unless it holds ``can_read_all_group_messages``. Defaulting to full visibility
    would make adding any bot to a group a data-sharing decision users do not expect.
    """
    from app.utils.text import extract_mentions, parse_command

    result = await session.execute(
        select(Bot, User.username)
        .join(User, User.id == Bot.user_id)
        .join(ChatMember, ChatMember.user_id == Bot.user_id)
        .where(
            ChatMember.chat_id == chat.id,
            ChatMember.role.not_in([ChatMemberRole.LEFT, ChatMemberRole.BANNED]),
            Bot.is_active.is_(True),
        )
    )
    rows = list(result.all())
    if not rows:
        return 0

    command = parse_command(message.body)
    mentions = set(extract_mentions(message.body))
    replied_to_bot_id: uuid.UUID | None = None
    if message.reply_to_id:
        parent = await session.get(Message, message.reply_to_id)
        if parent is not None:
            replied_to_bot_id = parent.sender_id

    delivered = 0
    for bot, bot_username in rows:
        if bot.user_id == message.sender_id:
            continue
        should_deliver = (
            chat.kind == "direct"
            or bot.can_read_all_group_messages
            or (
                command is not None
                and (command[1] is None or command[1].lower() == bot_username.lower())
            )
            or bot_username.lower() in mentions
            or replied_to_bot_id == bot.user_id
        )
        if not should_deliver:
            continue

        await enqueue_update(
            session,
            bot,
            update_kind="message",
            payload={
                "message_id": str(message.id),
                "chat_id": str(chat.id),
                "chat_kind": str(chat.kind),
                "sender_id": str(message.sender_id) if message.sender_id else None,
                "text": message.body,
                "command": command[0] if command else None,
                "reply_to_id": str(message.reply_to_id) if message.reply_to_id else None,
                "created_at": message.created_at.isoformat(),
            },
        )
        delivered += 1
    return delivered


async def record_webhook_failure(session: AsyncSession, bot: Bot) -> None:
    """Disable a persistently failing webhook rather than retrying forever."""
    bot.webhook_failure_count += 1
    if bot.webhook_failure_count >= WEBHOOK_FAILURE_LIMIT:
        bot.webhook_disabled_at = utcnow()
        logger.warning(
            "bots.webhook_disabled", bot_id=str(bot.id), failures=bot.webhook_failure_count
        )


async def prune_updates(session: AsyncSession, *, older_than_hours: int = 24) -> int:
    result = await session.execute(
        delete(BotUpdate).where(BotUpdate.created_at < utcnow() - timedelta(hours=older_than_hours))
    )
    return rows_affected(result)


async def get_owned_bot(session: AsyncSession, bot_id: uuid.UUID, actor: User) -> Bot:
    bot = await session.get(Bot, bot_id)
    if bot is None:
        raise NotFound("Bot not found")
    if bot.owner_id != actor.id and not actor.is_staff:
        raise PermissionDenied("This bot is not yours")
    return bot


async def authenticate_token(session: AsyncSession, token: str) -> Bot | None:
    result = await session.execute(select(Bot).where(Bot.token_hash == hash_token(token)))
    bot = result.scalar_one_or_none()
    return bot if bot is not None and bot.is_active else None
