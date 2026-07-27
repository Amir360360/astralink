"""Bot platform tests.

This module exists because writing `ROADMAP.md` turned up an uncomfortable fact: the bot
subsystem — tokens, the update queue, webhooks, and the rule governing what a bot is allowed
to *see* in a group — had no automated coverage whatsoever. A grep for bot tests returned a
single match, and that match was `test_blocking_severs_both_follow_edges`, which happens to
contain the substring "both".

The privacy rule in `notify_bots_in_chat` is the part that most deserves a test. Adding a bot
to a group should not be a data-sharing decision the user did not realise they were making, so
by default a bot in a group receives only messages that are commands addressed to it, replies
to it, or mentions of it. That default is a security property, and a security property with no
test is a hope.
"""

from __future__ import annotations

import uuid

import pytest

from app.core.exceptions import Conflict, NotFound, PermissionDenied
from app.core.security import hash_token
from app.models import Bot, BotCommand, BotUpdate, ChatMember, ChatMemberRole
from app.services import bots as bot_service
from app.services import messages as message_service
from tests.conftest import make_direct_chat, make_group, make_user


async def _make_bot(session, owner, username: str = "helper", **kwargs) -> tuple[Bot, str]:
    bot, token = await bot_service.create_bot(
        session, owner, username=username, name="Helper", **kwargs
    )
    await session.flush()
    return bot, token


async def _add_bot_to_chat(session, chat, bot: Bot) -> ChatMember:
    from app.db.base import utcnow

    member = ChatMember(
        chat_id=chat.id,
        user_id=bot.user_id,
        role=ChatMemberRole.MEMBER,
        joined_at=utcnow(),
    )
    session.add(member)
    await session.flush()
    return member


# ------------------------------------------------------------------ registration
async def test_creating_a_bot_mints_a_backing_user_and_a_one_time_token(session) -> None:
    owner = await make_user(session, "botowner")
    bot, token = await _make_bot(session, owner, username="weather")

    # The username is forced to end in "bot" so a bot is never mistaken for a person.
    from app.models import User

    bot_user = await session.get(User, bot.user_id)
    assert bot_user is not None
    assert bot_user.username == "weatherbot"
    assert bot_user.is_bot is True

    # Only the hash is stored. The plaintext is returned once and never again.
    assert token
    assert bot.token_hash == hash_token(token)
    assert token not in (bot.token_hash or "")


async def test_bot_username_collision_is_rejected(session) -> None:
    owner = await make_user(session, "clashowner")
    await _make_bot(session, owner, username="dupe")
    with pytest.raises(Conflict):
        await _make_bot(session, owner, username="dupe")


async def test_bot_ownership_limit_is_enforced(session) -> None:
    owner = await make_user(session, "hoarder")
    for index in range(bot_service.MAX_BOTS_PER_USER):
        await _make_bot(session, owner, username=f"limit{index}")
    with pytest.raises(PermissionDenied) as excinfo:
        await _make_bot(session, owner, username="onetoomany")
    assert excinfo.value.code == "bot_limit"


# ------------------------------------------------------------------ tokens
async def test_token_authenticates_and_rotation_invalidates_the_old_one(session) -> None:
    owner = await make_user(session, "rotator")
    bot, original = await _make_bot(session, owner, username="rotate")

    assert (await bot_service.authenticate_token(session, original)) is not None

    replacement = await bot_service.rotate_token(session, bot, owner)
    await session.flush()

    assert replacement != original
    assert (await bot_service.authenticate_token(session, replacement)) is not None
    # The whole point of rotation: the leaked token stops working.
    assert (await bot_service.authenticate_token(session, original)) is None


async def test_deactivated_bot_cannot_authenticate(session) -> None:
    owner = await make_user(session, "deactivator")
    bot, token = await _make_bot(session, owner, username="offswitch")

    await bot_service.update_bot(session, bot, owner, {"is_active": False})
    await session.flush()
    assert (await bot_service.authenticate_token(session, token)) is None


async def test_a_stranger_cannot_rotate_or_update_someone_elses_bot(session) -> None:
    owner = await make_user(session, "legitowner")
    stranger = await make_user(session, "stranger")
    bot, _ = await _make_bot(session, owner, username="notyours")

    with pytest.raises(PermissionDenied):
        await bot_service.rotate_token(session, bot, stranger)
    with pytest.raises(PermissionDenied):
        await bot_service.update_bot(session, bot, stranger, {"name": "Hijacked"})
    with pytest.raises(PermissionDenied):
        await bot_service.get_owned_bot(session, bot.id, stranger)


