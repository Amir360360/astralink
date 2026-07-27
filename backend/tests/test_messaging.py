"""Messaging tests: sequence allocation, idempotency, entities, receipts, deletion semantics."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.core.exceptions import PermissionDenied
from app.models import (
    Message,
    MessageDeletion,
    MessageEntity,
    MessageKind,
    MessageState,
    ReadReceipt,
)
from app.services import chats as chat_service
from app.services import messages as message_service
from tests.conftest import make_direct_chat, make_group, make_media, make_user


async def test_direct_chat_is_reused_not_duplicated(session) -> None:
    """The sorted ``dm_key`` is what makes this safe.

    Two people tapping "message" at the same moment must land in the same conversation.
    """
    left = await make_user(session, "dmleft")
    right = await make_user(session, "dmright")

    first, created_first = await chat_service.open_direct_chat(session, left, right)
    await session.flush()
    second, created_second = await chat_service.open_direct_chat(session, right, left)
    await session.flush()

    assert created_first is True
    assert created_second is False
    assert first.id == second.id


async def test_sequence_numbers_are_gapless(session) -> None:
    sender = await make_user(session, "sequencer")
    peer = await make_user(session, "seqpeer")
    chat, sender_member, _ = await make_direct_chat(session, sender, peer)

    sequences = []
    for index in range(5):
        message = await message_service.send_message(
            session, chat, sender_member, sender, text=f"message {index}"
        )
        sequences.append(message.seq)
    await session.flush()

    assert sequences == [1, 2, 3, 4, 5]
    assert chat.message_count == 5
    assert chat.last_message_at is not None


async def test_client_id_makes_sending_idempotent(session) -> None:
    """The offline-queue guarantee.

    A client that reconnects and replays its queue must not double-post.
    """
    sender = await make_user(session, "offlineclient")
    peer = await make_user(session, "offlinepeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    first = await message_service.send_message(
        session, chat, member, sender, text="only once", client_id="queue-item-1"
    )
    await session.flush()
    second = await message_service.send_message(
        session, chat, member, sender, text="different body", client_id="queue-item-1"
    )
    await session.flush()

    assert first.id == second.id
    assert second.body == "only once"  # the original wins
    total = await session.scalar(
        select(func.count()).select_from(Message).where(Message.chat_id == chat.id)
    )
    assert total == 1


async def test_entities_are_derived_server_side(session) -> None:
    sender = await make_user(session, "entitysender")
    peer = await make_user(session, "entitypeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    message = await message_service.send_message(
        session,
        chat,
        member,
        sender,
        text="see https://example.com and #astra",
    )
    await session.flush()

    rows = (
        (await session.execute(select(MessageEntity).where(MessageEntity.message_id == message.id)))
        .scalars()
        .all()
    )
    kinds = {str(row.kind) for row in rows}
    assert "url" in kinds
    assert "hashtag" in kinds


async def test_out_of_range_entities_are_discarded(session) -> None:
    """A malformed offset would corrupt rendering for every client, so it is dropped."""
    sender = await make_user(session, "badentity")
    peer = await make_user(session, "badpeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    message = await message_service.send_message(
        session,
        chat,
        member,
        sender,
        text="short",
        entities=[{"type": "bold", "offset": 100, "length": 50}],
    )
    await session.flush()

    rows = (
        (
            await session.execute(
                select(MessageEntity).where(
                    MessageEntity.message_id == message.id, MessageEntity.kind == "bold"
                )
            )
        )
        .scalars()
        .all()
    )
    assert rows == []


async def test_unread_counts_increment_for_recipients_only(session) -> None:
    sender = await make_user(session, "unreadsender")
    peer = await make_user(session, "unreadpeer")
    chat, sender_member, peer_member = await make_direct_chat(session, sender, peer)

    for index in range(3):
        await message_service.send_message(
            session, chat, sender_member, sender, text=f"ping {index}"
        )
    await session.flush()
    await session.refresh(peer_member)
    await session.refresh(sender_member)

    assert peer_member.unread_count == 3
    assert sender_member.unread_count == 0


async def test_silent_messages_do_not_bump_unread(session) -> None:
    sender = await make_user(session, "silentsender")
    peer = await make_user(session, "silentpeer")
    chat, member, peer_member = await make_direct_chat(session, sender, peer)

    await message_service.send_message(session, chat, member, sender, text="shh", silent=True)
    await session.flush()
    await session.refresh(peer_member)
    assert peer_member.unread_count == 0


async def test_read_watermark_only_moves_forward(session) -> None:
    """An out-of-order read request must not un-read messages.

    ``GREATEST`` in the upsert is what guarantees monotonicity.
    """
    sender = await make_user(session, "reader1")
    peer = await make_user(session, "reader2")
    chat, sender_member, peer_member = await make_direct_chat(session, sender, peer)

    for index in range(5):
        await message_service.send_message(session, chat, sender_member, sender, text=str(index))
    await session.flush()

    await message_service.mark_read(session, chat, peer_member, peer, up_to_seq=4)
    await session.flush()
    await message_service.mark_read(session, chat, peer_member, peer, up_to_seq=2)  # stale
    await session.flush()

    receipt = (
        await session.execute(
            select(ReadReceipt).where(
                ReadReceipt.chat_id == chat.id, ReadReceipt.user_id == peer.id
            )
        )
    ).scalar_one()
    assert receipt.up_to_seq == 4


async def test_reading_clears_the_unread_count(session) -> None:
    sender = await make_user(session, "clearsender")
    peer = await make_user(session, "clearpeer")
    chat, sender_member, peer_member = await make_direct_chat(session, sender, peer)

    for index in range(4):
        await message_service.send_message(session, chat, sender_member, sender, text=str(index))
    await session.flush()

    remaining = await message_service.mark_read(session, chat, peer_member, peer, up_to_seq=4)
    await session.flush()
    assert remaining == 0
    assert peer_member.unread_count == 0


async def test_delete_for_me_leaves_the_message_for_others(session) -> None:
    sender = await make_user(session, "deleteforme")
    peer = await make_user(session, "otherparty")
    chat, sender_member, peer_member = await make_direct_chat(session, sender, peer)

    message = await message_service.send_message(
        session, chat, sender_member, sender, text="private regret"
    )
    await session.flush()

    await message_service.delete_message(
        session, message, chat, peer_member, peer, for_everyone=False
    )
    await session.flush()

    assert message.state != MessageState.DELETED
    assert message.body == "private regret"
    deletions = (
        (
            await session.execute(
                select(MessageDeletion).where(MessageDeletion.message_id == message.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(deletions) == 1

    from app.core.pagination import make_page_request

    for_peer, _, _ = await message_service.history(session, chat, peer, make_page_request(20, None))
    for_sender, _, _ = await message_service.history(
        session, chat, sender, make_page_request(20, None)
    )
    assert message.id not in {m.id for m in for_peer}
    assert message.id in {m.id for m in for_sender}


async def test_delete_for_everyone_clears_the_body(session) -> None:
    sender = await make_user(session, "recaller")
    peer = await make_user(session, "recallpeer")
    chat, sender_member, _ = await make_direct_chat(session, sender, peer)

    message = await message_service.send_message(
        session, chat, sender_member, sender, text="oops wrong chat"
    )
    await session.flush()

    await message_service.delete_message(
        session, message, chat, sender_member, sender, for_everyone=True
    )
    await session.flush()

    assert message.state == MessageState.DELETED
    assert message.body == ""


async def test_only_author_or_moderator_can_delete_for_everyone(session) -> None:
    owner = await make_user(session, "groupowner1")
    author = await make_user(session, "msgauthor")
    bystander = await make_user(session, "bystander")
    chat, owner_member = await make_group(session, owner, author, bystander)

    from app.core.permissions import get_chat_membership

    _, author_member = await get_chat_membership(session, chat.id, author.id)
    _, bystander_member = await get_chat_membership(session, chat.id, bystander.id)

    message = await message_service.send_message(
        session, chat, author_member, author, text="my message"
    )
    await session.flush()

    with pytest.raises(PermissionDenied):
        await message_service.delete_message(
            session, message, chat, bystander_member, bystander, for_everyone=True
        )

    # The owner holds delete_messages, so this succeeds.
    await message_service.delete_message(
        session, message, chat, owner_member, owner, for_everyone=True
    )
    await session.flush()
    assert message.state == MessageState.DELETED


async def test_editing_replaces_entities(session) -> None:
    sender = await make_user(session, "editorsender")
    peer = await make_user(session, "editorpeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    message = await message_service.send_message(session, chat, member, sender, text="first #alpha")
    await session.flush()

    await message_service.edit_message(session, message, sender, text="second #beta", entities=None)
    await session.flush()

    rows = (
        (await session.execute(select(MessageEntity).where(MessageEntity.message_id == message.id)))
        .scalars()
        .all()
    )
    assert message.state == MessageState.EDITED
    assert message.edited_at is not None
    assert len(rows) == 1  # only the new hashtag survives


async def test_cannot_edit_someone_elses_message(session) -> None:
    sender = await make_user(session, "realauthor")
    peer = await make_user(session, "impostor")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    message = await message_service.send_message(session, chat, member, sender, text="mine")
    await session.flush()

    with pytest.raises(PermissionDenied):
        await message_service.edit_message(session, message, peer, text="tampered", entities=None)


async def test_reaction_toggles(session) -> None:
    sender = await make_user(session, "reactsender")
    peer = await make_user(session, "reactpeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    message = await message_service.send_message(session, chat, member, sender, text="react to me")
    await session.flush()

    added, total = await message_service.toggle_reaction(session, message, peer, "🔥")
    await session.flush()
    assert added and total == 1

    added, total = await message_service.toggle_reaction(session, message, peer, "🔥")
    await session.flush()
    assert not added and total == 0


async def test_reaction_summary_reports_the_viewers_own_reaction(session) -> None:
    sender = await make_user(session, "summarysender")
    peer = await make_user(session, "summarypeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    message = await message_service.send_message(session, chat, member, sender, text="poll")
    await session.flush()

    await message_service.toggle_reaction(session, message, peer, "👍")
    await message_service.toggle_reaction(session, message, sender, "👍")
    await session.flush()

    for viewer, expected in ((peer, True), (sender, True)):
        summary = await message_service.reaction_summary(session, [message.id], viewer.id)
        entry = summary[message.id][0]
        assert entry["emoji"] == "👍"
        assert entry["count"] == 2
        assert entry["reacted_by_me"] is expected


async def test_forwarding_preserves_the_original_attribution(session) -> None:
    """A chained forward must keep pointing at the true origin.

    Otherwise a quote can be laundered through intermediaries until it looks like someone else
    said it.
    """
    origin = await make_user(session, "originalauthor")
    middle = await make_user(session, "middleman")
    final = await make_user(session, "finalreader")

    chat_a, member_a, _ = await make_direct_chat(session, origin, middle)
    chat_b, member_b, _ = await make_direct_chat(session, middle, final)

    original = await message_service.send_message(
        session, chat_a, member_a, origin, text="the original claim"
    )
    await session.flush()

    forwards = await message_service.forward_messages(session, original, middle, [chat_b.id])
    await session.flush()
    first_forward = forwards[0]
    assert first_forward.forward_from_user_id == origin.id

    chat_c, member_c, _ = await make_direct_chat(session, final, origin)
    second = await message_service.forward_messages(session, first_forward, final, [chat_c.id])
    await session.flush()
    assert second[0].forward_from_user_id == origin.id
    assert second[0].forward_from_message_id == original.id


async def test_hidden_sender_forward_drops_attribution(session) -> None:
    origin = await make_user(session, "shyauthor")
    forwarder = await make_user(session, "discreet")
    chat_a, member_a, _ = await make_direct_chat(session, origin, forwarder)
    chat_b, _, _ = await make_direct_chat(session, forwarder, await make_user(session, "third"))

    original = await message_service.send_message(
        session, chat_a, member_a, origin, text="anonymous please"
    )
    await session.flush()

    forwards = await message_service.forward_messages(
        session, original, forwarder, [chat_b.id], hide_sender=True
    )
    await session.flush()
    assert forwards[0].forward_from_user_id is None
    assert forwards[0].forward_from_message_id == original.id


async def test_group_mentions_only_notify_actual_members(session) -> None:
    """@-mentioning a non-member must not push a notification for a chat they cannot read."""
    owner = await make_user(session, "mentionowner")
    member_user = await make_user(session, "insider")
    outsider = await make_user(session, "notinchat")
    chat, owner_member = await make_group(session, owner, member_user)

    resolved = await message_service._resolve_mentions(
        session, chat, f"@{member_user.username} @{outsider.username}"
    )
    assert member_user.id in resolved
    assert outsider.id not in resolved


async def test_history_is_keyset_paginated_and_stable(session) -> None:
    from app.core.pagination import decode_cursor, make_page_request

    sender = await make_user(session, "pager1")
    peer = await make_user(session, "pager2")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    for index in range(25):
        await message_service.send_message(session, chat, member, sender, text=f"m{index}")
    await session.flush()

    first, cursor, has_more = await message_service.history(
        session, chat, sender, make_page_request(10, None)
    )
    assert len(first) == 10
    assert has_more
    assert cursor is not None
    assert decode_cursor(cursor)["q"] == first[-1].seq

    second, _, _ = await message_service.history(
        session, chat, sender, make_page_request(10, cursor)
    )
    assert len(second) == 10
    # No overlap: the whole point of keyset pagination.
    assert not ({m.id for m in first} & {m.id for m in second})


async def test_jump_to_message_returns_surrounding_context(session) -> None:
    sender = await make_user(session, "jumper1")
    peer = await make_user(session, "jumper2")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    messages = []
    for index in range(30):
        messages.append(
            await message_service.send_message(session, chat, member, sender, text=f"n{index}")
        )
    await session.flush()

    anchor = messages[15]
    window = await message_service.around_message(session, chat, sender, anchor.id, radius=5)
    sequences = [m.seq for m in window]
    assert anchor.seq in sequences
    assert sequences == sorted(sequences)
    assert len(window) == 11


async def test_in_chat_search_finds_the_message(session) -> None:
    sender = await make_user(session, "searcher1")
    peer = await make_user(session, "searcher2")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    await message_service.send_message(session, chat, member, sender, text="the kerning is off")
    await message_service.send_message(session, chat, member, sender, text="unrelated chatter")
    await session.flush()

    hits = await message_service.search_in_chat(session, chat, sender, "kerning")
    assert len(hits) == 1
    assert "kerning" in hits[0].body


async def test_album_grouping(session) -> None:
    sender = await make_user(session, "albumsender")
    peer = await make_user(session, "albumpeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)
    media = [await make_media(session, sender) for _ in range(3)]

    message = await message_service.send_message(
        session, chat, member, sender, media_ids=[m.id for m in media], text="three shots"
    )
    await session.flush()

    assert message.kind == MessageKind.ALBUM
    assert message.album_id is not None


async def test_kind_is_inferred_from_attachments(session) -> None:
    """Clients must not be able to mislabel a photo as text (or vice versa)."""
    sender = await make_user(session, "kindsender")
    peer = await make_user(session, "kindpeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)
    media = await make_media(session, sender)

    message = await message_service.send_message(
        session, chat, member, sender, kind="text", media_ids=[media.id]
    )
    await session.flush()
    assert message.kind == MessageKind.PHOTO


async def test_leaving_a_group_transfers_ownership(session) -> None:
    """A group must never be left ownerless — the heir is the longest-serving admin/member."""
    from app.core.permissions import get_chat_membership
    from app.models import ChatMemberRole

    owner = await make_user(session, "departing")
    heir = await make_user(session, "successor")
    chat, owner_member = await make_group(session, owner, heir)

    await chat_service.leave_chat(session, chat, owner_member, owner)
    await session.flush()

    _, heir_member = await get_chat_membership(session, chat.id, heir.id)
    assert heir_member.role == ChatMemberRole.OWNER
    assert chat.deleted_at is None


async def test_last_member_leaving_deletes_the_group(session) -> None:
    owner = await make_user(session, "lonelyowner")
    chat, owner_member = await make_group(session, owner)

    await chat_service.leave_chat(session, chat, owner_member, owner)
    await session.flush()
    assert chat.deleted_at is not None


async def test_invite_link_respects_its_member_limit(session) -> None:
    from app.core.exceptions import NotFound

    owner = await make_user(session, "inviteowner")
    chat, _ = await make_group(session, owner)
    link = await chat_service.create_invite_link(session, chat, owner, member_limit=1)
    await session.flush()

    joiner = await make_user(session, "firstjoiner")
    _, joined = await chat_service.join_by_invite(session, joiner, link.code)
    await session.flush()
    assert joined

    second = await make_user(session, "toolate")
    with pytest.raises(NotFound):
        await chat_service.join_by_invite(session, second, link.code)


async def test_expired_invite_link_is_unusable(session) -> None:
    from datetime import timedelta

    from app.core.exceptions import NotFound
    from app.db.base import utcnow

    owner = await make_user(session, "expiredowner")
    chat, _ = await make_group(session, owner)
    link = await chat_service.create_invite_link(session, chat, owner)
    link.expires_at = utcnow() - timedelta(minutes=1)
    await session.flush()

    with pytest.raises(NotFound):
        await chat_service.join_by_invite(session, await make_user(session, "hopeful"), link.code)


async def test_join_approval_creates_a_pending_request(session) -> None:
    from app.models import ChatMemberRole, JoinRequest

    owner = await make_user(session, "gatekeeper")
    chat, _ = await make_group(session, owner)
    chat.join_requires_approval = True
    link = await chat_service.create_invite_link(session, chat, owner)
    await session.flush()

    applicant = await make_user(session, "applicant")
    _, joined = await chat_service.join_by_invite(session, applicant, link.code)
    await session.flush()
    assert not joined

    request = (
        await session.execute(
            select(JoinRequest).where(
                JoinRequest.chat_id == chat.id, JoinRequest.user_id == applicant.id
            )
        )
    ).scalar_one()
    assert request.state == "pending"

    await chat_service.decide_join_request(session, chat, owner, applicant.id, approve=True)
    await session.flush()

    from app.core.permissions import get_chat_membership

    _, member = await get_chat_membership(session, chat.id, applicant.id)
    assert member.role == ChatMemberRole.MEMBER


async def test_scheduled_message_is_not_in_history_until_due(session) -> None:
    from datetime import timedelta

    from app.core.pagination import make_page_request
    from app.db.base import utcnow

    sender = await make_user(session, "scheduledsender")
    peer = await make_user(session, "scheduledpeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)

    future = await message_service.send_message(
        session,
        chat,
        member,
        sender,
        text="happy birthday",
        scheduled_at=utcnow() + timedelta(days=1),
    )
    await session.flush()
    assert future.state == MessageState.SCHEDULED

    history, _, _ = await message_service.history(
        session, chat, sender, make_page_request(20, None)
    )
    assert future.id not in {m.id for m in history}

    future.scheduled_at = utcnow() - timedelta(seconds=1)
    await session.flush()
    sent = await message_service.publish_due_scheduled(session)
    await session.flush()
    assert sent == 1
    assert future.state == MessageState.SENT


async def test_self_destruct_erases_content_but_keeps_the_sequence(session) -> None:
    """Deleting the row outright would create sequence gaps that clients read as lost messages."""
    from datetime import timedelta

    sender = await make_user(session, "secretsender")
    peer = await make_user(session, "secretpeer")
    chat, member, _ = await make_direct_chat(session, sender, peer)
    chat.self_destruct_seconds = 60
    await session.flush()

    message = await message_service.send_message(
        session, chat, member, sender, text="this will vanish"
    )
    await session.flush()
    assert message.self_destruct_at is not None

    message.self_destruct_at = message.created_at - timedelta(seconds=1)
    await session.flush()

    purged = await message_service.purge_self_destructed(session)
    await session.flush()
    assert purged == 1
    assert message.body == ""
    assert message.state == MessageState.DELETED
    assert await session.get(Message, message.id) is not None  # the row survives


async def test_forum_topic_requires_forum_mode(session) -> None:
    from app.core.exceptions import BadRequest

    owner = await make_user(session, "notforum")
    chat, _ = await make_group(session, owner, is_forum=False)

    with pytest.raises(BadRequest):
        await chat_service.create_topic(session, chat, owner, title="General")


async def test_message_preview_labels_media(session) -> None:
    message = Message(
        chat_id=None, seq=1, kind=MessageKind.VOICE, body=""  # type: ignore[arg-type]
    )
    assert chat_service.preview_for(message) == "Voice message"
    message.body = "with a caption"
    assert chat_service.preview_for(message) == "with a caption"


async def test_channel_creation_reserves_the_username(session) -> None:
    from app.core.exceptions import Conflict

    owner = await make_user(session, "channelowner2")
    await chat_service.create_channel(session, owner, title="First", username="taken_name")
    await session.flush()

    with pytest.raises(Conflict):
        await chat_service.create_channel(session, owner, title="Second", username="TAKEN_NAME")


async def test_channel_username_cannot_shadow_a_user(session) -> None:
    from app.core.exceptions import Conflict

    owner = await make_user(session, "channelowner3")
    await make_user(session, "realperson")

    with pytest.raises(Conflict):
        await chat_service.create_channel(session, owner, title="Fake", username="realperson")


async def test_total_unread_excludes_muted_chats(session) -> None:
    sender = await make_user(session, "loudsender")
    reader = await make_user(session, "peacefulreader")
    chat, sender_member, reader_member = await make_direct_chat(session, sender, reader)

    for index in range(4):
        await message_service.send_message(session, chat, sender_member, sender, text=str(index))
    await session.flush()
    assert await chat_service.total_unread(session, reader.id) == 4

    await chat_service.set_muted(session, reader_member, duration_minutes=None)
    await session.flush()
    assert await chat_service.total_unread(session, reader.id) == 0
