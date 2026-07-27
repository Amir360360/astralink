"""ORM → schema serialisation, with bulk viewer-state loading.

This module exists because of one specific failure mode. The natural way to serialise a feed
page is:

```python
for post in posts:
    out.append(PostOut(..., viewer=ViewerState(liked=await did_like(post))))   # 20 queries
```

Twenty posts become sixty queries — likes, saves, follows — and the endpoint's latency becomes
a function of page size. So every list serialiser here takes the *whole page*, issues one query
per relationship kind for all IDs at once, and hands the resulting sets to the per-item
builder. Twenty posts cost three queries regardless of page size.

The ``ViewerContext`` object is that batch of sets, computed once per request.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFound
from app.core.logging import get_logger
from app.models import (
    Block,
    CloseFriend,
    Comment,
    Follow,
    FollowState,
    Like,
    LikeTarget,
    Media,
    MediaState,
    Mute,
    Post,
    PostCollaborator,
    Save,
    Story,
    StoryView,
    User,
)
from app.schemas.common import (
    EntityOut,
    GeoPoint,
    MediaOut,
    MediaRenditionOut,
    UserBrief,
    ViewerState,
)
from app.schemas.content import (
    AudioTrackOut,
    CommentOut,
    PostCounters,
    PostMediaOut,
    PostOut,
    ScoreExplanation,
    StickerOut,
    StoryOut,
)
from app.services import storage

logger = get_logger("serialize")


# --------------------------------------------------------------------- viewer context
@dataclass
class ViewerContext:
    """Pre-loaded relationship sets for one viewer against one page of content."""

    viewer_id: uuid.UUID | None = None
    liked_posts: set[uuid.UUID] = field(default_factory=set)
    liked_comments: set[uuid.UUID] = field(default_factory=set)
    saved_posts: set[uuid.UUID] = field(default_factory=set)
    following: set[uuid.UUID] = field(default_factory=set)
    follow_pending: set[uuid.UUID] = field(default_factory=set)
    followed_by: set[uuid.UUID] = field(default_factory=set)
    blocked: set[uuid.UUID] = field(default_factory=set)
    muted: set[uuid.UUID] = field(default_factory=set)
    close_friends: set[uuid.UUID] = field(default_factory=set)
    seen_stories: set[uuid.UUID] = field(default_factory=set)

    def state_for_post(self, post: Post) -> ViewerState:
        return ViewerState(
            liked=post.id in self.liked_posts,
            saved=post.id in self.saved_posts,
            following=post.author_id in self.following,
            follow_requested=post.author_id in self.follow_pending,
            followed_by=post.author_id in self.followed_by,
            blocked=post.author_id in self.blocked,
            muted=post.author_id in self.muted,
            is_close_friend=post.author_id in self.close_friends,
        )

    def state_for_user(self, user_id: uuid.UUID) -> ViewerState:
        return ViewerState(
            following=user_id in self.following,
            follow_requested=user_id in self.follow_pending,
            followed_by=user_id in self.followed_by,
            blocked=user_id in self.blocked,
            muted=user_id in self.muted,
            is_close_friend=user_id in self.close_friends,
        )


EMPTY_CONTEXT = ViewerContext()


async def build_viewer_context(
    session: AsyncSession,
    viewer: User | None,
    *,
    post_ids: Sequence[uuid.UUID] = (),
    comment_ids: Sequence[uuid.UUID] = (),
    author_ids: Sequence[uuid.UUID] = (),
    story_ids: Sequence[uuid.UUID] = (),
) -> ViewerContext:
    """One query per relationship kind, for every ID on the page."""
    if viewer is None:
        return EMPTY_CONTEXT

    context = ViewerContext(viewer_id=viewer.id)
    unique_authors = {aid for aid in author_ids if aid != viewer.id}

    if post_ids:
        liked = await session.execute(
            select(Like.target_id).where(
                Like.user_id == viewer.id,
                Like.target_type == LikeTarget.POST,
                Like.target_id.in_(post_ids),
            )
        )
        context.liked_posts = set(liked.scalars().all())

        saved = await session.execute(
            select(Save.post_id).where(Save.user_id == viewer.id, Save.post_id.in_(post_ids))
        )
        context.saved_posts = set(saved.scalars().all())

    if comment_ids:
        liked_comments = await session.execute(
            select(Like.target_id).where(
                Like.user_id == viewer.id,
                Like.target_type == LikeTarget.COMMENT,
                Like.target_id.in_(comment_ids),
            )
        )
        context.liked_comments = set(liked_comments.scalars().all())

    if unique_authors:
        outgoing = await session.execute(
            select(Follow.followee_id, Follow.state).where(
                Follow.follower_id == viewer.id, Follow.followee_id.in_(unique_authors)
            )
        )
        for followee_id, state in outgoing.all():
            if state == FollowState.ACTIVE:
                context.following.add(followee_id)
            elif state == FollowState.PENDING:
                context.follow_pending.add(followee_id)

        incoming = await session.execute(
            select(Follow.follower_id).where(
                Follow.followee_id == viewer.id,
                Follow.follower_id.in_(unique_authors),
                Follow.state == FollowState.ACTIVE,
            )
        )
        context.followed_by = set(incoming.scalars().all())

        blocks = await session.execute(
            select(Block.blocked_id).where(
                Block.blocker_id == viewer.id, Block.blocked_id.in_(unique_authors)
            )
        )
        context.blocked = set(blocks.scalars().all())

        mutes = await session.execute(
            select(Mute.muted_id).where(
                Mute.user_id == viewer.id, Mute.muted_id.in_(unique_authors)
            )
        )
        context.muted = set(mutes.scalars().all())

        close = await session.execute(
            select(CloseFriend.friend_id).where(
                CloseFriend.user_id == viewer.id, CloseFriend.friend_id.in_(unique_authors)
            )
        )
        context.close_friends = set(close.scalars().all())

    if story_ids:
        seen = await session.execute(
            select(StoryView.story_id).where(
                StoryView.viewer_id == viewer.id, StoryView.story_id.in_(story_ids)
            )
        )
        context.seen_stories = set(seen.scalars().all())

    return context


# --------------------------------------------------------------------- media
async def media_out(media: Media | None, *, signed: bool = True) -> MediaOut | None:
    """Serialise a media row, resolving URLs.

    URLs are signed and expiring so an object key cannot be shared indefinitely or guessed.
    A media object that is not ``ready`` returns no URLs at all — the client shows the
    blurhash placeholder and waits for the ``media.ready`` WebSocket frame.
    """
    if media is None:
        return None

    url: str | None = None
    poster_url: str | None = None
    hls_url: str | None = None
    renditions: list[MediaRenditionOut] = []

    if media.state == MediaState.READY:
        url = (
            await storage.presign_get(media.object_key)
            if signed
            else storage.public_url(media.object_key)
        )
        if media.poster_key:
            poster_url = (
                await storage.presign_get(media.poster_key)
                if signed
                else storage.public_url(media.poster_key)
            )
        if media.hls_playlist_key:
            hls_url = (
                await storage.presign_get(media.hls_playlist_key)
                if signed
                else storage.public_url(media.hls_playlist_key)
            )
        for rendition in media.renditions:
            renditions.append(
                MediaRenditionOut(
                    label=rendition.label,
                    width=rendition.width,
                    height=rendition.height,
                    mime_type=rendition.mime_type,
                    url=(
                        await storage.presign_get(rendition.object_key)
                        if signed
                        else storage.public_url(rendition.object_key)
                    ),
                    is_hls=rendition.is_hls,
                )
            )

    return MediaOut(
        id=media.id,
        kind=str(media.kind),
        state=str(media.state),
        mime_type=media.mime_type,
        width=media.width,
        height=media.height,
        duration_seconds=media.duration_seconds,
        aspect_ratio=media.aspect_ratio,
        blurhash=media.blurhash,
        average_color=media.average_color,
        alt_text=media.alt_text,
        url=url,
        poster_url=poster_url,
        hls_url=hls_url,
        waveform=media.waveform,
        renditions=renditions,
        original_filename=media.original_filename,
        size_bytes=media.size_bytes,
    )


async def avatar_url_for(session: AsyncSession, user: User) -> tuple[str | None, str | None]:
    """``(url, blurhash)`` for an avatar. Avatars are public, so the URL is unsigned and
    therefore CDN-cacheable — signing them would defeat edge caching for no privacy gain."""
    if user.avatar_media_id is None:
        return None, None
    media = await session.get(Media, user.avatar_media_id)
    if media is None or media.state != MediaState.READY:
        return None, None
    return storage.public_url(media.object_key), media.blurhash


async def user_brief(session: AsyncSession, user: User) -> UserBrief:
    avatar, blurhash = await avatar_url_for(session, user)
    return UserBrief(
        id=user.id,
        username=user.username,
        display_name=user.display_name or user.username,
        avatar_url=avatar,
        avatar_blurhash=blurhash,
        is_verified=user.is_verified,
        is_private=user.is_private,
        account_type=str(user.account_type),
        is_bot=user.is_bot,
    )


async def user_briefs(session: AsyncSession, users: Sequence[User]) -> dict[uuid.UUID, UserBrief]:
    """Bulk variant: resolves every avatar in a single query."""
    media_ids = [u.avatar_media_id for u in users if u.avatar_media_id]
    media_by_id: dict[uuid.UUID, Media] = {}
    if media_ids:
        result = await session.execute(
            select(Media).where(Media.id.in_(media_ids), Media.state == MediaState.READY)
        )
        media_by_id = {m.id: m for m in result.scalars().all()}

    briefs: dict[uuid.UUID, UserBrief] = {}
    for user in users:
        media = media_by_id.get(user.avatar_media_id) if user.avatar_media_id else None
        briefs[user.id] = UserBrief(
            id=user.id,
            username=user.username,
            display_name=user.display_name or user.username,
            avatar_url=storage.public_url(media.object_key) if media else None,
            avatar_blurhash=media.blurhash if media else None,
            is_verified=user.is_verified,
            is_private=user.is_private,
            account_type=str(user.account_type),
            is_bot=user.is_bot,
        )
    return briefs


# --------------------------------------------------------------------- posts
def _audio_out(track: Any) -> AudioTrackOut:
    return AudioTrackOut(
        id=track.id,
        title=track.title,
        artist=track.artist,
        duration_seconds=track.duration_seconds,
        is_original=track.is_original,
        use_count=track.use_count,
    )


def entities_out(raw: list[dict[str, Any]] | None) -> list[EntityOut]:
    if not raw:
        return []
    out: list[EntityOut] = []
    for item in raw:
        try:
            out.append(EntityOut(**item))
        except Exception:
            # Entities are persisted JSON. A shape written by an older release must
            # degrade to plain text rather than 500 the whole response.
            logger.debug("serialize.entity_dropped", entity=item)
            continue
    return out


async def post_out(
    session: AsyncSession,
    post: Post,
    context: ViewerContext,
    *,
    author_brief: UserBrief | None = None,
    hashtags: list[str] | None = None,
    explanation: ScoreExplanation | None = None,
    collaborators: list[UserBrief] | None = None,
    audio_tracks: dict[uuid.UUID, AudioTrackOut] | None = None,
) -> PostOut:
    author = author_brief or await user_brief(session, post.author)

    media_items: list[PostMediaOut] = []
    for item in post.media_items:
        serialised = await media_out(item.media)
        if serialised is None:
            continue
        media_items.append(
            PostMediaOut(position=item.position, alt_text=item.alt_text, media=serialised)
        )

    location = None
    if post.location_lat is not None and post.location_lng is not None:
        location = GeoPoint(lat=post.location_lat, lng=post.location_lng, name=post.location_name)

    # Audio tracks arrive pre-loaded from ``posts_out``; the fallback single fetch only runs for
    # the detail endpoint, which serialises exactly one post.
    audio: AudioTrackOut | None = None
    if post.audio_track_id is not None:
        if audio_tracks is not None:
            audio = audio_tracks.get(post.audio_track_id)
        else:
            from app.models import AudioTrack

            track = await session.get(AudioTrack, post.audio_track_id)
            if track is not None:
                audio = _audio_out(track)

    # A creator who hides like counts still sees their own.
    show_likes = not post.hide_like_count or (
        context.viewer_id is not None and context.viewer_id == post.author_id
    )

    return PostOut(
        id=post.id,
        kind=str(post.kind),
        author=author,
        caption=post.caption,
        caption_entities=entities_out(post.caption_entities),
        media=media_items,
        location=location,
        visibility=str(post.visibility),
        counters=PostCounters(
            likes=post.like_count if show_likes else 0,
            comments=post.comment_count,
            saves=post.save_count,
            shares=post.share_count,
            views=post.view_count,
        ),
        viewer=context.state_for_post(post),
        hashtags=(
            hashtags if hashtags is not None else [link.hashtag.tag for link in post.hashtag_links]
        ),
        collaborators=collaborators or [],
        audio=audio,
        comments_enabled=post.comments_enabled,
        hide_like_count=post.hide_like_count,
        is_pinned=post.is_pinned,
        is_sensitive=post.is_sensitive,
        is_ad=post.is_ad,
        remix_of_id=post.remix_of_id,
        created_at=post.created_at,
        published_at=post.published_at,
        edited_at=post.edited_at,
        explanation=explanation,
    )


async def posts_out(
    session: AsyncSession,
    posts: Sequence[Post],
    viewer: User | None,
    *,
    explanations: dict[uuid.UUID, ScoreExplanation] | None = None,
) -> list[PostOut]:
    """Serialise a page of posts with a bounded number of queries."""
    if not posts:
        return []

    context = await build_viewer_context(
        session,
        viewer,
        post_ids=[p.id for p in posts],
        author_ids=[p.author_id for p in posts],
    )
    briefs = await user_briefs(session, [p.author for p in posts])

    collaborator_rows = await session.execute(
        select(PostCollaborator.post_id, User)
        .join(User, User.id == PostCollaborator.user_id)
        .where(
            PostCollaborator.post_id.in_([p.id for p in posts]),
            PostCollaborator.accepted.is_(True),
        )
    )
    collaborators_by_post: dict[uuid.UUID, list[User]] = {}
    for post_id, user in collaborator_rows.all():
        collaborators_by_post.setdefault(post_id, []).append(user)

    collaborator_briefs = await user_briefs(
        session, [u for users in collaborators_by_post.values() for u in users]
    )

    # One query for every audio track on the page — reels used to cost one lookup each, which
    # made the query count grow linearly with page size.
    audio_ids = {p.audio_track_id for p in posts if p.audio_track_id}
    audio_tracks: dict[uuid.UUID, AudioTrackOut] = {}
    if audio_ids:
        from app.models import AudioTrack

        track_rows = await session.execute(select(AudioTrack).where(AudioTrack.id.in_(audio_ids)))
        audio_tracks = {track.id: _audio_out(track) for track in track_rows.scalars().all()}

    out: list[PostOut] = []
    for post in posts:
        out.append(
            await post_out(
                session,
                post,
                context,
                author_brief=briefs.get(post.author_id),
                explanation=(explanations or {}).get(post.id),
                audio_tracks=audio_tracks,
                collaborators=[
                    collaborator_briefs[u.id]
                    for u in collaborators_by_post.get(post.id, [])
                    if u.id in collaborator_briefs
                ],
            )
        )
    return out


# --------------------------------------------------------------------- comments
async def comments_out(
    session: AsyncSession,
    comments: Sequence[Comment],
    viewer: User | None,
    *,
    replies_by_parent: dict[uuid.UUID, list[Comment]] | None = None,
) -> list[CommentOut]:
    if not comments:
        return []

    replies_by_parent = replies_by_parent or {}
    all_comments = list(comments) + [c for group in replies_by_parent.values() for c in group]

    author_ids = {c.author_id for c in all_comments}
    author_rows = await session.execute(select(User).where(User.id.in_(author_ids)))
    authors = list(author_rows.scalars().all())
    briefs = await user_briefs(session, authors)

    context = await build_viewer_context(
        session,
        viewer,
        comment_ids=[c.id for c in all_comments],
        author_ids=list(author_ids),
    )

    def build(comment: Comment, nested: list[CommentOut]) -> CommentOut:
        return CommentOut(
            id=comment.id,
            post_id=comment.post_id,
            author=briefs[comment.author_id],
            body=comment.body,
            entities=entities_out(comment.entities),
            parent_id=comment.parent_id,
            depth=comment.depth,
            like_count=comment.like_count,
            reply_count=comment.reply_count,
            is_pinned=comment.is_pinned,
            state=str(comment.state),
            viewer_liked=comment.id in context.liked_comments,
            replies=nested,
            created_at=comment.created_at,
            edited_at=comment.edited_at,
        )

    return [
        build(comment, [build(reply, []) for reply in replies_by_parent.get(comment.id, [])])
        for comment in comments
        if comment.author_id in briefs
    ]


# --------------------------------------------------------------------- stories
async def story_out(
    session: AsyncSession,
    story: Story,
    viewer: User,
    context: ViewerContext,
    *,
    author_brief: UserBrief | None = None,
    stickers: list[StickerOut] | None = None,
) -> StoryOut:
    if author_brief is not None:
        author = author_brief
    else:
        author_row = await session.get(User, story.author_id)
        if author_row is None:
            # A story outliving its author means the deletion job has not caught up yet.
            raise NotFound("Story author no longer exists")
        author = await user_brief(session, author_row)
    media = await media_out(await session.get(Media, story.media_id))
    is_author = story.author_id == viewer.id

    return StoryOut(
        id=story.id,
        author=author,
        media=media,  # type: ignore[arg-type]
        caption=story.caption,
        visibility=str(story.visibility),
        duration_seconds=story.duration_seconds,
        stickers=stickers or [],
        view_count=story.view_count if is_author else 0,
        reaction_count=story.reaction_count if is_author else 0,
        viewer_seen=story.id in context.seen_stories,
        allow_replies=story.allow_replies,
        created_at=story.created_at,
        expires_at=story.expires_at,
    )
