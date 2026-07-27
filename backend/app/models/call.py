"""Calls: signalling records and the call log.

The server is a *signalling* server: it relays SDP offers/answers and ICE candidates over
WebSocket and records who talked to whom for how long. Media never traverses it — peers
connect directly or through a TURN relay. This is honestly a scaffold in the sense that no
SFU is bundled; see ROADMAP.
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
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import GUID, Base, JSONBOrJSON, TimestampMixin, UUIDPrimaryKey, string_enum
from app.models.enums import CallKind, CallState


class Call(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "calls"

    chat_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("chats.id", ondelete="CASCADE"), index=True
    )
    initiator_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[CallKind] = mapped_column(string_enum(CallKind, "call_kind"), nullable=False)
    state: Mapped[CallState] = mapped_column(
        string_enum(CallState, "call_state"), nullable=False, default=CallState.RINGING
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    end_reason: Mapped[str | None] = mapped_column(String(32))
    is_video: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Diagnostics only: jitter, packet loss, chosen candidate type.
    quality_stats: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)

    participants: Mapped[list[CallParticipant]] = relationship(
        "CallParticipant", back_populates="call", lazy="selectin", cascade="all, delete-orphan"
    )

    __table_args__ = (Index("ix_calls_initiator_created", "initiator_id", "created_at"),)


class CallParticipant(Base, UUIDPrimaryKey):
    __tablename__ = "call_participants"

    call_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("calls.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_muted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_video_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    answered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    call: Mapped[Call] = relationship("Call", back_populates="participants")

    __table_args__ = (
        UniqueConstraint("call_id", "user_id", name="uq_call_participant"),
        Index("ix_call_participants_user", "user_id", "created_at"),
    )
