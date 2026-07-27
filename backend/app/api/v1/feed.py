"""Feed, explore, search and story endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.core.exceptions import PermissionDenied
from app.core.permissions import get_story_for_viewer, get_user_or_404
from app.core.rate_limit import limit_search, limit_write
from app.deps import (
    CurrentUser,
    OptionalUser,
    Pagination,
    ReadSessionDep,
    SessionDep,
    VerifiedUser,
)
from app.models import PostVisibility
from app.schemas.common import CursorPage, OkResponse
from app.schemas.content import (
    CreateHighlightRequest,
    CreateStoryRequest,
    HashtagOut,
    HighlightOut,
    PostOut,
    SearchResults,
    SeenPostsRequest,
    StoryOut,
    StoryReactRequest,
    StoryReplyRequest,
    StoryTrayItem,
    StoryViewerOut,
    StoryVoteRequest,
    TrendingHashtag,
)
from app.services import explore, feed_ranker, search_indexer, serializers
from app.services import stories as story_service

router = APIRouter(tags=["feed"])


@router.get(
    "/feed",
    response_model=CursorPage[PostOut],
    summary="Your ranked home timeline",
    description=(
        "Hybrid ranked feed: materialised entries for normal accounts, live queries for "
        "high-follower accounts, plus a small capped dose of suggestions.\n\n"
        "Pass `explain=true` to receive the per-post score breakdown in `explanation`."
    ),
)
async def home_feed(
    session: SessionDep,
    page: Pagination,
    user: CurrentUser,
    explain: Annotated[bool, Query(description="Include the ranking breakdown")] = False,
) -> CursorPage[PostOut]:
    result = await feed_ranker.build_feed(session, user, page, explain=explain)
    posts = [item.post for item in result.items]
    explanations = {item.post.id: item.explanation for item in result.items} if explain else None
    return CursorPage[PostOut](
        items=await serializers.posts_out(session, posts, user, explanations=explanations),
        next_cursor=result.next_cursor,
        has_more=result.has_more,
    )


@router.get(
    "/feed/following",
    response_model=CursorPage[PostOut],
    summary="Chronological following-only feed",
)
async def following_feed(
    session: SessionDep, page: Pagination, user: CurrentUser
) -> CursorPage[PostOut]:
    rows, cursor, has_more = await feed_ranker.build_following_feed(session, user, page)
    return CursorPage[PostOut](
        items=await serializers.posts_out(session, rows, user),
        next_cursor=cursor,
        has_more=has_more,
    )


@router.post(
    "/feed/seen",
    response_model=OkResponse,
    summary="Report which posts you've seen",
    description="Drives the seen-penalty term in the ranker so the feed stops repeating itself.",
)
async def mark_seen(
    payload: SeenPostsRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    count = await feed_ranker.mark_seen(session, user, payload.post_ids)
    await session.commit()
    return OkResponse(message=f"{count} post(s) recorded")


# --------------------------------------------------------------------- explore
@router.get("/explore", response_model=CursorPage[PostOut], summary="Personalised explore grid")
async def explore_grid(
    session: SessionDep, page: Pagination, user: CurrentUser
) -> CursorPage[PostOut]:
    rows, cursor, has_more = await explore.explore_grid(session, user, page)
    return CursorPage[PostOut](
        items=await serializers.posts_out(session, rows, user),
        next_cursor=cursor,
        has_more=has_more,
    )


@router.get(
    "/explore/trending",
    response_model=list[TrendingHashtag],
    summary="Trending hashtags, ranked by velocity",
)
async def trending(
    session: ReadSessionDep, limit: Annotated[int, Query(ge=1, le=50)] = 20
) -> list[TrendingHashtag]:
    # ReadSessionDep, not SessionDep: this path is pure SELECT plus a Redis cache write, so it
    # is safe against a read-only replica. See ROADMAP §5.3 for why most GETs are not.
    return await explore.trending_hashtags(session, limit=limit)


@router.get(
    "/explore/topics/{slug}", response_model=list[HashtagOut], summary="Hashtags in a topic"
)
async def topic_hashtags(slug: str, session: ReadSessionDep) -> list[HashtagOut]:
    from sqlalchemy import select

    from app.models import Hashtag

    result = await session.execute(
        select(Hashtag)
        .where(Hashtag.topic_slug == slug, Hashtag.is_blocked.is_(False))
        .order_by(Hashtag.post_count.desc())
        .limit(50)
    )
    return [HashtagOut.model_validate(tag) for tag in result.scalars().all()]


@router.get("/hashtags/{tag}", response_model=CursorPage[PostOut], summary="Posts for a hashtag")
async def hashtag_posts(
    tag: str,
    session: SessionDep,
    page: Pagination,
    viewer: OptionalUser = None,
    mode: Annotated[str, Query(pattern=r"^(recent|top)$")] = "recent",
) -> CursorPage[PostOut]:
    rows, cursor, has_more = await explore.hashtag_posts(session, viewer, tag, page, mode=mode)
    return CursorPage[PostOut](
        items=await serializers.posts_out(session, rows, viewer),
        next_cursor=cursor,
        has_more=has_more,
    )


# --------------------------------------------------------------------- search
@router.get(
    "/search",
    response_model=SearchResults,
    summary="Unified search",
    description=(
        "Searches people, hashtags, posts, channels and your own messages. "
        "`engine` reports whether Meilisearch or the PostgreSQL fallback answered."
    ),
)
async def unified_search(
    session: SessionDep,
    user: CurrentUser,
    _: Annotated[None, Depends(limit_search)],
    q: Annotated[str, Query(min_length=1, max_length=128)] = "",
    types: Annotated[
        str, Query(description="Comma-separated: user,hashtag,post,channel,message")
    ] = "user,hashtag,post",
    limit: Annotated[int, Query(ge=1, le=25)] = 10,
) -> SearchResults:
    requested = [item.strip() for item in types.split(",") if item.strip()]
    outcome = await search_indexer.unified_search(session, user, q, types=requested, limit=limit)
    await search_indexer.add_recent(user.id, q.strip())

    user_briefs = await serializers.user_briefs(session, outcome.users)
    return SearchResults(
        query=q,
        users=[user_briefs[u.id] for u in outcome.users],
        hashtags=[HashtagOut.model_validate(tag) for tag in outcome.hashtags],
        posts=await serializers.posts_out(session, outcome.posts, user),
        channels=[
            {
                "id": str(chat.id),
                "title": chat.title,
                "username": chat.username,
                "member_count": chat.member_count,
            }
            for chat in outcome.channels
        ],
        messages=[
            {
                "id": str(message.id),
                "chat_id": str(message.chat_id),
                "seq": message.seq,
                "body": message.body[:200],
                "created_at": message.created_at.isoformat(),
            }
            for message in outcome.messages
        ],
        took_ms=outcome.took_ms,
        engine=outcome.engine,
    )


@router.get("/search/recent", response_model=list[str], summary="Your recent searches")
async def recent_searches(user: CurrentUser) -> list[str]:
    return await search_indexer.recent_searches(user.id)


@router.delete("/search/recent", response_model=OkResponse, summary="Clear recent searches")
async def clear_recent(user: CurrentUser) -> OkResponse:
    await search_indexer.clear_recent(user.id)
    return OkResponse(message="Recent searches cleared")


# --------------------------------------------------------------------- stories
@router.get(
    "/stories/tray",
    response_model=list[StoryTrayItem],
    summary="Story tray — unseen first, ordered by affinity",
)
async def story_tray(session: SessionDep, user: CurrentUser) -> list[StoryTrayItem]:
    return await story_service.build_tray(session, user)


@router.post(
    "/stories",
    response_model=StoryOut,
    status_code=status.HTTP_201_CREATED,
    summary="Post a story",
)
async def create_story(
    payload: CreateStoryRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> StoryOut:
    story = await story_service.create_story(
        session,
        user,
        media_id=payload.media_id,
        caption=payload.caption,
        visibility_setting=PostVisibility(payload.visibility),
        duration_seconds=payload.duration_seconds,
        allow_replies=payload.allow_replies,
        allow_sharing=payload.allow_sharing,
        stickers=[sticker.model_dump() for sticker in payload.stickers],
    )
    await session.commit()

    from app.workers.tasks import notify_story_followers

    notify_story_followers.delay(str(story.id))

    context = await serializers.build_viewer_context(session, user, story_ids=[story.id])
    stickers = await story_service.sticker_results(session, story, user)
    return await serializers.story_out(session, story, user, context, stickers=stickers)


@router.get("/stories/{story_id}", response_model=StoryOut, summary="View a story")
async def get_story(story_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> StoryOut:
    story = await get_story_for_viewer(session, story_id, user)
    await story_service.register_view(session, story, user)
    await session.commit()

    context = await serializers.build_viewer_context(session, user, story_ids=[story.id])
    stickers = await story_service.sticker_results(session, story, user)
    return await serializers.story_out(session, story, user, context, stickers=stickers)


@router.get(
    "/stories/user/{user_id}",
    response_model=list[StoryOut],
    summary="All of a user's live stories",
)
async def user_stories(
    user_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> list[StoryOut]:
    from app.models import Story
    from app.services import visibility

    author = await get_user_or_404(session, user_id)
    result = await session.execute(
        visibility.visible_stories_query(user.id, include_muted=True)
        .where(Story.author_id == author.id)
        .order_by(Story.created_at.asc())
    )
    story_rows = list(result.scalars().all())
    context = await serializers.build_viewer_context(
        session, user, story_ids=[s.id for s in story_rows]
    )
    author_brief = await serializers.user_brief(session, author)

    out: list[StoryOut] = []
    for story in story_rows:
        stickers = await story_service.sticker_results(session, story, user)
        out.append(
            await serializers.story_out(
                session, story, user, context, author_brief=author_brief, stickers=stickers
            )
        )
    return out


@router.delete("/stories/{story_id}", response_model=OkResponse, summary="Delete your story")
async def delete_story(story_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> OkResponse:
    story = await get_story_for_viewer(session, story_id, user)
    if story.author_id != user.id and not user.is_staff:
        raise PermissionDenied("You can only delete your own stories")
    story.soft_delete()
    await session.commit()
    return OkResponse(message="Story deleted")


@router.get(
    "/stories/{story_id}/viewers",
    response_model=list[StoryViewerOut],
    summary="Who viewed your story",
)
async def story_viewers(
    story_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> list[StoryViewerOut]:
    story = await get_story_for_viewer(session, story_id, user)
    if story.author_id != user.id:
        raise PermissionDenied("Only the author can see the viewer list")

    rows = await story_service.viewers(session, story)
    briefs = await serializers.user_briefs(session, [viewer for viewer, _ in rows])
    return [
        StoryViewerOut(
            user=briefs[viewer.id],
            reaction_emoji=view.reaction_emoji,
            created_at=view.created_at,
        )
        for viewer, view in rows
    ]


@router.post("/stories/{story_id}/react", response_model=OkResponse, summary="React to a story")
async def react_to_story(
    story_id: uuid.UUID,
    payload: StoryReactRequest,
    session: SessionDep,
    user: VerifiedUser,
) -> OkResponse:
    story = await get_story_for_viewer(session, story_id, user)
    await story_service.react(session, story, user, payload.emoji)
    await session.commit()
    return OkResponse(message="Reaction sent")


@router.post(
    "/stories/{story_id}/reply",
    response_model=OkResponse,
    summary="Reply to a story (delivered as a DM)",
)
async def reply_to_story(
    story_id: uuid.UUID,
    payload: StoryReplyRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> OkResponse:
    story = await get_story_for_viewer(session, story_id, user)
    if not story.allow_replies:
        raise PermissionDenied("Replies are turned off for this story")

    from app.core.permissions import get_chat_membership, require_can_send
    from app.services import chats as chat_service
    from app.services import messages as message_service

    author = await get_user_or_404(session, story.author_id)
    chat, _was_created = await chat_service.open_direct_chat(session, user, author)
    _reply_chat, member = await get_chat_membership(session, chat.id, user.id)
    await require_can_send(session, chat, member)

    await message_service.send_message(
        session,
        chat,
        member,
        user,
        text=payload.text,
        kind="story_reply",
        payload={"story_id": str(story.id)},
    )
    story.reply_count += 1
    await session.commit()
    return OkResponse(message="Reply sent")


@router.post(
    "/stories/{story_id}/vote",
    response_model=OkResponse,
    summary="Answer a poll, quiz, slider or question sticker",
)
async def vote_on_story(
    story_id: uuid.UUID,
    payload: StoryVoteRequest,
    session: SessionDep,
    user: VerifiedUser,
) -> OkResponse:
    await get_story_for_viewer(session, story_id, user)
    await story_service.vote_on_sticker(
        session,
        user,
        sticker_id=payload.sticker_id,
        option_index=payload.option_index,
        slider_value=payload.slider_value,
        text_answer=payload.text_answer,
    )
    await session.commit()
    return OkResponse(message="Answer recorded")


@router.get(
    "/stories/highlights/{user_id}",
    response_model=list[HighlightOut],
    summary="A user's story highlights",
)
async def highlights(
    user_id: uuid.UUID, session: SessionDep, viewer: OptionalUser = None
) -> list[HighlightOut]:
    from sqlalchemy import select

    from app.core.permissions import require_content_access
    from app.models import Highlight, Media, MediaState
    from app.services import storage

    target = await get_user_or_404(session, user_id)
    await require_content_access(session, viewer, target)

    result = await session.execute(
        select(Highlight)
        .where(Highlight.user_id == target.id)
        .order_by(Highlight.position.asc(), Highlight.created_at.desc())
    )
    rows = list(result.scalars().all())
    cover_ids = [h.cover_media_id for h in rows if h.cover_media_id]
    covers: dict[uuid.UUID, str] = {}
    if cover_ids:
        media_rows = await session.execute(
            select(Media).where(Media.id.in_(cover_ids), Media.state == MediaState.READY)
        )
        covers = {m.id: storage.public_url(m.object_key) for m in media_rows.scalars().all()}

    return [
        HighlightOut(
            id=h.id,
            title=h.title,
            item_count=h.item_count,
            cover_url=covers.get(h.cover_media_id) if h.cover_media_id else None,
            created_at=h.created_at,
        )
        for h in rows
    ]


@router.post(
    "/stories/highlights",
    response_model=HighlightOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a highlight",
)
async def create_highlight(
    payload: CreateHighlightRequest, session: SessionDep, user: VerifiedUser
) -> HighlightOut:
    highlight = await story_service.create_highlight(
        session,
        user,
        title=payload.title,
        story_ids=payload.story_ids,
        cover_media_id=payload.cover_media_id,
    )
    await session.commit()
    return HighlightOut(
        id=highlight.id,
        title=highlight.title,
        item_count=highlight.item_count,
        cover_url=None,
        created_at=highlight.created_at,
    )
