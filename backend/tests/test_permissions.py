"""Visibility, permission and privacy tests.

This is the file that matters most. Every test here is a potential data leak if it fails, and
several assert the *specific* property that the list-level SQL rule and the single-object rule
agree — a divergence between those two is exactly how private content escapes.
"""

from __future__ import annotations

import pytest

from app.core.exceptions import Blocked, NotFound, PermissionDenied, PrivateAccount, SlowMode
from app.core.permissions import (
    get_chat_membership,
    get_own_post,
    get_post_for_viewer,
    require_admin_right,
    require_can_send,
    require_content_access,
)
from app.models import ChatMemberRole, PostVisibility
from app.services import users as user_service
from app.services import visibility
from tests.conftest import make_direct_chat, make_group, make_post, make_user


async def test_public_post_visible_to_everyone(session) -> None:
    author = await make_user(session, "opencreator")
    stranger = await make_user(session, "stranger")
    post = await make_post(session, author)

    assert await visibility.can_view_post(session, stranger, post)
    assert await visibility.can_view_post(session, None, post)  # anonymous


async def test_private_account_posts_hidden_from_non_followers(session) -> None:
    author = await make_user(session, "closedbook", is_private=True)
    stranger = await make_user(session, "outsider")
    post = await make_post(session, author)

    assert not await visibility.can_view_post(session, stranger, post)
    assert not await visibility.can_view_post(session, None, post)
    assert await visibility.can_view_post(session, author, post)  # own content always


async def test_private_account_posts_visible_after_follow_accepted(session) -> None:
    author = await make_user(session, "gated", is_private=True)
    fan = await make_user(session, "patientfan")
    post = await make_post(session, author)

    state, _ = await user_service.follow(session, fan, author)
    assert state == "pending"
    assert not await visibility.can_view_post(session, fan, post)

    from sqlalchemy import select

    from app.models import Follow

    edge = (
        await session.execute(
            select(Follow).where(Follow.follower_id == fan.id, Follow.followee_id == author.id)
        )
    ).scalar_one()
    await user_service.respond_to_request(session, author, edge.id, accept=True)
    await session.flush()

    assert await visibility.can_view_post(session, fan, post)


async def test_followers_only_post_requires_a_follow(session) -> None:
    author = await make_user(session, "selective")
    stranger = await make_user(session, "nobody")
    follower = await make_user(session, "somebody")
    post = await make_post(session, author, visibility="followers")

    await user_service.follow(session, follower, author)
    await session.flush()

    assert await visibility.can_view_post(session, follower, post)
    assert not await visibility.can_view_post(session, stranger, post)


async def test_close_friends_post_requires_membership(session) -> None:
    author = await make_user(session, "intimate")
    friend = await make_user(session, "bestie")
    acquaintance = await make_user(session, "acquaintance")
    post = await make_post(session, author, visibility="close_friends")

    for user in (friend, acquaintance):
        await user_service.follow(session, user, author)
    await user_service.set_close_friends(session, author, [friend.id])
    await session.flush()

    assert await visibility.can_view_post(session, friend, post)
    assert not await visibility.can_view_post(session, acquaintance, post)


async def test_list_and_detail_visibility_rules_agree(session) -> None:
    """The list query and the single-object check must produce identical verdicts.

    They are separate implementations for good performance reasons, which means they can drift —
    and a drift is a leak. This test pins them together.
    """
    from app.models import Post

    author = await make_user(session, "consistency")
    follower = await make_user(session, "follower1")
    stranger = await make_user(session, "stranger1")
    await user_service.follow(session, follower, author)
    await session.flush()

    posts = [
        await make_post(session, author, visibility=level.value)
        for level in (
            PostVisibility.PUBLIC,
            PostVisibility.FOLLOWERS,
            PostVisibility.CLOSE_FRIENDS,
            PostVisibility.PRIVATE,
        )
    ]

    for viewer in (follower, stranger, None):
        viewer_id = viewer.id if viewer else None
        rows = (
            (
                await session.execute(
                    visibility.visible_posts_query(viewer_id).where(
                        Post.id.in_([p.id for p in posts])
                    )
                )
            )
            .scalars()
            .all()
        )
        from_list = {row.id for row in rows}

        for post in posts:
            from_detail = await visibility.can_view_post(session, viewer, post)
            assert (post.id in from_list) == from_detail, (
                f"list/detail mismatch for {post.visibility} as "
                f"{viewer.username if viewer else 'anonymous'}"
            )


