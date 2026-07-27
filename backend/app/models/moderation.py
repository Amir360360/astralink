"""Reports, moderation actions, appeals and the audit log.

The audit log is append-only: no update or delete path exists in the application. That is the
whole point — a log an operator can edit is not evidence.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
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
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import GUID, Base, JSONBOrJSON, TimestampMixin, UUIDPrimaryKey, string_enum
from app.models.enums import (
    AppealState,
    ModerationVerdict,
    ReportReason,
    ReportState,
    ReportTarget,
)


class Report(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "reports"

    reporter_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    target_type: Mapped[ReportTarget] = mapped_column(
        string_enum(ReportTarget, "report_target"), nullable=False
    )
    target_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    target_owner_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    reason: Mapped[ReportReason] = mapped_column(
        string_enum(ReportReason, "report_reason"), nullable=False
    )
    details: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[ReportState] = mapped_column(
        string_enum(ReportState, "report_state"), nullable=False, default=ReportState.OPEN
    )
    # Priority is derived: automated scores, reporter trust and report volume.
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    automated_score: Mapped[float | None] = mapped_column(Float)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    assigned_to_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)

    __table_args__ = (
        # One report per reporter per target: re-reporting bumps duplicate_count instead.
        UniqueConstraint("reporter_id", "target_type", "target_id", name="uq_report_once"),
        # The moderation queue: open reports, highest priority first.
        Index(
            "ix_reports_queue",
            "priority",
            "created_at",
            postgresql_where=text("state IN ('open', 'triaged', 'escalated')"),
        ),
        Index("ix_reports_target", "target_type", "target_id"),
    )


class ModerationAction(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "moderation_actions"

    report_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("reports.id", ondelete="SET NULL"), index=True
    )
    moderator_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    subject_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    target_type: Mapped[ReportTarget | None] = mapped_column(
        string_enum(ReportTarget, "action_target")
    )
    target_id: Mapped[uuid.UUID | None] = mapped_column(GUID())

    verdict: Mapped[ModerationVerdict] = mapped_column(
        string_enum(ModerationVerdict, "moderation_verdict"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_automated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Appeal(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "appeals"

    action_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("moderation_actions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[AppealState] = mapped_column(
        string_enum(AppealState, "appeal_state"), nullable=False, default=AppealState.PENDING
    )
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str] = mapped_column(Text, nullable=False, default="")

    __table_args__ = (UniqueConstraint("action_id", "user_id", name="uq_appeal_once"),)


class AuditLog(Base, UUIDPrimaryKey):
    """Append-only record of privileged and security-relevant actions."""

    __tablename__ = "audit_logs"

    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    actor_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[uuid.UUID | None] = mapped_column(GUID())
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    user_agent: Mapped[str] = mapped_column(String(384), nullable=False, default="")
    request_id: Mapped[str | None] = mapped_column(String(32))
    changes: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_audit_logs_action_created", "action", "created_at"),
        Index("ix_audit_logs_target", "target_type", "target_id"),
    )


class FeatureFlag(Base, UUIDPrimaryKey, TimestampMixin):
    """Runtime configuration: kill switches, percentage rollouts and ranking weights.

    ``payload`` lets a flag carry data, which is how feed weights are retuned without a
    deploy (ARCHITECTURE §4).
    """

    __tablename__ = "feature_flags"

    key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rollout_percentage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    allowlist_user_ids: Mapped[list[str]] = mapped_column(JSONBOrJSON, nullable=False, default=list)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
