"""Stories: creation, tray assembly, views, stickers and highlights.

The story *tray* is the interesting query. It must be ordered unseen-first, then by recency,
grouped by author, and it must exclude expired stories, muted authors and blocked accounts. Done
naively that is one query per followed account. Here it is two queries total: one for the live
visible stories, one for the viewer's seen set, then grouping in Python — which is cheap because
the result set is bounded by the number of accounts the viewer follows that have posted today.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import BadRequest, NotFound, PermissionDenied
from app.db.base import rows_affected, utcnow
from app.models import (
    CloseFriend,
    Highlight,
    HighlightItem,
    Media,
    MediaState,
    NotificationKind,
    PostVisibility,
    Story,
    StorySticker,
    StoryStickerVote,
    StoryView,
    User,
)
from app.schemas.content import StickerOut, StoryTrayItem
from app.services import affinity, cache, notifier, visibility
from app.services.serializers import user_briefs
from app.utils.ids import uuid7


async def create_story(
    session: AsyncSession,
    author: User,
    *,
    media_id: uuid.UUID,
    caption: str = "",
    visibility_setting: PostVisibility = PostVisibility.FOLLOWERS,
    duration_seconds: float = 5.0,
    allow_replies: bool = True,
    allow_sharing: bool = True,
    stickers: list[dict] | None = None,
) -> Story:
    media = await session.get(Media, media_id)
    if media is None or media.owner_id != author.id:
        raise NotFound("Media not found")
    if media.state != MediaState.READY:
        raise BadRequest("Media is still processing", code="media_not_ready")

    story = Story(
        id=uuid7(),
        author_id=author.id,
        media_id=media_id,
        caption=caption[:500],
        visibility=visibility_setting,
        duration_seconds=duration_seconds,
        allow_replies=allow_replies,
        allow_sharing=allow_sharing,
        expires_at=utcnow() + timedelta(hours=settings.STORY_TTL_HOURS),
    )
    session.add(story)
    await session.flush()

    for sticker in stickers or []:
        record = StorySticker(
            story_id=story.id,
            kind=sticker["kind"],
            geometry=sticker.get("geometry") or {},
            payload=sticker.get("payload") or {},
            target_user_id=sticker.get("target_user_id"),
        )
        session.add(record)

        # A mention sticker is a notification, not just decoration.
        if record.kind == "mention" and record.target_user_id:
            await notifier.create(
                session,
                user_id=record.target_user_id,
                actor_id=author.id,
                kind=NotificationKind.STORY_MENTION,
                target_type="story",
                target_id=story.id,
                deep_link=f"/stories/{story.id}",
            )

    await cache.invalidate_story_tray(author.id)
    await session.flush()
    return story


async def build_tray(session: AsyncSession, viewer: User) -> list[StoryTrayItem]:
    """Unseen-first story tray, grouped by author."""
    result = await session.execute(
        visibility.visible_stories_query(viewer.id).order_by(Story.created_at.desc()).limit(500)
    )
    stories = list(result.scalars().all())
    if not stories:
        return []

    seen_result = await session.execute(
        select(StoryView.story_id).where(
            StoryView.viewer_id == viewer.id,
            StoryView.story_id.in_([s.id for s in stories]),
        )
    )
    seen = set(seen_result.scalars().all())

    authors_result = await session.execute(
        select(User).where(User.id.in_({s.author_id for s in stories}))
    )
    authors = {u.id: u for u in authors_result.scalars().all()}
    briefs = await user_briefs(session, list(authors.values()))

    media_result = await session.execute(
        select(Media.id, Media.blurhash).where(Media.id.in_([s.media_id for s in stories]))
    )
    blurhashes = dict(media_result.tuples().all())

    grouped: dict[uuid.UUID, list[Story]] = {}
    for story in stories:
        grouped.setdefault(story.author_id, []).append(story)

    affinity_scores = await affinity.scores_for(session, viewer.id, list(grouped))

    items: list[StoryTrayItem] = []
    for author_id, author_stories in grouped.items():
        if author_id not in briefs:
            continue
        unseen = sum(1 for s in author_stories if s.id not in seen)
        latest = max(s.created_at for s in author_stories)
        items.append(
            StoryTrayItem(
                author=briefs[author_id],
                story_count=len(author_stories),
                unseen_count=unseen,
                has_close_friends_only=any(
                    s.visibility == PostVisibility.CLOSE_FRIENDS for s in author_stories
                ),
                latest_at=latest,
                preview_blurhash=blurhashes.get(author_stories[0].media_id),
            )
        )

    # Your own story first, then unseen (highest affinity first), then seen by recency. This
    # ordering is the whole product: an unseen story from someone you talk to daily should
    # never sit behind a seen story from an acquaintance.
    def sort_key(item: StoryTrayItem) -> tuple:
        is_self = item.author.id == viewer.id
        return (
            not is_self,
            item.unseen_count == 0,
            -affinity_scores.get(item.author.id, 0.0),
            -item.latest_at.timestamp(),
        )

    items.sort(key=sort_key)
    return items


async def register_view(session: AsyncSession, story: Story, viewer: User) -> None:
    """Idempotent view. First view increments the counter; re-watching does not."""
    if story.author_id == viewer.id:
        return

    statement = (
        pg_insert(StoryView)
        .values(id=uuid7(), story_id=story.id, viewer_id=viewer.id, created_at=utcnow())
        .on_conflict_do_nothing(index_elements=[StoryView.story_id, StoryView.viewer_id])
        .returning(StoryView.id)
    )
    created = (await session.execute(statement)).scalar_one_or_none() is not None
    if created:
        story.view_count += 1
        await affinity.record(session, viewer.id, story.author_id, signal="story_view")


async def react(session: AsyncSession, story: Story, viewer: User, emoji: str) -> None:
    result = await session.execute(
        select(StoryView).where(StoryView.story_id == story.id, StoryView.viewer_id == viewer.id)
    )
    view = result.scalar_one_or_none()
    if view is None:
        view = StoryView(story_id=story.id, viewer_id=viewer.id, created_at=utcnow())
        session.add(view)
        story.view_count += 1

    had_reaction = view.reaction_emoji is not None
    view.reaction_emoji = emoji[:16]
    if not had_reaction:
        story.reaction_count += 1

    await notifier.create(
        session,
        user_id=story.author_id,
        actor_id=viewer.id,
        kind=NotificationKind.STORY_REACTION,
        target_type="story",
        target_id=story.id,
        body=f"reacted {emoji} to your story",
        deep_link=f"/stories/{story.id}",
    )


async def vote_on_sticker(
    session: AsyncSession,
    viewer: User,
    *,
    sticker_id: uuid.UUID,
    option_index: int | None = None,
    slider_value: float | None = None,
    text_answer: str | None = None,
) -> StorySticker:
    sticker = await session.get(StorySticker, sticker_id)
    if sticker is None:
        raise NotFound("Sticker not found")

    story = await session.get(Story, sticker.story_id)
    if story is None or story.is_expired:
        raise BadRequest("This story has expired", code="story_expired")
    if story.author_id == viewer.id:
        raise PermissionDenied("You cannot answer your own sticker")

    # Validate the answer against the sticker's own configuration, so a client cannot vote for
    # option 7 of a two-option poll.
    if option_index is not None:
        options = sticker.payload.get("options") or []
        if option_index >= len(options):
            raise BadRequest("That option does not exist", code="invalid_option")

    statement = (
        pg_insert(StoryStickerVote)
        .values(
            id=uuid7(),
            sticker_id=sticker_id,
            user_id=viewer.id,
            option_index=option_index,
            slider_value=slider_value,
            text_answer=(text_answer or None),
            created_at=utcnow(),
        )
        .on_conflict_do_update(
            index_elements=[StoryStickerVote.sticker_id, StoryStickerVote.user_id],
            set_={
                "option_index": option_index,
                "slider_value": slider_value,
                "text_answer": text_answer,
            },
        )
        .returning(StoryStickerVote.id)
    )
    await session.execute(statement)

    total = await session.scalar(
        select(func.count())
        .select_from(StoryStickerVote)
        .where(StoryStickerVote.sticker_id == sticker_id)
    )
    sticker.vote_count = int(total or 0)
    await affinity.record(session, viewer.id, story.author_id, signal="story_reply", weight=2.0)
    return sticker


async def sticker_results(session: AsyncSession, story: Story, viewer: User) -> list[StickerOut]:
    """Serialise stickers. Aggregate results are only revealed to the story's author.

    Poll results shown to everyone would let people vote strategically; Instagram reveals them
    to the author only, and so do we.
    """
    result = await session.execute(select(StorySticker).where(StorySticker.story_id == story.id))
    stickers = list(result.scalars().all())
    if not stickers:
        return []

    is_author = story.author_id == viewer.id
    sticker_ids = [s.id for s in stickers]

    own_votes_result = await session.execute(
        select(StoryStickerVote).where(
            StoryStickerVote.sticker_id.in_(sticker_ids), StoryStickerVote.user_id == viewer.id
        )
    )
    own_votes = {v.sticker_id: v for v in own_votes_result.scalars().all()}

    tallies: dict[uuid.UUID, dict] = {}
    if is_author:
        tally_result = await session.execute(
            select(
                StoryStickerVote.sticker_id,
                StoryStickerVote.option_index,
                func.count().label("votes"),
                func.avg(StoryStickerVote.slider_value).label("avg_slider"),
            )
            .where(StoryStickerVote.sticker_id.in_(sticker_ids))
            .group_by(StoryStickerVote.sticker_id, StoryStickerVote.option_index)
        )
        for sticker_id, option_index, votes, avg_slider in tally_result.all():
            bucket = tallies.setdefault(sticker_id, {"options": {}, "average_slider": None})
            if option_index is not None:
                bucket["options"][str(option_index)] = int(votes)
            if avg_slider is not None:
                bucket["average_slider"] = round(float(avg_slider), 4)

    target_ids = [s.target_user_id for s in stickers if s.target_user_id]
    target_briefs = {}
    if target_ids:
        users_result = await session.execute(select(User).where(User.id.in_(target_ids)))
        target_briefs = await user_briefs(session, list(users_result.scalars().all()))

    out: list[StickerOut] = []
    for sticker in stickers:
        vote = own_votes.get(sticker.id)
        payload = dict(sticker.payload)
        # A quiz's correct answer must not ship to the client before they answer.
        if sticker.kind == "quiz" and not is_author and vote is None:
            payload.pop("correct_option", None)

        out.append(
            StickerOut(
                id=sticker.id,
                kind=str(sticker.kind),
                geometry=sticker.geometry,
                payload=payload,
                vote_count=sticker.vote_count,
                target_user=(
                    target_briefs.get(sticker.target_user_id) if sticker.target_user_id else None
                ),
                viewer_answer=(
                    {
                        "option_index": vote.option_index,
                        "slider_value": vote.slider_value,
                        "text_answer": vote.text_answer,
                    }
                    if vote
                    else None
                ),
                results=tallies.get(sticker.id) if is_author else None,
            )
        )
    return out


async def viewers(
    session: AsyncSession, story: Story, *, limit: int = 100
) -> list[tuple[User, StoryView]]:
    result = await session.execute(
        select(User, StoryView)
        .join(StoryView, StoryView.viewer_id == User.id)
        .where(StoryView.story_id == story.id)
        .order_by(StoryView.created_at.desc())
        .limit(limit)
    )
    return [(user, view) for user, view in result.all()]


# --------------------------------------------------------------------- highlights
async def create_highlight(
    session: AsyncSession,
    owner: User,
    *,
    title: str,
    story_ids: list[uuid.UUID],
    cover_media_id: uuid.UUID | None = None,
) -> Highlight:
    owned = await session.execute(
        select(Story.id, Story.media_id).where(
            Story.id.in_(story_ids), Story.author_id == owner.id, Story.deleted_at.is_(None)
        )
    )
    rows = list(owned.all())
    if not rows:
        raise NotFound("None of those stories belong to you")

    highlight = Highlight(
        user_id=owner.id,
        title=title[:64],
        cover_media_id=cover_media_id or rows[0][1],
        item_count=len(rows),
    )
    session.add(highlight)
    await session.flush()

    for position, (story_id, _) in enumerate(rows):
        session.add(HighlightItem(highlight_id=highlight.id, story_id=story_id, position=position))
    return highlight


async def close_friend_ids(session: AsyncSession, owner_id: uuid.UUID) -> list[uuid.UUID]:
    result = await session.execute(
        select(CloseFriend.friend_id).where(CloseFriend.user_id == owner_id)
    )
    return list(result.scalars().all())


async def purge_expired(session: AsyncSession, *, batch: int = 1000) -> int:
    """Reclaim expired stories, *except* those referenced by a highlight.

    Highlights are permanent, so deleting the underlying story would empty them. This is why
    expiry is a read-time predicate and deletion is a separate, careful job.
    """
    highlighted = select(HighlightItem.story_id)
    result = await session.execute(
        delete(Story).where(
            Story.id.in_(
                select(Story.id)
                .where(Story.expires_at < utcnow(), Story.id.not_in(highlighted))
                .limit(batch)
            )
        )
    )
    return rows_affected(result)
