"""Posts, comments, stories, reels, feed and search schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field, model_validator

from app.config import settings
from app.schemas.common import (
    EntityIn,
    EntityOut,
    GeoPoint,
    MediaOut,
    ORMModel,
    StrictModel,
    UserBrief,
    ViewerState,
)


# --------------------------------------------------------------------- media upload
class UploadIntentRequest(StrictModel):
    kind: str = Field(pattern=r"^(image|video|audio|voice|video_note|gif|file|sticker)$")
    mime_type: str = Field(max_length=96, examples=["image/jpeg"])
    size_bytes: int = Field(gt=0, examples=[1048576])
    filename: str | None = Field(default=None, max_length=255)
    sha256: str | None = Field(default=None, min_length=64, max_length=64)
    width: int | None = Field(default=None, gt=0, le=20000)
    height: int | None = Field(default=None, gt=0, le=20000)
    duration_seconds: float | None = Field(default=None, gt=0)


class UploadIntentResponse(ORMModel):
    media_id: uuid.UUID
    upload_url: str = Field(description="Presigned PUT target. Upload bytes directly here.")
    method: str = "PUT"
    headers: dict[str, str] = Field(default_factory=dict)
    expires_in: int
    chunk_size: int = Field(description="Recommended chunk size for resumable uploads")


class UploadCompleteRequest(StrictModel):
    sha256: str | None = Field(default=None, min_length=64, max_length=64)
    alt_text: str | None = Field(default=None, max_length=1000)


# --------------------------------------------------------------------- posts
class PostMediaIn(StrictModel):
    media_id: uuid.UUID
    alt_text: str = Field(default="", max_length=1000)


class CreatePostRequest(StrictModel):
    kind: str = Field(pattern=r"^(image|carousel|video|reel)$")
    media: list[PostMediaIn] = Field(min_length=1, max_length=settings.MAX_CAROUSEL_ITEMS)
    caption: str = Field(default="", max_length=settings.MAX_CAPTION_LENGTH)
    caption_entities: list[EntityIn] = Field(default_factory=list, max_length=200)
    location: GeoPoint | None = None
    visibility: str = Field(default="public", pattern=r"^(public|followers|close_friends|private)$")
    collaborator_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5)
    comments_enabled: bool = True
    hide_like_count: bool = False
    scheduled_at: datetime | None = Field(
        default=None, description="Publish later. Must be in the future."
    )
    audio_track_id: uuid.UUID | None = None
    remix_of_id: uuid.UUID | None = None
    allows_remix: bool = True
    is_sensitive: bool = False

    @model_validator(mode="after")
    def _check_shape(self) -> CreatePostRequest:
        if self.kind == "carousel" and len(self.media) < 2:
            raise ValueError("A carousel needs at least two media items")
        if self.kind in ("image", "video", "reel") and len(self.media) != 1:
            raise ValueError(f"A {self.kind} post takes exactly one media item")
        return self


class UpdatePostRequest(StrictModel):
    caption: str | None = Field(default=None, max_length=settings.MAX_CAPTION_LENGTH)
    caption_entities: list[EntityIn] | None = Field(default=None, max_length=200)
    location: GeoPoint | None = None
    comments_enabled: bool | None = None
    hide_like_count: bool | None = None
    is_sensitive: bool | None = None
    alt_texts: dict[str, str] | None = Field(
        default=None, description="media_id → alt text, for accessibility fixes after posting"
    )


class PostMediaOut(ORMModel):
    position: int
    alt_text: str = ""
    media: MediaOut


class PostCounters(ORMModel):
    likes: int = 0
    comments: int = 0
    saves: int = 0
    shares: int = 0
    views: int = 0


class AudioTrackOut(ORMModel):
    id: uuid.UUID
    title: str
    artist: str = ""
    duration_seconds: float = 0.0
    is_original: bool = True
    use_count: int = 0
    cover_url: str | None = None


class ScoreExplanation(ORMModel):
    """Returned by ``GET /feed?explain=true``.

    Ranking that cannot be explained cannot be debugged, so the breakdown is a first-class
    part of the API rather than a log line nobody reads.
    """

    total: float
    recency: float
    affinity: float
    engagement: float
    media_type: float
    seen_penalty: float
    reason: str


class PostOut(ORMModel):
    id: uuid.UUID
    kind: str
    author: UserBrief
    caption: str = ""
    caption_entities: list[EntityOut] = Field(default_factory=list)
    media: list[PostMediaOut] = Field(default_factory=list)
    location: GeoPoint | None = None
    visibility: str = "public"
    counters: PostCounters
    viewer: ViewerState = Field(default_factory=ViewerState)
    hashtags: list[str] = Field(default_factory=list)
    collaborators: list[UserBrief] = Field(default_factory=list)
    audio: AudioTrackOut | None = None
    comments_enabled: bool = True
    hide_like_count: bool = False
    is_pinned: bool = False
    is_sensitive: bool = False
    is_ad: bool = False
    remix_of_id: uuid.UUID | None = None
    created_at: datetime
    published_at: datetime | None = None
    edited_at: datetime | None = None
    explanation: ScoreExplanation | None = None


class PostEditOut(ORMModel):
    id: uuid.UUID
    previous_caption: str
    created_at: datetime


# --------------------------------------------------------------------- comments
class CreateCommentRequest(StrictModel):
    body: str = Field(min_length=1, max_length=2200)
    entities: list[EntityIn] = Field(default_factory=list, max_length=100)
    parent_id: uuid.UUID | None = None


class UpdateCommentRequest(StrictModel):
    body: str = Field(min_length=1, max_length=2200)
    entities: list[EntityIn] = Field(default_factory=list, max_length=100)


class CommentOut(ORMModel):
    id: uuid.UUID
    post_id: uuid.UUID
    author: UserBrief
    body: str
    entities: list[EntityOut] = Field(default_factory=list)
    parent_id: uuid.UUID | None = None
    depth: int = 0
    like_count: int = 0
    reply_count: int = 0
    is_pinned: bool = False
    state: str = "visible"
    viewer_liked: bool = False
    replies: list[CommentOut] = Field(
        default_factory=list, description="First few replies, inlined to avoid a second request"
    )
    created_at: datetime
    edited_at: datetime | None = None


class LikeResponse(ORMModel):
    liked: bool
    like_count: int


class SaveRequest(StrictModel):
    collection_id: uuid.UUID | None = None


class CollectionOut(ORMModel):
    id: uuid.UUID
    name: str
    item_count: int = 0
    is_default: bool = False
    cover_url: str | None = None
    created_at: datetime


class CreateCollectionRequest(StrictModel):
    name: str = Field(min_length=1, max_length=64)


class ShareRequest(StrictModel):
    destination: str = Field(pattern=r"^(chat|story|external)$")
    chat_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    message: str = Field(default="", max_length=1000)


# --------------------------------------------------------------------- stories
class StickerIn(StrictModel):
    kind: str = Field(pattern=r"^(poll|question|quiz|slider|mention|link|location|hashtag|music)$")
    geometry: dict[str, float] = Field(
        default_factory=lambda: {"x": 0.5, "y": 0.5, "w": 0.6, "h": 0.2, "rotation": 0.0}
    )
    payload: dict[str, Any] = Field(default_factory=dict)
    target_user_id: uuid.UUID | None = None


class CreateStoryRequest(StrictModel):
    media_id: uuid.UUID
    caption: str = Field(default="", max_length=500)
    visibility: str = Field(default="followers", pattern=r"^(public|followers|close_friends)$")
    duration_seconds: float = Field(default=5.0, ge=1.0, le=60.0)
    allow_replies: bool = True
    allow_sharing: bool = True
    stickers: list[StickerIn] = Field(default_factory=list, max_length=10)


class StickerOut(ORMModel):
    id: uuid.UUID
    kind: str
    geometry: dict[str, float]
    payload: dict[str, Any]
    vote_count: int = 0
    target_user: UserBrief | None = None
    viewer_answer: dict[str, Any] | None = None
    results: dict[str, Any] | None = Field(
        default=None, description="Aggregated results — only returned to the story's author"
    )


class StoryOut(ORMModel):
    id: uuid.UUID
    author: UserBrief
    media: MediaOut
    caption: str = ""
    visibility: str = "followers"
    duration_seconds: float = 5.0
    stickers: list[StickerOut] = Field(default_factory=list)
    view_count: int = 0
    reaction_count: int = 0
    viewer_seen: bool = False
    allow_replies: bool = True
    created_at: datetime
    expires_at: datetime


class StoryTrayItem(ORMModel):
    author: UserBrief
    story_count: int
    unseen_count: int
    has_close_friends_only: bool = False
    latest_at: datetime
    preview_blurhash: str | None = None


class StoryViewerOut(ORMModel):
    user: UserBrief
    reaction_emoji: str | None = None
    created_at: datetime


class StoryReactRequest(StrictModel):
    emoji: str = Field(min_length=1, max_length=16)


class StoryReplyRequest(StrictModel):
    text: str = Field(min_length=1, max_length=1000)


class StoryVoteRequest(StrictModel):
    sticker_id: uuid.UUID
    option_index: int | None = Field(default=None, ge=0, le=9)
    slider_value: float | None = Field(default=None, ge=0, le=1)
    text_answer: str | None = Field(default=None, max_length=280)

    @model_validator(mode="after")
    def _one_answer(self) -> StoryVoteRequest:
        provided = [
            self.option_index is not None,
            self.slider_value is not None,
            bool(self.text_answer),
        ]
        if sum(provided) != 1:
            raise ValueError("Provide exactly one of option_index, slider_value or text_answer")
        return self


class CreateHighlightRequest(StrictModel):
    title: str = Field(min_length=1, max_length=64)
    story_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    cover_media_id: uuid.UUID | None = None


class HighlightOut(ORMModel):
    id: uuid.UUID
    title: str
    item_count: int
    cover_url: str | None = None
    created_at: datetime


# --------------------------------------------------------------------- discovery
class HashtagOut(ORMModel):
    tag: str
    post_count: int
    recent_post_count: int = 0
    trend_score: float = 0.0
    topic_slug: str | None = None


class TrendingHashtag(ORMModel):
    tag: str
    post_count: int
    velocity: float = Field(description="Posts in the last hour ÷ the 24-hour hourly average")
    sample_blurhashes: list[str] = Field(default_factory=list)


class SearchRequest(StrictModel):
    q: str = Field(min_length=1, max_length=128)
    types: list[str] = Field(default_factory=lambda: ["user", "hashtag", "post"])


class SearchResults(ORMModel):
    query: str
    users: list[UserBrief] = Field(default_factory=list)
    hashtags: list[HashtagOut] = Field(default_factory=list)
    posts: list[PostOut] = Field(default_factory=list)
    channels: list[dict[str, Any]] = Field(default_factory=list)
    messages: list[dict[str, Any]] = Field(default_factory=list)
    took_ms: int = 0
    engine: str = Field(description="meilisearch or postgres, depending on availability")


class SeenPostsRequest(StrictModel):
    post_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
