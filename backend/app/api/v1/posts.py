"""Posts, comments, likes, saves and reels endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select

from app.core.exceptions import NotFound, PermissionDenied
from app.core.pagination import encode_cursor, parse_cursor_datetime
from app.core.permissions import (
    get_comment_for_actor,
    get_own_post,
    get_post_for_viewer,
)
from app.core.rate_limit import limit_write
from app.deps import CurrentUser, OptionalUser, Pagination, SessionDep, VerifiedUser
from app.models import (
    Collection,
    Comment,
    CommentState,
    Like,
    LikeTarget,
    Post,
    PostEdit,
    PostKind,
    PostState,
    PostVisibility,
    Save,
    User,
)
from app.schemas.common import CursorPage, OkResponse, UserBrief
from app.schemas.content import (
    CollectionOut,
    CommentOut,
    CreateCollectionRequest,
    CreateCommentRequest,
    CreatePostRequest,
    LikeResponse,
    PostEditOut,
    PostOut,
    SaveRequest,
    ShareRequest,
    UpdateCommentRequest,
    UpdatePostRequest,
)
from app.services import engagement, serializers
from app.services import posts as post_service
from app.services.posts import post_query_with_relations

router = APIRouter(tags=["posts"])


@router.post(
    "/posts",
    response_model=PostOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a post, carousel, video or reel",
)
async def create_post(
    payload: CreatePostRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> PostOut:
    post = await post_service.create_post(
        session,
        user,
        kind=PostKind(payload.kind),
        media=[item.model_dump() for item in payload.media],
        caption=payload.caption,
        caption_entities=[entity.model_dump() for entity in payload.caption_entities],
        visibility=PostVisibility(payload.visibility),
        location=payload.location.model_dump() if payload.location else None,
        collaborator_ids=payload.collaborator_ids,
        comments_enabled=payload.comments_enabled,
        hide_like_count=payload.hide_like_count,
        scheduled_at=payload.scheduled_at,
        audio_track_id=payload.audio_track_id,
        remix_of_id=payload.remix_of_id,
        allows_remix=payload.allows_remix,
        is_sensitive=payload.is_sensitive,
    )
    await session.commit()

    if post.state == PostState.PUBLISHED:
        from app.workers.tasks import fanout_post_task, index_post

        fanout_post_task.delay(str(post.id))
        index_post.delay(str(post.id))

    # Re-read with relations loaded so the response carries media, hashtags and author.
    result = await session.execute(post_query_with_relations().where(Post.id == post.id))
    fresh = result.scalars().one()
    items = await serializers.posts_out(session, [fresh], user)
    return items[0]


@router.get("/posts/{post_id}", response_model=PostOut, summary="Post detail")
async def get_post(post_id: uuid.UUID, session: SessionDep, viewer: OptionalUser = None) -> PostOut:
    await get_post_for_viewer(session, post_id, viewer)
    result = await session.execute(post_query_with_relations().where(Post.id == post_id))
    post = result.scalars().one()
    items = await serializers.posts_out(session, [post], viewer)
    return items[0]


@router.patch("/posts/{post_id}", response_model=PostOut, summary="Edit a post")
async def update_post(
    post_id: uuid.UUID,
    payload: UpdatePostRequest,
    session: SessionDep,
    user: CurrentUser,
) -> PostOut:
    post = await get_own_post(session, post_id, user)
    changes = payload.model_dump(exclude_unset=True)
    if payload.caption_entities is not None:
        changes["caption_entities"] = [e.model_dump() for e in payload.caption_entities]
    if payload.location is not None:
        changes["location"] = payload.location.model_dump()

    await post_service.update_post(session, post, user, changes)
    await session.commit()

    from app.workers.tasks import index_post

    index_post.delay(str(post.id))
    result = await session.execute(post_query_with_relations().where(Post.id == post_id))
    items = await serializers.posts_out(session, [result.scalars().one()], user)
    return items[0]


@router.delete("/posts/{post_id}", response_model=OkResponse, summary="Delete a post")
async def delete_post(post_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    post = await get_own_post(session, post_id, user)
    await post_service.delete_post(session, post, user)
    await session.commit()

    from app.workers.tasks import deindex_post

    deindex_post.delay(str(post_id))
    return OkResponse(message="Post deleted")


@router.get(
    "/posts/{post_id}/edit-history",
    response_model=list[PostEditOut],
    summary="Previous caption versions",
)
async def edit_history(
    post_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> list[PostEditOut]:
    await get_own_post(session, post_id, user)
    result = await session.execute(
        select(PostEdit)
        .where(PostEdit.post_id == post_id)
        .order_by(PostEdit.created_at.desc())
        .limit(50)
    )
    return [PostEditOut.model_validate(edit) for edit in result.scalars().all()]


@router.post("/posts/{post_id}/archive", response_model=OkResponse, summary="Archive a post")
async def archive_post(post_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    post = await get_own_post(session, post_id, user)
    await post_service.set_archived(session, post, archived=True)
    await session.commit()
    return OkResponse(message="Post archived")


@router.post(
    "/posts/{post_id}/unarchive", response_model=OkResponse, summary="Restore an archived post"
)
async def unarchive_post(post_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    post = await get_own_post(session, post_id, user)
    await post_service.set_archived(session, post, archived=False)
    await session.commit()
    return OkResponse(message="Post restored")


@router.post("/posts/{post_id}/pin", response_model=OkResponse, summary="Pin to your profile")
async def pin_post(post_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    post = await get_own_post(session, post_id, user)
    await post_service.set_pinned(session, post, user, pinned=True)
    await session.commit()
    return OkResponse(message="Post pinned")


@router.delete("/posts/{post_id}/pin", response_model=OkResponse, summary="Unpin a post")
async def unpin_post(post_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    post = await get_own_post(session, post_id, user)
    await post_service.set_pinned(session, post, user, pinned=False)
    await session.commit()
    return OkResponse(message="Post unpinned")


@router.post(
    "/posts/{post_id}/view", response_model=OkResponse, summary="Register a view (deduplicated)"
)
async def register_view(
    post_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUser,
    source: Annotated[
        str, Query(pattern=r"^(feed|explore|profile|reels|hashtag|direct)$")
    ] = "feed",
) -> OkResponse:
    post = await get_post_for_viewer(session, post_id, user)
    unique = await post_service.register_view(session, post, user, source=source)
    await session.commit()
    return OkResponse(message=f"{unique} unique view(s)")


@router.get(
    "/posts/{post_id}/likes", response_model=CursorPage[UserBrief], summary="Who liked a post"
)
async def post_likes(
    post_id: uuid.UUID, session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[UserBrief]:
    await get_post_for_viewer(session, post_id, viewer)
    query = (
        select(User, Like.created_at)
        .join(Like, Like.user_id == User.id)
        .where(
            Like.target_type == LikeTarget.POST,
            Like.target_id == post_id,
            User.deleted_at.is_(None),
        )
        .order_by(Like.created_at.desc())
        .limit(page.fetch_limit)
    )
    cursor_time = page.cursor_value("c")
    if cursor_time:
        query = query.where(Like.created_at < parse_cursor_datetime(cursor_time))

    rows = list((await session.execute(query)).all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    briefs = await serializers.user_briefs(session, [u for u, _ in visible])
    return CursorPage[UserBrief](
        items=[briefs[u.id] for u, _ in visible],
        next_cursor=encode_cursor({"c": visible[-1][1]}) if has_more and visible else None,
        has_more=has_more,
    )


@router.get("/posts/{post_id}/insights", summary="Post insights (author only)")
async def post_insights(post_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> dict:
    post = await get_own_post(session, post_id, user)
    from app.services import insights

    return await insights.post_insights(session, post)


# --------------------------------------------------------------------- reels
@router.get("/reels", response_model=CursorPage[PostOut], summary="The reels feed")
async def reels_feed(
    session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[PostOut]:
    from app.services import feed_ranker

    rows, cursor, has_more = await feed_ranker.build_reels_feed(session, viewer, page)
    return CursorPage[PostOut](
        items=await serializers.posts_out(session, rows, viewer),
        next_cursor=cursor,
        has_more=has_more,
    )


@router.post(
    "/reels/{post_id}/remix",
    response_model=PostOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a remix of a reel",
)
async def remix_reel(
    post_id: uuid.UUID,
    payload: CreatePostRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> PostOut:
    source = await get_post_for_viewer(session, post_id, user)
    if source.kind != PostKind.REEL:
        raise NotFound("Reel not found")
    if not source.allows_remix:
        raise PermissionDenied("The creator has turned off remixes for this reel")

    payload_data = payload.model_copy(update={"kind": "reel", "remix_of_id": source.id})
    return await create_post(payload_data, session, user, None)  # type: ignore[arg-type]


@router.get(
    "/reels/audio/{audio_id}",
    response_model=CursorPage[PostOut],
    summary="Reels using an audio track",
)
async def reels_by_audio(
    audio_id: uuid.UUID, session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[PostOut]:
    from app.services import visibility

    visible = select(visibility.visible_posts_query(viewer.id if viewer else None).subquery().c.id)
    query = (
        post_query_with_relations()
        .where(Post.audio_track_id == audio_id, Post.id.in_(visible))
        .order_by(Post.engagement_score.desc(), Post.id.desc())
        .limit(page.fetch_limit)
    )
    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible_rows = rows[: page.limit]
    return CursorPage[PostOut](
        items=await serializers.posts_out(session, visible_rows, viewer),
        next_cursor=(
            encode_cursor({"s": visible_rows[-1].engagement_score, "i": str(visible_rows[-1].id)})
            if has_more and visible_rows
            else None
        ),
        has_more=has_more,
    )


# --------------------------------------------------------------------- likes
@router.post(
    "/likes/{target_type}/{target_id}",
    response_model=LikeResponse,
    summary="Like something (idempotent)",
)
async def like(
    target_type: str,
    target_id: uuid.UUID,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> LikeResponse:
    liked, count = await engagement.toggle_like(
        session, user, target_type=LikeTarget(target_type), target_id=target_id, liked=True
    )
    await session.commit()
    return LikeResponse(liked=liked, like_count=count)


@router.delete(
    "/likes/{target_type}/{target_id}", response_model=LikeResponse, summary="Remove a like"
)
async def unlike(
    target_type: str, target_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> LikeResponse:
    _, count = await engagement.toggle_like(
        session, user, target_type=LikeTarget(target_type), target_id=target_id, liked=False
    )
    await session.commit()
    return LikeResponse(liked=False, like_count=count)


# --------------------------------------------------------------------- comments
@router.get(
    "/posts/{post_id}/comments",
    response_model=CursorPage[CommentOut],
    summary="Comments with inline reply previews",
)
async def list_comments(
    post_id: uuid.UUID, session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[CommentOut]:
    post = await get_post_for_viewer(session, post_id, viewer)

    # Restricted comments are visible only to their author and the post owner.
    visible_states = [CommentState.VISIBLE]
    query = (
        select(Comment)
        .where(
            Comment.post_id == post.id,
            Comment.parent_id.is_(None),
            Comment.deleted_at.is_(None),
        )
        .order_by(Comment.is_pinned.desc(), Comment.created_at.desc(), Comment.id.desc())
        .limit(page.fetch_limit)
    )
    if viewer is not None and (viewer.id == post.author_id or viewer.is_staff):
        visible_states.append(CommentState.PENDING)
        query = query.where(Comment.state.in_(visible_states))
    elif viewer is not None:
        from sqlalchemy import or_

        query = query.where(or_(Comment.state.in_(visible_states), Comment.author_id == viewer.id))
    else:
        query = query.where(Comment.state.in_(visible_states))

    cursor_time = page.cursor_value("c")
    if cursor_time:
        query = query.where(Comment.created_at < parse_cursor_datetime(cursor_time))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]

    replies = await engagement.load_reply_previews(session, [c.id for c in visible])
    items = await serializers.comments_out(session, visible, viewer, replies_by_parent=replies)
    return CursorPage[CommentOut](
        items=items,
        next_cursor=encode_cursor({"c": visible[-1].created_at}) if has_more and visible else None,
        has_more=has_more,
    )


@router.post(
    "/posts/{post_id}/comments",
    response_model=CommentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Comment on a post",
)
async def create_comment(
    post_id: uuid.UUID,
    payload: CreateCommentRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> CommentOut:
    post = await get_post_for_viewer(session, post_id, user)
    comment = await engagement.create_comment(
        session,
        user,
        post,
        body=payload.body,
        entities=[entity.model_dump() for entity in payload.entities],
        parent_id=payload.parent_id,
    )
    await session.commit()

    from app.workers.tasks import score_comment_for_spam

    score_comment_for_spam.delay(str(comment.id))
    items = await serializers.comments_out(session, [comment], user)
    return items[0]


@router.get(
    "/comments/{comment_id}/replies",
    response_model=CursorPage[CommentOut],
    summary="Replies to a comment",
)
async def comment_replies(
    comment_id: uuid.UUID, session: SessionDep, page: Pagination, viewer: OptionalUser = None
) -> CursorPage[CommentOut]:
    parent = await session.get(Comment, comment_id)
    if parent is None or parent.deleted_at is not None:
        raise NotFound("Comment not found")
    await get_post_for_viewer(session, parent.post_id, viewer)

    query = (
        select(Comment)
        .where(
            Comment.parent_id == comment_id,
            Comment.deleted_at.is_(None),
            Comment.state == CommentState.VISIBLE,
        )
        .order_by(Comment.created_at.asc())
        .limit(page.fetch_limit)
    )
    cursor_time = page.cursor_value("c")
    if cursor_time:
        query = query.where(Comment.created_at > parse_cursor_datetime(cursor_time))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    return CursorPage[CommentOut](
        items=await serializers.comments_out(session, visible, viewer),
        next_cursor=encode_cursor({"c": visible[-1].created_at}) if has_more and visible else None,
        has_more=has_more,
    )


@router.patch("/comments/{comment_id}", response_model=CommentOut, summary="Edit your comment")
async def update_comment(
    comment_id: uuid.UUID,
    payload: UpdateCommentRequest,
    session: SessionDep,
    user: CurrentUser,
) -> CommentOut:
    comment = await get_comment_for_actor(session, comment_id, user, require_write=True)
    await engagement.update_comment(
        session,
        comment,
        user,
        body=payload.body,
        entities=[entity.model_dump() for entity in payload.entities],
    )
    await session.commit()
    items = await serializers.comments_out(session, [comment], user)
    return items[0]


@router.delete("/comments/{comment_id}", response_model=OkResponse, summary="Delete a comment")
async def delete_comment(
    comment_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> OkResponse:
    comment = await get_comment_for_actor(session, comment_id, user, require_write=True)
    post = await session.get(Post, comment.post_id)
    await engagement.delete_comment(session, comment, post)  # type: ignore[arg-type]
    await session.commit()
    return OkResponse(message="Comment deleted")


@router.post(
    "/comments/{comment_id}/approve",
    response_model=CommentOut,
    summary="Approve a restricted comment",
)
async def approve_comment(
    comment_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> CommentOut:
    comment = await session.get(Comment, comment_id)
    if comment is None or comment.deleted_at is not None:
        raise NotFound("Comment not found")
    post = await get_own_post(session, comment.post_id, user)
    await engagement.approve_comment(session, comment, post)
    await session.commit()
    items = await serializers.comments_out(session, [comment], user)
    return items[0]


@router.post(
    "/posts/{post_id}/comments/disable",
    response_model=OkResponse,
    summary="Turn comments on or off",
)
async def toggle_comments(
    post_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUser,
    enabled: Annotated[bool, Query()] = False,
) -> OkResponse:
    post = await get_own_post(session, post_id, user)
    post.comments_enabled = enabled
    await session.commit()
    return OkResponse(message="Comments enabled" if enabled else "Comments disabled")


# --------------------------------------------------------------------- saves
@router.get(
    "/saves/collections", response_model=list[CollectionOut], summary="Your saved collections"
)
async def list_collections(session: SessionDep, user: CurrentUser) -> list[CollectionOut]:
    result = await session.execute(
        select(Collection)
        .where(Collection.user_id == user.id)
        .order_by(Collection.is_default.desc(), Collection.created_at.desc())
    )
    return [CollectionOut.model_validate(c) for c in result.scalars().all()]


@router.post(
    "/saves/collections",
    response_model=CollectionOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a collection",
)
async def create_collection(
    payload: CreateCollectionRequest, session: SessionDep, user: CurrentUser
) -> CollectionOut:
    collection = Collection(user_id=user.id, name=payload.name)
    session.add(collection)
    await session.commit()
    return CollectionOut.model_validate(collection)


@router.get("/saves", response_model=CursorPage[PostOut], summary="Your saved posts")
async def list_saves(
    session: SessionDep,
    page: Pagination,
    user: CurrentUser,
    collection_id: uuid.UUID | None = None,
) -> CursorPage[PostOut]:
    query = (
        post_query_with_relations()
        .join(Save, Save.post_id == Post.id)
        .where(Save.user_id == user.id, Post.deleted_at.is_(None))
        .order_by(Save.created_at.desc())
        .limit(page.fetch_limit)
    )
    if collection_id is not None:
        query = query.where(Save.collection_id == collection_id)
    cursor_time = page.cursor_value("c")
    if cursor_time:
        query = query.where(Save.created_at < parse_cursor_datetime(cursor_time))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    return CursorPage[PostOut](
        items=await serializers.posts_out(session, visible, user),
        next_cursor=encode_cursor({"c": visible[-1].created_at}) if has_more and visible else None,
        has_more=has_more,
    )


@router.post("/saves/{post_id}", response_model=OkResponse, summary="Save a post")
async def save_post(
    post_id: uuid.UUID, payload: SaveRequest, session: SessionDep, user: VerifiedUser
) -> OkResponse:
    post = await get_post_for_viewer(session, post_id, user)
    await engagement.toggle_save(
        session, user, post, saved=True, collection_id=payload.collection_id
    )
    await session.commit()
    return OkResponse(message="Saved")


@router.delete("/saves/{post_id}", response_model=OkResponse, summary="Unsave a post")
async def unsave_post(post_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    post = await get_post_for_viewer(session, post_id, user)
    await engagement.toggle_save(session, user, post, saved=False)
    await session.commit()
    return OkResponse(message="Removed from saved")


@router.post(
    "/posts/{post_id}/share", response_model=OkResponse, summary="Share a post to chats or a story"
)
async def share_post(
    post_id: uuid.UUID,
    payload: ShareRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> OkResponse:
    post = await get_post_for_viewer(session, post_id, user)

    if payload.destination == "chat" and payload.chat_ids:
        from app.core.permissions import get_chat_membership, require_can_send
        from app.services import messages as message_service

        for chat_id in payload.chat_ids[:20]:
            chat, member = await get_chat_membership(session, chat_id, user.id)
            await require_can_send(session, chat, member)
            await message_service.send_message(
                session,
                chat,
                member,
                user,
                text=payload.message,
                kind="post_share",
                shared_post_id=post.id,
            )
            await engagement.register_share(
                session, user, post, destination="chat", destination_id=chat_id
            )
    else:
        await engagement.register_share(session, user, post, destination=payload.destination)

    await session.commit()
    return OkResponse(message="Shared")


@router.post(
    "/posts/{post_id}/repost",
    response_model=PostOut,
    status_code=status.HTTP_201_CREATED,
    summary="Repost with attribution",
)
async def repost(
    post_id: uuid.UUID,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
    caption: Annotated[str, Query(max_length=2200)] = "",
) -> PostOut:
    source = await get_post_for_viewer(session, post_id, user)

    new_post = Post(
        author_id=user.id,
        kind=PostKind.REPOST,
        state=PostState.PUBLISHED,
        visibility=PostVisibility.PUBLIC,
        caption=caption,
        repost_of_id=source.id,
    )
    session.add(new_post)
    await engagement.register_share(session, user, source, destination="repost")
    user.post_count += 1
    await session.commit()

    result = await session.execute(post_query_with_relations().where(Post.id == new_post.id))
    items = await serializers.posts_out(session, [result.scalars().one()], user)
    return items[0]
