"""Stories, their interactive stickers, views and highlights.

Stories expire 24 hours after publication. Expiry is enforced *in the query* via
``expires_at > now()`` rather than by a deletion job, so a late-running cleanup can never
cause an expired story to appear. The cleanup beat task then reclaims storage at leisure.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    GUID,
    Base,
    JSONBOrJSON,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKey,
    string_enum,
)
from app.models.enums import PostVisibility, StickerKind


class Story(Base, UUIDPrimaryKey, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "stories"

    author_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    media_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="CASCADE"), nullable=False
    )
    caption: Mapped[str] = mapped_column(Text, nullable=False, default="")
    visibility: Mapped[PostVisibility] = mapped_column(
        string_enum(PostVisibility, "story_visibility"),
        nullable=False,
        default=PostVisibility.FOLLOWERS,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=5.0)
    allow_replies: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    allow_sharing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    view_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reply_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    stickers: Mapped[list[StorySticker]] = relationship(
        "StorySticker", back_populates="story", lazy="selectin", cascade="all, delete-orphan"
    )

    __table_args__ = (
        # The story tray reads (author, expires_at) over live, unexpired rows.
        Index(
            "ix_stories_author_active",
            "author_id",
            "created_at",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_stories_expires", "expires_at"),
    )

    @property
    def is_expired(self) -> bool:
        from app.db.base import utcnow

        return self.expires_at <= utcnow()


class StorySticker(Base, UUIDPrimaryKey, TimestampMixin):
    """An interactive overlay: poll, question, quiz, slider, mention, link, location, music.

    ``geometry`` holds the normalised (0..1) rect and rotation so every screen size renders
    the sticker in the same place relative to the media, and ``payload`` holds the
    kind-specific configuration (options, correct answer, emoji, URL…).
    """

    __tablename__ = "story_stickers"

    story_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[StickerKind] = mapped_column(
        string_enum(StickerKind, "sticker_kind"), nullable=False
    )
    geometry: Mapped[dict[str, Any]] = mapped_column(
        JSONBOrJSON,
        nullable=False,
        default=lambda: {"x": 0.5, "y": 0.5, "w": 0.6, "h": 0.2, "rotation": 0.0},
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    vote_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    story: Mapped[Story] = relationship("Story", back_populates="stickers")


class StoryStickerVote(Base, UUIDPrimaryKey):
    """One answer to a poll/quiz/slider/question sticker."""

    __tablename__ = "story_sticker_votes"

    sticker_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_stickers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    option_index: Mapped[int | None] = mapped_column(Integer)
    slider_value: Mapped[float | None] = mapped_column(Float)
    text_answer: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("sticker_id", "user_id", name="uq_sticker_vote_once"),
        CheckConstraint(
            "option_index IS NOT NULL OR slider_value IS NOT NULL OR text_answer IS NOT NULL",
            name="vote_has_answer",
        ),
    )


class StoryView(Base, UUIDPrimaryKey):
    __tablename__ = "story_views"

    story_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("stories.id", ondelete="CASCADE"), nullable=False
    )
    viewer_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    reaction_emoji: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("story_id", "viewer_id", name="uq_story_view_once"),
        Index("ix_story_views_story_created", "story_id", "created_at"),
        # "have I seen this author's stories" — drives unseen-first tray ordering.
        Index("ix_story_views_viewer", "viewer_id", "created_at"),
    )


class Highlight(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "highlights"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(64), nullable=False)
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="SET NULL")
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class HighlightItem(Base, UUIDPrimaryKey, TimestampMixin):
    """Highlights outlive the 24-hour window, so they reference the story row directly and
    the cleanup task must not delete a story that a highlight still points at."""

    __tablename__ = "highlight_items"

    highlight_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("highlights.id", ondelete="CASCADE"), nullable=False, index=True
    )
    story_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("stories.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (UniqueConstraint("highlight_id", "story_id", name="uq_highlight_item"),)


class LiveStream(Base, UUIDPrimaryKey, TimestampMixin):
    """Live broadcast record.

    The signalling and chat are real; the media relay is an ingest URL that a real SFU/RTMP
    origin would serve. Flagged honestly as a scaffold in ROADMAP.
    """

    __tablename__ = "live_streams"

    author_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="scheduled")
    ingest_key: Mapped[str] = mapped_column(String(64), nullable=False)
    playback_url: Mapped[str | None] = mapped_column(String(512))
    viewer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    peak_viewer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    heart_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    vod_media_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="SET NULL")
    )