async def test_blocking_is_symmetric(session) -> None:
    """If A blocks B, neither may see the other's content.

    A one-way block would leave the blocked party able to keep watching.
    """
    blocker = await make_user(session, "blocker")
    blocked = await make_user(session, "blockee")
    blocker_post = await make_post(session, blocker)
    blocked_post = await make_post(session, blocked)

    await user_service.block(session, blocker, blocked)
    await session.flush()

    assert not await visibility.can_view_post(session, blocked, blocker_post)
    assert not await visibility.can_view_post(session, blocker, blocked_post)


async def test_blocking_severs_both_follow_edges(session) -> None:
    left = await make_user(session, "mutualleft")
    right = await make_user(session, "mutualright")
    await user_service.follow(session, left, right)
    await user_service.follow(session, right, left)
    await session.flush()
    assert right.follower_count == 1
    assert left.follower_count == 1

    await user_service.block(session, left, right)
    await session.flush()

    assert not await visibility.has_active_follow(session, left.id, right.id)
    assert not await visibility.has_active_follow(session, right.id, left.id)
    assert right.follower_count == 0
    assert left.follower_count == 0


async def test_cannot_follow_someone_who_blocked_you(session) -> None:
    blocker = await make_user(session, "wall")
    blocked = await make_user(session, "persistent")
    await user_service.block(session, blocker, blocked)
    await session.flush()

    with pytest.raises(Blocked):
        await user_service.follow(session, blocked, blocker)


async def test_cannot_follow_yourself(session) -> None:
    from app.core.exceptions import BadRequest

    user = await make_user(session, "narcissus")
    with pytest.raises(BadRequest):
        await user_service.follow(session, user, user)


async def test_going_public_auto_accepts_pending_requests(session) -> None:
    author = await make_user(session, "opening", is_private=True)
    fans = [await make_user(session, f"fan{index}") for index in range(3)]
    for fan in fans:
        await user_service.follow(session, fan, author)
    await session.flush()
    assert author.follower_count == 0

    await user_service.update_profile(session, author, {"is_private": False})
    await session.flush()
    assert author.follower_count == 3


async def test_require_content_access_raises_for_private_account(session) -> None:
    author = await make_user(session, "locked", is_private=True)
    stranger = await make_user(session, "curious")

    with pytest.raises(PrivateAccount):
        await require_content_access(session, stranger, author)
    # But the shell is still reachable, which is what makes a follow request possible.
    shell, content = await visibility.can_view_profile(session, stranger, author)
    assert shell and not content


async def test_get_post_for_viewer_hides_existence(session) -> None:
    """A forbidden post must 404, not 403.

    Returning 403 confirms the ID exists, which lets an attacker enumerate private content.
    """
    author = await make_user(session, "secretive", is_private=True)
    stranger = await make_user(session, "prober")
    post = await make_post(session, author)

    with pytest.raises(NotFound):
        await get_post_for_viewer(session, post.id, stranger)


async def test_only_the_author_can_edit_a_post(session) -> None:
    author = await make_user(session, "owner1")
    other = await make_user(session, "meddler")
    post = await make_post(session, author)

    await get_own_post(session, post.id, author)  # fine
    with pytest.raises(PermissionDenied):
        await get_own_post(session, post.id, other)


async def test_staff_can_reach_any_post(session) -> None:
    author = await make_user(session, "author2")
    moderator = await make_user(session, "moderator", is_staff=True)
    post = await make_post(session, author)

    assert await get_own_post(session, post.id, moderator) is not None


# ------------------------------------------------------------------ chats
async def test_non_member_cannot_read_a_chat(session) -> None:
    left = await make_user(session, "chatleft")
    right = await make_user(session, "chatright")
    outsider = await make_user(session, "eavesdropper")
    chat, _, _ = await make_direct_chat(session, left, right)

    await get_chat_membership(session, chat.id, left.id)  # fine
    with pytest.raises(NotFound):
        await get_chat_membership(session, chat.id, outsider.id)


async def test_channel_members_cannot_post_without_admin_rights(session) -> None:
    from app.services.chats import create_channel

    owner = await make_user(session, "channelowner")
    channel = await create_channel(session, owner, title="Broadcast", username="broadcast")
    subscriber = await make_user(session, "subscriber1")

    from app.models import ChatMember

    session.add(ChatMember(chat_id=channel.id, user_id=subscriber.id, role=ChatMemberRole.MEMBER))
    await session.flush()

    _, owner_member = await get_chat_membership(session, channel.id, owner.id)
    await require_can_send(session, channel, owner_member)  # the owner may post

    _, sub_member = await get_chat_membership(session, channel.id, subscriber.id)
    with pytest.raises(PermissionDenied):
        await require_can_send(session, channel, sub_member)


