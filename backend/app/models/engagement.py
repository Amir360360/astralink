"""Likes, comments, saves, collections and reposts.

``Like`` is polymorphic over ``(target_type, target_id)`` with a composite unique index. That
index is what makes liking *idempotent*: a duplicate insert violates the constraint, so the
"already liked" case is decided by the database rather than by a read-then-write race in the
application.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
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
from app.models.enums import CommentState, LikeTarget


class Like(Base, UUIDPrimaryKey):
    __tablename__ = "likes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    target_type: Mapped[LikeTarget] = mapped_column(
        string_enum(LikeTarget, "like_target"), nullable=False
    )
    target_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "target_type", "target_id", name="uq_like_once"),
        # "who liked this" list, newest first
        Index("ix_likes_target_created", "target_type", "target_id", "created_at"),
        # "did I like this" and the affinity aggregator
        Index("ix_likes_user_created", "user_id", "created_at"),
    )


class Comment(Base, UUIDPrimaryKey, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "comments"

    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    author_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("comments.id", ondelete="CASCADE"), index=True
    )
    # Denormalised root pointer: a reply's thread can be fetched without a recursive CTE.
    root_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), index=True)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    body: Mapped[str] = mapped_column(Text, nullable=False)
    entities: Mapped[list[dict]] = mapped_column(JSONBOrJSON, nullable=False, default=list)
    state: Mapped[CommentState] = mapped_column(
        string_enum(CommentState, "comment_state"), nullable=False, default=CommentState.VISIBLE
    )
    filtered_reason: Mapped[str | None] = mapped_column(String(64))
    like_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reply_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    parent: Mapped[Comment | None] = relationship(
        "Comment", back_populates="replies", remote_side="Comment.id", lazy="noload"
    )
    replies: Mapped[list[Comment]] = relationship(
        "Comment", back_populates="parent", lazy="noload", cascade="all, delete-orphan"
    )

    __table_args__ = (
        # Top-level comments on a post, newest first, live and visible only.
        Index(
            "ix_comments_post_toplevel",
            "post_id",
            "created_at",
            postgresql_where=text("parent_id IS NULL AND deleted_at IS NULL"),
        ),
        Index(
            "ix_comments_parent_created",
            "parent_id",
            "created_at",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_comments_author_created", "author_id", "created_at"),
        Index(
            "ix_comments_pending_moderation",
            "post_id",
            postgresql_where=text("state = 'pending'"),
        ),
        CheckConstraint("depth >= 0 AND depth <= 2", name="comment_max_depth"),
        CheckConstraint("char_length(body) > 0", name="comment_not_empty"),
    )


class Collection(Base, UUIDPrimaryKey, TimestampMixin):
    """A named group of saved posts."""

    __tablename__ = "collections"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="SET NULL")
    )
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_collection_name"),)


class Save(Base, UUIDPrimaryKey):
    __tablename__ = "saves"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    collection_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("collections.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "post_id", name="uq_save_once"),
        Index("ix_saves_user_created", "user_id", "created_at"),
    )


class Share(Base, UUIDPrimaryKey):
    """A share event: to a chat, to a story, or copied externally. Feeds the ranker and
    the creator's insights."""

    __tablename__ = "shares"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    destination: Mapped[str] = mapped_column(String(24), nullable=False, default="chat")
    destination_id: Mapped[uuid.UUID | None] = mapped_column(GUID())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SeenPost(Base, UUIDPrimaryKey):
    """Which posts a viewer has already seen, so the ranker can penalise repeats.

    Rows are pruned after ``AFFINITY_WINDOW_DAYS`` by the cleanup beat task; the hot copy
    lives in a Redis set per user.
    """

    __tablename__ = "seen_posts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    seen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "post_id", name="uq_seen_once"),
        Index("ix_seen_posts_user_created", "user_id", "created_at"),
    )


class FeedEntry(Base, UUIDPrimaryKey):
    """Materialised timeline row, written by push-on-write fan-out.

    ``score`` is computed at fan-out time from author affinity and recency, then decayed on
    read. Storing it means the read path is an index scan on ``(user_id, score DESC)`` with no
    per-row computation at all.
    """

    __tablename__ = "feed_entries"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
    )
    author_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    score: Mapped[float] = mapped_column(nullable=False, default=0.0)
    reason: Mapped[str] = mapped_column(String(24), nullable=False, default="following")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "post_id", name="uq_feed_entry"),
        # The single most important index in the application.
        Index("ix_feed_entries_user_score", "user_id", "score", "post_id"),
        Index("ix_feed_entries_user_created", "user_id", "created_at"),
    )
