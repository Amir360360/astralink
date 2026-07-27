"""User profile and social-graph endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.core.exceptions import PermissionDenied
from app.core.pagination import encode_cursor
from app.core.permissions import (
    get_user_by_username_or_404,
    get_user_or_404,
    require_content_access,
    require_profile_access,
)
from app.core.rate_limit import limit_write
from app.deps import CurrentUser, OptionalUser, Pagination, SessionDep, VerifiedUser
from app.models import (
    Block,
    CloseFriend,
    Follow,
    FollowState,
    Media,
    MediaState,
    Mute,
    MuteScope,
    Post,
    PostKind,
    PostMention,
    PostState,
    User,
)
from app.schemas.common import CursorPage, OkResponse, UserBrief
from app.schemas.content import PostOut
from app.schemas.user import (
    AccountDeletionResponse,
    BlockedUserOut,
    CloseFriendsRequest,
    FollowRequestOut,
    FollowResponse,
    MuteRequest,
    SetAvatarRequest,
    SuggestedUser,
    UpdateProfileRequest,
    UserPrivate,
    UserPublic,
)
from app.services import cache, presence, serializers, visibility
from app.services import users as user_service
from app.services.posts import post_query_with_relations

router = APIRouter(tags=["users"])


async def _public_profile(
    session: SessionDep, viewer: User | None, target: User, *, content_visible: bool
) -> UserPublic:
    brief = await serializers.user_brief(session, target)
    cover_url = None
    if target.cover_media_id:
        media = await session.get(Media, target.cover_media_id)
        if media is not None and media.state == MediaState.READY:
            from app.services import storage

            cover_url = storage.public_url(media.object_key)

    online, last_seen = await presence.visible_presence(session, viewer, target)
    context = await serializers.build_viewer_context(session, viewer, author_ids=[target.id])
    viewer_state = context.state_for_user(target.id)
    viewer_state.can_view_content = content_visible

    return UserPublic(
        **brief.model_dump(),
        bio=target.bio,
        pronouns=target.pronouns,
        links=target.links,
        location=target.location,
        cover_url=cover_url,
        accent_hue=target.accent_hue,
        follower_count=target.follower_count,
        following_count=target.following_count,
        post_count=target.post_count,
        created_at=target.created_at,
        last_seen_at=last_seen,
        is_online=online,
        viewer=viewer_state,
    )


@router.get("/users/me", response_model=UserPrivate, summary="Your own profile")
async def get_me(session: SessionDep, user: CurrentUser) -> UserPrivate:
    public = await _public_profile(session, user, user, content_visible=True)
    return UserPrivate(
        **public.model_dump(),
        email=user.email,
        phone=user.phone,
        locale=user.locale,
        timezone=user.timezone,
        theme=user.theme,
        status=str(user.status),
        is_staff=user.is_staff,
        totp_enabled=user.totp_enabled,
        presence_privacy=str(user.presence_privacy),
        read_receipts_enabled=user.read_receipts_enabled,
        allow_message_requests=user.allow_message_requests,
        hide_like_counts=user.hide_like_counts,
        comment_keyword_filters=user.comment_keyword_filters,
        unread_notification_count=user.unread_notification_count,
        email_verified_at=user.email_verified_at,
        deletion_scheduled_at=user.deletion_scheduled_at,
    )


@router.patch("/users/me", response_model=UserPrivate, summary="Update your profile")
async def update_me(
    payload: UpdateProfileRequest,
    session: SessionDep,
    user: CurrentUser,
    _: Annotated[None, Depends(limit_write)],
) -> UserPrivate:
    await user_service.update_profile(
        session, user, payload.model_dump(exclude_unset=True, exclude_none=False)
    )
    await session.commit()

    from app.workers.tasks import index_user

    index_user.delay(str(user.id))
    return await get_me(session, user)


@router.put("/users/me/avatar", response_model=UserPrivate, summary="Set your avatar")
async def set_avatar(
    payload: SetAvatarRequest, session: SessionDep, user: CurrentUser
) -> UserPrivate:
    from app.core.permissions import get_own_media
    from app.services.media_pipeline import require_ready

    media = await get_own_media(session, payload.media_id, user)
    require_ready(media)
    user.avatar_media_id = media.id
    await cache.invalidate_user(user.id, user.username)
    await session.commit()
    return await get_me(session, user)


@router.put("/users/me/cover", response_model=UserPrivate, summary="Set your cover image")
async def set_cover(
    payload: SetAvatarRequest, session: SessionDep, user: CurrentUser
) -> UserPrivate:
    from app.core.permissions import get_own_media
    from app.services.media_pipeline import require_ready

    media = await get_own_media(session, payload.media_id, user)
    require_ready(media)
    user.cover_media_id = media.id
    await cache.invalidate_user(user.id, user.username)
    await session.commit()
    return await get_me(session, user)


@router.post("/users/me/deactivate", response_model=OkResponse, summary="Temporarily deactivate")
async def deactivate(session: SessionDep, user: CurrentUser) -> OkResponse:
    await user_service.deactivate(session, user)
    await session.commit()
    return OkResponse(message="Account deactivated — sign in again to restore it")


@router.post(
    "/users/me/delete",
    response_model=AccountDeletionResponse,
    summary="Schedule account deletion",
)
async def delete_account(session: SessionDep, user: CurrentUser) -> AccountDeletionResponse:
    from app.config import settings

    await user_service.schedule_deletion(session, user)
    await session.commit()
    return AccountDeletionResponse(
        scheduled_at=user.deletion_scheduled_at,  # type: ignore[arg-type]
        grace_days=settings.ACCOUNT_DELETION_GRACE_DAYS,
        message=(
            f"Your account will be deleted in {settings.ACCOUNT_DELETION_GRACE_DAYS} days. "
            "Sign in before then to cancel."
        ),
    )


@router.post("/users/me/export", response_model=OkResponse, summary="Request a data export")
async def request_export(session: SessionDep, user: VerifiedUser) -> OkResponse:
    from app.models import DataExport

    export = DataExport(user_id=user.id, state="pending")
    session.add(export)
    await session.commit()

    from app.workers.tasks import build_data_export

    build_data_export.delay(str(export.id))
    return OkResponse(message="Your export is being prepared — we'll email you a link")


@router.get("/users/{username}", response_model=UserPublic, summary="View a profile")
async def get_profile(
    username: str, session: SessionDep, viewer: OptionalUser = None
) -> UserPublic:
    target = await get_user_by_username_or_404(session, username)
    content_visible = await require_profile_access(session, viewer, target)

    if viewer is not None and viewer.id != target.id:
        from app.services import affinity

        await affinity.record(session, viewer.id, target.id, signal="profile_visit")
        await session.commit()

    return await _public_profile(session, viewer, target, content_visible=content_visible)


async def _profile_posts(
    session: SessionDep,
    viewer: User | None,
    username: str,
    page: Pagination,
    *,
    kinds: list[PostKind] | None = None,
) -> CursorPage[PostOut]:
    target = await get_user_by_username_or_404(session, username)
    await require_content_access(session, viewer, target)

    query = (
        post_query_with_relations()
        .where(
            Post.author_id == target.id,
            Post.deleted_at.is_(None),
            Post.state == PostState.PUBLISHED,
        )
        .order_by(Post.is_pinned.desc(), Post.created_at.desc(), Post.id.desc())
        .limit(page.fetch_limit)
    )
    if kinds:
        query = query.where(Post.kind.in_(kinds))

    cursor_time = page.cursor_value("c")
    if cursor_time:
        from app.core.pagination import parse_cursor_datetime

        query = query.where(Post.created_at < parse_cursor_datetime(cursor_time))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    items = await serializers.posts_out(session, visible, viewer)
    return CursorPage[PostOut](
        items=items,
        next_cursor=encode_cursor({"c": visible[-1].created_at}) if has_more and visible else None,
        has_more=has_more,
    )


@router.get(
    "/users/{username}/posts",
    response_model=CursorPage[PostOut],
    summary="A user's profile grid",
)
async def profile_posts(
    username: str, session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[PostOut]:
    return await _profile_posts(session, viewer, username, page)


@router.get("/users/{username}/reels", response_model=CursorPage[PostOut], summary="A user's reels")
async def profile_reels(
    username: str, session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[PostOut]:
    return await _profile_posts(session, viewer, username, page, kinds=[PostKind.REEL])


@router.get(
    "/users/{username}/tagged",
    response_model=CursorPage[PostOut],
    summary="Posts a user is tagged in",
)
async def profile_tagged(
    username: str, session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[PostOut]:
    target = await get_user_by_username_or_404(session, username)
    await require_content_access(session, viewer, target)

    tagged = select(PostMention.post_id).where(PostMention.user_id == target.id)
    visible = select(visibility.visible_posts_query(viewer.id if viewer else None).subquery().c.id)
    query = (
        post_query_with_relations()
        .where(Post.id.in_(tagged), Post.id.in_(visible))
        .order_by(Post.created_at.desc(), Post.id.desc())
        .limit(page.fetch_limit)
    )
    cursor_time = page.cursor_value("c")
    if cursor_time:
        from app.core.pagination import parse_cursor_datetime

        query = query.where(Post.created_at < parse_cursor_datetime(cursor_time))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    trimmed = rows[: page.limit]
    return CursorPage[PostOut](
        items=await serializers.posts_out(session, trimmed, viewer),
        next_cursor=encode_cursor({"c": trimmed[-1].created_at}) if has_more and trimmed else None,
        has_more=has_more,
    )


# --------------------------------------------------------------------- follow graph
@router.post(
    "/follows/{user_id}",
    response_model=FollowResponse,
    summary="Follow a user (or request to, if private)",
)
async def follow_user(
    user_id: uuid.UUID,
    session: SessionDep,
    actor: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> FollowResponse:
    target = await get_user_or_404(session, user_id)
    state, follower_count = await user_service.follow(session, actor, target)

    if state == str(FollowState.ACTIVE):
        from app.services import fanout

        await fanout.backfill_timeline(session, actor, target.id)

    await session.commit()
    context = await serializers.build_viewer_context(session, actor, author_ids=[target.id])
    return FollowResponse(
        state=state, follower_count=follower_count, viewer=context.state_for_user(target.id)
    )


@router.delete("/follows/{user_id}", response_model=FollowResponse, summary="Unfollow a user")
async def unfollow_user(
    user_id: uuid.UUID, session: SessionDep, actor: CurrentUser
) -> FollowResponse:
    target = await get_user_or_404(session, user_id)
    follower_count = await user_service.unfollow(session, actor, target)
    await session.commit()
    context = await serializers.build_viewer_context(session, actor, author_ids=[target.id])
    return FollowResponse(
        state="none", follower_count=follower_count, viewer=context.state_for_user(target.id)
    )


async def _follow_list(
    session: SessionDep,
    viewer: User | None,
    target: User,
    page: Pagination,
    *,
    direction: str,
) -> CursorPage[UserBrief]:
    await require_content_access(session, viewer, target)

    if direction == "followers":
        subject_column, join_column = Follow.followee_id, Follow.follower_id
    else:
        subject_column, join_column = Follow.follower_id, Follow.followee_id

    query = (
        select(User, Follow.created_at)
        .join(Follow, join_column == User.id)
        .where(
            subject_column == target.id,
            Follow.state == FollowState.ACTIVE,
            User.deleted_at.is_(None),
        )
        .order_by(Follow.created_at.desc(), User.id.desc())
        .limit(page.fetch_limit)
    )
    if viewer is not None:
        query = query.where(~visibility.blocked_either_way(viewer.id, User.id))

    cursor_time = page.cursor_value("c")
    if cursor_time:
        from app.core.pagination import parse_cursor_datetime

        query = query.where(Follow.created_at < parse_cursor_datetime(cursor_time))

    rows = list((await session.execute(query)).all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    briefs = await serializers.user_briefs(session, [user for user, _ in visible])
    return CursorPage[UserBrief](
        items=[briefs[user.id] for user, _ in visible],
        next_cursor=encode_cursor({"c": visible[-1][1]}) if has_more and visible else None,
        has_more=has_more,
    )


@router.get(
    "/follows/{user_id}/followers", response_model=CursorPage[UserBrief], summary="Followers"
)
async def followers(
    user_id: uuid.UUID, session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[UserBrief]:
    target = await get_user_or_404(session, user_id)
    return await _follow_list(session, viewer, target, page, direction="followers")


@router.get(
    "/follows/{user_id}/following", response_model=CursorPage[UserBrief], summary="Following"
)
async def following(
    user_id: uuid.UUID, session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[UserBrief]:
    target = await get_user_or_404(session, user_id)
    return await _follow_list(session, viewer, target, page, direction="following")


@router.get(
    "/follows/requests",
    response_model=list[FollowRequestOut],
    summary="Incoming follow requests",
)
async def follow_requests(session: SessionDep, user: CurrentUser) -> list[FollowRequestOut]:
    result = await session.execute(
        select(Follow, User)
        .join(User, User.id == Follow.follower_id)
        .where(
            Follow.followee_id == user.id,
            Follow.state == FollowState.PENDING,
            User.deleted_at.is_(None),
        )
        .order_by(Follow.created_at.desc())
        .limit(100)
    )
    rows = list(result.all())
    briefs = await serializers.user_briefs(session, [follower for _, follower in rows])
    return [
        FollowRequestOut(id=edge.id, user=briefs[follower.id], created_at=edge.created_at)
        for edge, follower in rows
    ]


@router.post(
    "/follows/requests/{request_id}/accept",
    response_model=OkResponse,
    summary="Accept a follow request",
)
async def accept_request(
    request_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> OkResponse:
    await user_service.respond_to_request(session, user, request_id, accept=True)
    await session.commit()
    return OkResponse(message="Follow request accepted")


@router.post(
    "/follows/requests/{request_id}/reject",
    response_model=OkResponse,
    summary="Reject a follow request",
)
async def reject_request(
    request_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> OkResponse:
    await user_service.respond_to_request(session, user, request_id, accept=False)
    await session.commit()
    return OkResponse(message="Follow request rejected")


@router.delete(
    "/follows/followers/{user_id}", response_model=OkResponse, summary="Remove a follower"
)
async def remove_follower(user_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    await user_service.remove_follower(session, user, user_id)
    await session.commit()
    return OkResponse(message="Follower removed")


@router.get(
    "/follows/mutuals/{user_id}", response_model=list[UserBrief], summary="Mutual followers"
)
async def mutuals(user_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> list[UserBrief]:
    users = await user_service.mutual_followers(session, user.id, user_id)
    briefs = await serializers.user_briefs(session, users)
    return [briefs[u.id] for u in users]


@router.get(
    "/explore/suggested-users",
    response_model=list[SuggestedUser],
    summary="Suggested accounts to follow",
)
async def suggested(
    session: SessionDep,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=30)] = 10,
) -> list[SuggestedUser]:
    from app.services import explore

    return await explore.suggested_users(session, user, limit=limit)


# --------------------------------------------------------------------- block / mute
@router.post("/users/{user_id}/block", response_model=OkResponse, summary="Block a user")
async def block_user(user_id: uuid.UUID, session: SessionDep, actor: CurrentUser) -> OkResponse:
    target = await get_user_or_404(session, user_id)
    await user_service.block(session, actor, target)
    await session.commit()
    return OkResponse(message=f"You blocked @{target.username}")


@router.delete("/users/{user_id}/block", response_model=OkResponse, summary="Unblock a user")
async def unblock_user(user_id: uuid.UUID, session: SessionDep, actor: CurrentUser) -> OkResponse:
    await user_service.unblock(session, actor, user_id)
    await session.commit()
    return OkResponse(message="User unblocked")


@router.post("/users/{user_id}/mute", response_model=OkResponse, summary="Mute a user")
async def mute_user(
    user_id: uuid.UUID, payload: MuteRequest, session: SessionDep, actor: CurrentUser
) -> OkResponse:
    await user_service.mute(session, actor, user_id, MuteScope(payload.scope))
    await session.commit()
    return OkResponse(message="Muted")


@router.delete("/users/{user_id}/mute", response_model=OkResponse, summary="Unmute a user")
async def unmute_user(user_id: uuid.UUID, session: SessionDep, actor: CurrentUser) -> OkResponse:
    await user_service.unmute(session, actor, user_id)
    await session.commit()
    return OkResponse(message="Unmuted")


@router.post(
    "/users/{user_id}/restrict",
    response_model=OkResponse,
    summary="Restrict a user's comments",
)
async def restrict_user(user_id: uuid.UUID, session: SessionDep, actor: CurrentUser) -> OkResponse:
    await user_service.restrict(session, actor, user_id)
    await session.commit()
    return OkResponse(message="User restricted — their comments now need your approval")


@router.delete(
    "/users/{user_id}/restrict", response_model=OkResponse, summary="Remove a restriction"
)
async def unrestrict_user(
    user_id: uuid.UUID, session: SessionDep, actor: CurrentUser
) -> OkResponse:
    await user_service.unrestrict(session, actor, user_id)
    await session.commit()
    return OkResponse(message="Restriction removed")


@router.get(
    "/users/me/blocked", response_model=list[BlockedUserOut], summary="Accounts you've blocked"
)
async def blocked_list(session: SessionDep, user: CurrentUser) -> list[BlockedUserOut]:
    result = await session.execute(
        select(User, Block.created_at)
        .join(Block, Block.blocked_id == User.id)
        .where(Block.blocker_id == user.id)
        .order_by(Block.created_at.desc())
        .limit(500)
    )
    rows = list(result.all())
    briefs = await serializers.user_briefs(session, [u for u, _ in rows])
    return [BlockedUserOut(user=briefs[u.id], created_at=created_at) for u, created_at in rows]


@router.get("/users/me/muted", response_model=list[BlockedUserOut], summary="Accounts you've muted")
async def muted_list(session: SessionDep, user: CurrentUser) -> list[BlockedUserOut]:
    result = await session.execute(
        select(User, Mute.created_at)
        .join(Mute, Mute.muted_id == User.id)
        .where(Mute.user_id == user.id)
        .order_by(Mute.created_at.desc())
        .limit(500)
    )
    rows = list(result.all())
    briefs = await serializers.user_briefs(session, [u for u, _ in rows])
    return [BlockedUserOut(user=briefs[u.id], created_at=created_at) for u, created_at in rows]


@router.get("/users/me/close-friends", response_model=list[UserBrief], summary="Your close friends")
async def close_friends(session: SessionDep, user: CurrentUser) -> list[UserBrief]:
    result = await session.execute(
        select(User)
        .join(CloseFriend, CloseFriend.friend_id == User.id)
        .where(CloseFriend.user_id == user.id, User.deleted_at.is_(None))
        .order_by(User.display_name)
    )
    users = list(result.scalars().all())
    briefs = await serializers.user_briefs(session, users)
    return [briefs[u.id] for u in users]


@router.put(
    "/users/me/close-friends",
    response_model=OkResponse,
    summary="Replace your close-friends list",
)
async def set_close_friends(
    payload: CloseFriendsRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    count = await user_service.set_close_friends(session, user, payload.user_ids)
    await session.commit()
    return OkResponse(message=f"{count} close friend(s) saved")


@router.post(
    "/users/{user_id}/reconcile",
    response_model=OkResponse,
    summary="Recompute a user's counters (self or staff)",
)
async def reconcile(user_id: uuid.UUID, session: SessionDep, actor: CurrentUser) -> OkResponse:
    if actor.id != user_id and not actor.is_staff:
        raise PermissionDenied("You may only reconcile your own counters")
    counters = await user_service.reconcile_counters(session, user_id)
    await session.commit()
    return OkResponse(message=f"Counters reconciled: {counters}")