async def test_get_owned_bot_reports_a_missing_bot_as_not_found(session) -> None:
    owner = await make_user(session, "seeker")
    with pytest.raises(NotFound):
        await bot_service.get_owned_bot(session, uuid.uuid4(), owner)


# ------------------------------------------------------------------ webhooks
async def test_webhook_must_use_https(session) -> None:
    owner = await make_user(session, "hookowner")
    bot, _ = await _make_bot(session, owner, username="hook")

    with pytest.raises(PermissionDenied) as excinfo:
        await bot_service.set_webhook(
            session, bot, owner, url="http://evil.example/hook", secret=None
        )
    assert excinfo.value.code == "insecure_webhook"

    # HTTPS is fine, and localhost is allowed outside production for development.
    await bot_service.set_webhook(
        session, bot, owner, url="https://example.com/hook", secret="s3cret"
    )
    assert bot.webhook_url == "https://example.com/hook"
    await bot_service.set_webhook(
        session, bot, owner, url="http://localhost:9000/hook", secret=None
    )
    assert bot.webhook_url == "http://localhost:9000/hook"


async def test_setting_a_webhook_clears_previous_failure_state(session) -> None:
    owner = await make_user(session, "recoverowner")
    bot, _ = await _make_bot(session, owner, username="recover")

    for _ in range(bot_service.WEBHOOK_FAILURE_LIMIT):
        await bot_service.record_webhook_failure(session, bot)
    await session.flush()
    assert bot.webhook_disabled_at is not None

    await bot_service.set_webhook(session, bot, owner, url="https://example.com/new", secret=None)
    assert bot.webhook_failure_count == 0
    assert bot.webhook_disabled_at is None


# ------------------------------------------------------------------ update queue
async def test_updates_are_fetched_once_then_acknowledged(session) -> None:
    owner = await make_user(session, "queueowner")
    bot, _ = await _make_bot(session, owner, username="queue")

    for index in range(3):
        await bot_service.enqueue_update(session, bot, update_kind="message", payload={"n": index})

    first = await bot_service.fetch_updates(session, bot)
    await session.flush()
    assert [u.payload["n"] for u in first] == [0, 1, 2]  # oldest first
    assert all(u.delivered_at is not None for u in first)

    # Fetching again still returns them: delivery is not acknowledgement, so a bot that
    # crashes mid-processing does not silently lose its backlog.
    again = await bot_service.fetch_updates(session, bot)
    await session.flush()
    assert len(again) == 3

    acknowledged = await bot_service.acknowledge(session, bot, [first[0].id, first[1].id])
    await session.flush()
    assert acknowledged == 2

    remaining = await bot_service.fetch_updates(session, bot)
    assert [u.payload["n"] for u in remaining] == [2]


async def test_a_bot_cannot_acknowledge_another_bots_updates(session) -> None:
    owner = await make_user(session, "twobots")
    mine, _ = await _make_bot(session, owner, username="mine")
    yours, _ = await _make_bot(session, owner, username="yours")

    theirs = await bot_service.enqueue_update(
        session, yours, update_kind="message", payload={"secret": True}
    )
    assert await bot_service.acknowledge(session, mine, [theirs.id]) == 0
    await session.refresh(theirs)
    assert theirs.acknowledged_at is None


async def test_prune_removes_only_stale_updates(session) -> None:
    from datetime import timedelta

    from app.db.base import utcnow

    owner = await make_user(session, "pruneowner")
    bot, _ = await _make_bot(session, owner, username="prune")

    fresh = await bot_service.enqueue_update(session, bot, update_kind="message", payload={})
    stale = await bot_service.enqueue_update(session, bot, update_kind="message", payload={})
    stale.created_at = utcnow() - timedelta(hours=48)
    await session.flush()

    assert await bot_service.prune_updates(session, older_than_hours=24) == 1
    assert await session.get(BotUpdate, fresh.id) is not None
    assert await session.get(BotUpdate, stale.id) is None


