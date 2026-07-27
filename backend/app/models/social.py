"""The social graph: follows, follow requests, blocks, mutes and restrictions.

Blocks and mutes are enforced at the *query layer* (``services/visibility.py``), not by
filtering in Python after the fact. Filtering late is how blocked content leaks into a
response through some path nobody remembered to patch.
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
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import GUID, Base, TimestampMixin, UUIDPrimaryKey, string_enum
from app.models.enums import FollowState, MuteScope


class Follow(Base, UUIDPrimaryKey, TimestampMixin):
    """A directed edge ``follower_id → followee_id``.

    Pending edges (private accounts) live in the same table with ``state='pending'`` so
    accepting a request is a single UPDATE rather than a delete-and-insert across tables.
    """

    __tablename__ = "follows"

    follower_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    followee_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    state: Mapped[FollowState] = mapped_column(
        string_enum(FollowState, "follow_state"), nullable=False, default=FollowState.ACTIVE
    )
    notify_posts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notify_stories: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("follower_id", "followee_id", name="uq_follow_edge"),
        # Followee-side lookups drive fan-out; follower-side drives "who do I follow".
        Index(
            "ix_follows_followee_active",
            "followee_id",
            "created_at",
            postgresql_where=text("state = 'active'"),
        ),
        Index(
            "ix_follows_follower_active",
            "follower_id",
            "created_at",
            postgresql_where=text("state = 'active'"),
        ),
        Index(
            "ix_follows_pending",
            "followee_id",
            "created_at",
            postgresql_where=text("state = 'pending'"),
        ),
        CheckConstraint("follower_id <> followee_id", name="no_self_follow"),
    )


class Block(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "blocks"

    blocker_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    blocked_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("blocker_id", "blocked_id", name="uq_block_edge"),
        Index("ix_blocks_blocked", "blocked_id"),
        CheckConstraint("blocker_id <> blocked_id", name="no_self_block"),
    )


class Mute(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "mutes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    muted_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    scope: Mapped[MuteScope] = mapped_column(
        string_enum(MuteScope, "mute_scope"), nullable=False, default=MuteScope.ALL
    )

    __table_args__ = (
        UniqueConstraint("user_id", "muted_id", name="uq_mute_edge"),
        CheckConstraint("user_id <> muted_id", name="no_self_mute"),
    )


class Restriction(Base, UUIDPrimaryKey, TimestampMixin):
    """Instagram-style "restrict": the other party can still comment, but their comments
    are only visible to themselves until the restricting user approves each one."""

    __tablename__ = "restrictions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    restricted_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_id", "restricted_id", name="uq_restriction_edge"),
        CheckConstraint("user_id <> restricted_id", name="no_self_restrict"),
    )


class AffinityEdge(Base, UUIDPrimaryKey, TimestampMixin):
    """Rolling interaction weight between two users, feeding the feed ranker.

    Maintained by ``services/affinity.py``: every like, comment, DM, profile visit and story
    view bumps ``score`` with a decay applied on read. Kept in PostgreSQL (not only Redis) so
    the signal survives a cache flush — Redis holds a hot copy.
    """

    __tablename__ = "affinity_edges"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    target_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    score: Mapped[float] = mapped_column(nullable=False, default=0.0)
    interaction_count: Mapped[int] = mapped_column(nullable=False, default=0)
    last_interaction_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_signal: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        UniqueConstraint("user_id", "target_id", name="uq_affinity_edge"),
        Index("ix_affinity_user_score", "user_id", "score"),
    )
