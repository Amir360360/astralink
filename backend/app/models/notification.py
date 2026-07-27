"""Notifications.

Notifications are *batched at read time*, not at write time. Every event writes a row; the
API groups rows that share ``(kind, target_type, target_id)`` inside a time window into
"Ali and 12 others liked your photo". Writing pre-batched rows would mean rewriting history
every time a 13th person likes something.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import GUID, Base, JSONBOrJSON, TimestampMixin, UUIDPrimaryKey, string_enum
from app.models.enums import NotificationKind


class Notification(Base, UUIDPrimaryKey):
    __tablename__ = "notifications"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE")
    )
    kind: Mapped[NotificationKind] = mapped_column(
        string_enum(NotificationKind, "notification_kind"), nullable=False
    )

    # The thing the notification is about, used as the batching key.
    target_type: Mapped[str | None] = mapped_column(String(24))
    target_id: Mapped[uuid.UUID | None] = mapped_column(GUID())

    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)
    deep_link: Mapped[str | None] = mapped_column(String(512))

    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    push_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    email_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        # The notification centre: newest first for one user.
        Index("ix_notifications_user_created", "user_id", "created_at"),
        # Unread badge count: a partial index means COUNT touches only unread rows.
        Index(
            "ix_notifications_user_unread",
            "user_id",
            postgresql_where=text("read_at IS NULL"),
        ),
        # Batching key.
        Index(
            "ix_notifications_batch", "user_id", "kind", "target_type", "target_id", "created_at"
        ),
    )


class Announcement(Base, UUIDPrimaryKey, TimestampMixin):
    """Staff broadcast, fanned out to notifications by a worker."""

    __tablename__ = "announcements"

    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    audience: Mapped[str] = mapped_column(String(32), nullable=False, default="all")
    locale: Mapped[str | None] = mapped_column(String(8))
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_dismissible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