# ------------------------------------------------------------------ commands
async def test_updating_commands_replaces_rather_than_appends(session) -> None:
    from sqlalchemy import select

    owner = await make_user(session, "cmdowner")
    bot, _ = await _make_bot(session, owner, username="cmd")

    await bot_service.update_bot(
        session,
        bot,
        owner,
        {"commands": [{"command": "start", "description": "Begin"}, {"command": "help"}]},
    )
    await session.flush()

    await bot_service.update_bot(
        session, bot, owner, {"commands": [{"command": "stop", "description": "Halt"}]}
    )
    await session.flush()

    result = await session.execute(select(BotCommand).where(BotCommand.bot_id == bot.id))
    assert [c.command for c in result.scalars().all()] == ["stop"]


# ------------------------------------------------------------------ the privacy rule
async def test_bot_in_a_group_sees_only_messages_meant_for_it(session) -> None:
    """The default a user gets when they add a bot to a group.

    Four messages go into the group; the bot should receive exactly the three that address it
    and none of the ordinary conversation.
    """
    owner = await make_user(session, "groupowner")
    talker = await make_user(session, "grouptalker")
    bot, _ = await _make_bot(session, owner, username="quiet")

    chat, owner_member = await make_group(session, owner, talker)
    await _add_bot_to_chat(session, chat, bot)

    async def send(text: str, reply_to_id: uuid.UUID | None = None):
        message = await message_service.send_message(
            session, chat, owner_member, owner, text=text, reply_to_id=reply_to_id
        )
        await session.flush()
        await bot_service.notify_bots_in_chat(session, chat, message)
        await session.flush()
        return message

    # 1. Ordinary chatter — must NOT reach the bot.
    await send("what did everyone think of the demo?")
    assert await _pending(session, bot) == 0

    # 2. A command.
    await send("/summarise the last hour")
    assert await _pending(session, bot) == 1

    # 3. A mention.
    await send("@quietbot can you help")
    assert await _pending(session, bot) == 2

    # 4. A reply to something the bot said.
    from sqlalchemy import select

    from app.models import User

    bot_member = (
        await session.execute(
            select(ChatMember).where(
                ChatMember.chat_id == chat.id, ChatMember.user_id == bot.user_id
            )
        )
    ).scalar_one()
    bot_user = await session.get(User, bot.user_id)
    assert bot_user is not None
    bot_message = await message_service.send_message(
        session, chat, bot_member, bot_user, text="here is the summary"
    )
    await session.flush()
    await bot_service.notify_bots_in_chat(session, chat, bot_message)
    await session.flush()
    before_reply = await _pending(session, bot)
    await send("thanks!", reply_to_id=bot_message.id)
    assert await _pending(session, bot) == before_reply + 1


async def test_privileged_bot_sees_everything_in_a_group(session) -> None:
    """``can_read_all_group_messages`` is the opt-in that turns the default off."""
    owner = await make_user(session, "privowner")
    bot, _ = await _make_bot(session, owner, username="nosy", can_join_groups=True)
    await bot_service.update_bot(session, bot, owner, {"can_read_all_group_messages": True})
    await session.flush()

    chat, owner_member = await make_group(session, owner)
    await _add_bot_to_chat(session, chat, bot)

    message = await message_service.send_message(
        session, chat, owner_member, owner, text="nothing to do with the bot"
    )
    await session.flush()
    await bot_service.notify_bots_in_chat(session, chat, message)
    assert await _pending(session, bot) == 1


async def test_bot_in_a_direct_chat_sees_every_message(session) -> None:
    """A direct chat *is* the conversation with the bot, so the group rule does not apply."""
    owner = await make_user(session, "dmbotowner")
    bot, _ = await _make_bot(session, owner, username="direct")

    from app.models import User

    bot_user = await session.get(User, bot.user_id)
    assert bot_user is not None
    chat, owner_member, _ = await make_direct_chat(session, owner, bot_user)

    message = await message_service.send_message(
        session, chat, owner_member, owner, text="hello there"
    )
    await session.flush()
    await bot_service.notify_bots_in_chat(session, chat, message)
    assert await _pending(session, bot) == 1


async def test_a_bot_never_receives_its_own_messages(session) -> None:
    """Otherwise every bot reply would loop straight back into the bot's own queue."""
    owner = await make_user(session, "loopowner")
    bot, _ = await _make_bot(session, owner, username="loop")
    await bot_service.update_bot(session, bot, owner, {"can_read_all_group_messages": True})
    await session.flush()

    chat, _owner_member = await make_group(session, owner)
    bot_member = await _add_bot_to_chat(session, chat, bot)

    from app.models import User

    bot_user = await session.get(User, bot.user_id)
    assert bot_user is not None
    message = await message_service.send_message(
        session, chat, bot_member, bot_user, text="/anything at all"
    )
    await session.flush()
    await bot_service.notify_bots_in_chat(session, chat, message)
    assert await _pending(session, bot) == 0


