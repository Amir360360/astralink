"""Posts, carousels and reels, plus their hashtag/mention/collaborator edges.

One table holds all four content kinds (see ARCHITECTURE D3). The reel feed is a filtered
query over the same rows, so likes, comments, saves and reports need no polymorphism.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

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
from app.models.enums import PostKind, PostState, PostVisibility

if TYPE_CHECKING:
    from app.models.media import Media
    from app.models.user import User


class Post(Base, UUIDPrimaryKey, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "posts"

    author_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[PostKind] = mapped_column(string_enum(PostKind, "post_kind"), nullable=False)
    state: Mapped[PostState] = mapped_column(
        string_enum(PostState, "post_state"), nullable=False, default=PostState.PUBLISHED
    )
    visibility: Mapped[PostVisibility] = mapped_column(
        string_enum(PostVisibility, "post_visibility"),
        nullable=False,
        default=PostVisibility.PUBLIC,
    )

    caption: Mapped[str] = mapped_column(Text, nullable=False, default="")
    caption_entities: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONBOrJSON, nullable=False, default=list
    )
    location_name: Mapped[str | None] = mapped_column(String(160))
    location_lat: Mapped[float | None] = mapped_column(Float)
    location_lng: Mapped[float | None] = mapped_column(Float)

    # ---- reel-specific
    audio_track_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("audio_tracks.id", ondelete="SET NULL"), index=True
    )
    remix_of_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="SET NULL")
    )
    allows_remix: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    repost_of_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="SET NULL")
    )

    # ---- moderation & behaviour flags
    comments_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    hide_like_count: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    nsfw_score: Mapped[float | None] = mapped_column(Float)
    is_ad: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # ---- scheduling & editing
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # ---- denormalised counters
    like_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    comment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    save_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    share_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    view_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    impression_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reach_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # ---- precomputed ranking input, refreshed by the engagement roll-up task
    engagement_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    author: Mapped[User] = relationship(
        "User", back_populates="posts", lazy="joined", foreign_keys=[author_id]
    )
    media_items: Mapped[list[PostMedia]] = relationship(
        "PostMedia",
        back_populates="post",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="PostMedia.position",
    )
    hashtag_links: Mapped[list[PostHashtag]] = relationship(
        "PostHashtag", back_populates="post", lazy="selectin", cascade="all, delete-orphan"
    )

    __table_args__ = (
        # The profile grid and the chronological feed both read (author, created_at DESC)
        # over live published rows only — hence the partial index.
        Index(
            "ix_posts_author_created_live",
            "author_id",
            "created_at",
            postgresql_where=text("deleted_at IS NULL AND state = 'published'"),
        ),
        Index(
            "ix_posts_published_created",
            "created_at",
            postgresql_where=text("deleted_at IS NULL AND state = 'published'"),
        ),
        Index(
            "ix_posts_reels_ranked",
            "engagement_score",
            "created_at",
            postgresql_where=text("deleted_at IS NULL AND kind = 'reel' AND state = 'published'"),
        ),
        Index(
            "ix_posts_scheduled_due",
            "scheduled_at",
            postgresql_where=text("state = 'scheduled'"),
        ),
        Index("ix_posts_kind_created", "kind", "created_at"),
        CheckConstraint("like_count >= 0 AND comment_count >= 0", name="counters_non_negative"),
        CheckConstraint(
            "(location_lat IS NULL) = (location_lng IS NULL)", name="location_pair_complete"
        ),
    )

    @property
    def is_published(self) -> bool:
        return self.state == PostState.PUBLISHED and self.deleted_at is None


class PostMedia(Base, UUIDPrimaryKey, TimestampMixin):
    """Ordered join between a post and its media, so carousels keep their sequence."""

    __tablename__ = "post_medias"

    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    media_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    alt_text: Mapped[str] = mapped_column(Text, nullable=False, default="")

    post: Mapped[Post] = relationship("Post", back_populates="media_items")
    media: Mapped[Media] = relationship("Media", lazy="joined")

    __table_args__ = (
        UniqueConstraint("post_id", "position", name="uq_post_media_position"),
        CheckConstraint("position >= 0 AND position < 10", name="carousel_bounds"),
    )


class Hashtag(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "hashtags"

    tag: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    post_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    recent_post_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    trend_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    is_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    topic_slug: Mapped[str | None] = mapped_column(String(64), index=True)

    __table_args__ = (Index("ix_hashtags_trend", "trend_score", "post_count"),)


class PostHashtag(Base, UUIDPrimaryKey):
    __tablename__ = "post_hashtags"

    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    hashtag_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("hashtags.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    post: Mapped[Post] = relationship("Post", back_populates="hashtag_links")
    hashtag: Mapped[Hashtag] = relationship("Hashtag", lazy="joined")

    __table_args__ = (
        UniqueConstraint("post_id", "hashtag_id", name="uq_post_hashtag"),
        # Hashtag pages page by recency; this index makes that a pure index scan.
        Index("ix_post_hashtags_tag_created", "hashtag_id", "created_at"),
    )


class PostMention(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "post_mentions"

    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    in_caption: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (UniqueConstraint("post_id", "user_id", name="uq_post_mention"),)


class PostCollaborator(Base, UUIDPrimaryKey, TimestampMixin):
    """Co-authored posts. An accepted collaborator sees the post on their own profile grid."""

    __tablename__ = "post_collaborators"

    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    accepted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (UniqueConstraint("post_id", "user_id", name="uq_post_collaborator"),)


class PostEdit(Base, UUIDPrimaryKey, TimestampMixin):
    """Append-only caption history, so "edited" is auditable rather than a rumour."""

    __tablename__ = "post_edits"

    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    editor_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    previous_caption: Mapped[str] = mapped_column(Text, nullable=False, default="")
    previous_alt_texts: Mapped[list[str]] = mapped_column(JSONBOrJSON, nullable=False, default=list)


class PostView(Base, UUIDPrimaryKey):
    """Durable view record. The *unique* count comes from a Redis HyperLogLog; this table
    exists for insights time-series and abuse investigation, and is partition-friendly."""

    __tablename__ = "post_views"

    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    viewer_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="feed")
    watch_seconds: Mapped[float | None] = mapped_column(Float)

    __table_args__ = (Index("ix_post_views_post_created", "post_id", "created_at"),)
