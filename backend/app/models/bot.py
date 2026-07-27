"""Bots: registry, commands, webhook configuration and the polling update queue."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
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

from app.db.base import GUID, Base, JSONBOrJSON, TimestampMixin, UUIDPrimaryKey


class Bot(Base, UUIDPrimaryKey, TimestampMixin):
    """A bot is backed by a real ``User`` row with ``is_bot = true``.

    That way a bot can be a chat member, send messages, and be mentioned without a parallel
    identity system — every code path that handles a sender already handles bots.
    """

    __tablename__ = "bots"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    token_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    webhook_url: Mapped[str | None] = mapped_column(String(512))
    webhook_secret: Mapped[str | None] = mapped_column(String(64))
    webhook_failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    webhook_disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    can_join_groups: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    can_read_all_group_messages: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    supports_inline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=60)

    commands: Mapped[list[BotCommand]] = relationship(
        "BotCommand", back_populates="bot", lazy="selectin", cascade="all, delete-orphan"
    )

    @property
    def uses_webhook(self) -> bool:
        return bool(self.webhook_url) and self.webhook_disabled_at is None


class BotCommand(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "bot_commands"

    bot_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("bots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    command: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    scope: Mapped[str] = mapped_column(String(24), nullable=False, default="default")

    bot: Mapped[Bot] = relationship("Bot", back_populates="commands")

    __table_args__ = (UniqueConstraint("bot_id", "command", "scope", name="uq_bot_command"),)


class BotUpdate(Base, UUIDPrimaryKey):
    """Durable queue for polling bots.

    Webhook bots get an HTTP POST from a worker; polling bots read from here with
    ``GET /bots/updates``, acknowledging by offset. Rows are pruned after 24 hours.
    """

    __tablename__ = "bot_updates"

    bot_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("bots.id", ondelete="CASCADE"), nullable=False
    )
    update_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index(
            "ix_bot_updates_pending",
            "bot_id",
            "created_at",
            postgresql_where=text("acknowledged_at IS NULL"),
        ),
    )