async def _pending(session, bot: Bot) -> int:
    """Queued, unacknowledged updates for a bot."""
    from sqlalchemy import func, select

    return int(
        await session.scalar(
            select(func.count())
            .select_from(BotUpdate)
            .where(BotUpdate.bot_id == bot.id, BotUpdate.acknowledged_at.is_(None))
        )
        or 0
    )


# ------------------------------------------------------------------ both send paths
async def test_rest_send_notifies_bots(client) -> None:
    """`POST /chats/{id}/messages` must enqueue an update for a bot in the chat."""
    from sqlalchemy import func, select

    from app.db.session import get_sessionmaker
    from app.models import User
    from tests.conftest import login

    headers = await login(client, "restbotowner")

    async with get_sessionmaker()() as helper:
        owner = (
            await helper.execute(select(User).where(User.username_lower == "restbotowner"))
        ).scalar_one()
        bot, _ = await bot_service.create_bot(
            session=helper, owner=owner, username="restwatch", name="Rest Watcher"
        )
        await helper.commit()
        bot_id, bot_user_id = bot.id, bot.user_id

    # Open a direct chat with the bot's user account, then send through the REST endpoint.
    opened = await client.post(
        "/api/v1/chats/direct", headers=headers, json={"user_id": str(bot_user_id)}
    )
    assert opened.status_code in (200, 201), opened.text
    chat_id = opened.json()["id"]

    sent = await client.post(
        f"/api/v1/chats/{chat_id}/messages", headers=headers, json={"text": "ping"}
    )
    assert sent.status_code in (200, 201), sent.text

    async with get_sessionmaker()() as helper:
        pending = await helper.scalar(
            select(func.count())
            .select_from(BotUpdate)
            .where(BotUpdate.bot_id == bot_id, BotUpdate.acknowledged_at.is_(None))
        )
    assert pending == 1


async def test_websocket_send_notifies_bots(client) -> None:
    """Regression guard for a path that was silently skipping bots entirely.

    The WebSocket is the primary way the app sends a message; the REST endpoint is the
    fallback used when the socket is down. Only the REST handler called
    ``notify_bots_in_chat``, so a bot sitting in a chat saw essentially nothing while the
    connection was healthy — which is to say, almost always.

    This drives the frame handler directly rather than standing up a real socket: the handler
    is an ordinary coroutine, and what is being asserted is that it reaches the notifier.
    """
    import asyncio
    import uuid as uuidlib

    from sqlalchemy import func, select

    from app.db.session import get_sessionmaker
    from app.models import User
    from app.ws.connection_manager import Connection
    from app.ws.protocol import Frame
    from app.ws.router import _on_message_send
    from tests.conftest import login

    headers = await login(client, "wsbotowner")

    async with get_sessionmaker()() as helper:
        owner = (
            await helper.execute(select(User).where(User.username_lower == "wsbotowner"))
        ).scalar_one()
        bot, _ = await bot_service.create_bot(
            session=helper, owner=owner, username="wswatch", name="WS Watcher"
        )
        await helper.commit()
        owner_id, bot_id, bot_user_id = owner.id, bot.id, bot.user_id

    opened = await client.post(
        "/api/v1/chats/direct", headers=headers, json={"user_id": str(bot_user_id)}
    )
    assert opened.status_code in (200, 201), opened.text
    chat_id = opened.json()["id"]

    class _NullSocket:
        """Enough of a WebSocket for the manager to enqueue an ack against."""

        async def send_text(self, _text: str) -> None:
            return None

        async def close(self, code: int = 1000) -> None:
            return None

    connection = Connection(
        socket=_NullSocket(),  # type: ignore[arg-type]
        user_id=owner_id,
        connection_id=uuidlib.uuid4(),
        queue=asyncio.Queue(maxsize=8),
    )

    await _on_message_send(
        connection,
        Frame(type="message.send", data={"chat_id": chat_id, "text": "ping over the socket"}),
        owner_id,
        "wsbotowner",
    )

    async with get_sessionmaker()() as helper:
        pending = await helper.scalar(
            select(func.count())
            .select_from(BotUpdate)
            .where(BotUpdate.bot_id == bot_id, BotUpdate.acknowledged_at.is_(None))
        )
    assert pending == 1, "the WebSocket send path did not notify the bot"