async def test_slow_mode_throttles_a_member_but_not_an_admin(session) -> None:
    from app.db.base import utcnow

    owner = await make_user(session, "slowowner")
    member = await make_user(session, "slowmember")
    chat, owner_member = await make_group(session, owner, member)
    chat.slow_mode_seconds = 60
    await session.flush()

    _, member_row = await get_chat_membership(session, chat.id, member.id)
    member_row.last_message_sent_at = utcnow()
    owner_member.last_message_sent_at = utcnow()
    await session.flush()

    with pytest.raises(SlowMode):
        await require_can_send(session, chat, member_row)
    await require_can_send(session, chat, owner_member)  # admins bypass slow mode


async def test_admin_rights_are_checked_individually(session) -> None:
    owner = await make_user(session, "rightsowner")
    promoted = await make_user(session, "partialadmin")
    chat, _ = await make_group(session, owner, promoted)

    _, member = await get_chat_membership(session, chat.id, promoted.id)
    member.role = ChatMemberRole.ADMIN
    member.admin_rights = {"delete_messages": True, "ban_members": False}
    await session.flush()

    require_admin_right(chat, member, "delete_messages")  # granted
    with pytest.raises(PermissionDenied):
        require_admin_right(chat, member, "ban_members")


async def test_an_admin_cannot_grant_a_right_they_lack(session) -> None:
    """Privilege escalation guard.

    Without this, any admin with ``promote_members`` could mint an admin more powerful than
    themselves and then use it.
    """
    from app.services.chats import update_member

    owner = await make_user(session, "escowner")
    promoter = await make_user(session, "promoter")
    target = await make_user(session, "escalated")
    chat, _ = await make_group(session, owner, promoter, target)

    _, promoter_member = await get_chat_membership(session, chat.id, promoter.id)
    promoter_member.role = ChatMemberRole.ADMIN
    promoter_member.admin_rights = {"promote_members": True, "ban_members": True}
    await session.flush()

    updated = await update_member(
        session,
        chat,
        promoter,
        target.id,
        role="admin",
        admin_rights={"ban_members": True, "delete_messages": True},
    )
    await session.flush()

    assert updated.admin_rights["ban_members"] is True
    # The promoter had no delete_messages right, so it cannot be handed on.
    assert updated.admin_rights["delete_messages"] is False


async def test_message_requests_setting_blocks_unsolicited_dms(session) -> None:
    recipient = await make_user(session, "quietperson")
    recipient.allow_message_requests = False
    sender = await make_user(session, "cold_caller")
    await session.flush()

    allowed, reason = await visibility.can_message(session, sender, recipient)
    assert not allowed
    assert reason == "message_requests_disabled"

    # Following the sender opens the door.
    await user_service.follow(session, recipient, sender)
    await session.flush()
    allowed, reason = await visibility.can_message(session, sender, recipient)
    assert allowed
    assert reason == "followed_by_recipient"


async def test_blocked_user_cannot_open_a_dm(session) -> None:
    blocker = await make_user(session, "dmblocker")
    blocked = await make_user(session, "dmblocked")
    await user_service.block(session, blocker, blocked)
    await session.flush()

    allowed, reason = await visibility.can_message(session, blocked, blocker)
    assert not allowed
    assert reason == "blocked"


async def test_muting_removes_posts_from_the_feed_query(session) -> None:
    from app.models import MuteScope, Post

    viewer = await make_user(session, "muter")
    noisy = await make_user(session, "noisyfriend")
    await user_service.follow(session, viewer, noisy)
    post = await make_post(session, noisy)
    await session.flush()

    unmuted = (
        (
            await session.execute(
                visibility.visible_posts_query(viewer.id, include_muted=False).where(
                    Post.id == post.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(unmuted) == 1

    await user_service.mute(session, viewer, noisy.id, MuteScope.POSTS)
    await session.flush()

    muted = (
        (
            await session.execute(
                visibility.visible_posts_query(viewer.id, include_muted=False).where(
                    Post.id == post.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert muted == []
    # Muting hides from the feed; it does not revoke access to the post itself.
    assert await visibility.can_view_post(session, viewer, post)
