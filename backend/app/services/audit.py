"""Audit logging.

Append-only by construction: this module offers ``record`` and ``query``, and nothing that
updates or deletes. Writes join the caller's transaction, so an audit entry cannot survive a
rolled-back action, and a committed action cannot lack its entry.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import request_id_ctx
from app.db.base import utcnow
from app.models import AuditLog


async def record(
    session: AsyncSession,
    *,
    action: str,
    actor_id: uuid.UUID | None = None,
    actor_kind: str = "user",
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    ip_address: str = "",
    user_agent: str = "",
    changes: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor_id=actor_id,
        actor_kind=actor_kind,
        action=action,
        target_type=target_type,
        target_id=target_id,
        ip_address=ip_address[:64],
        user_agent=user_agent[:384],
        request_id=request_id_ctx.get()[:32],
        changes=changes or {},
        created_at=utcnow(),
    )
    session.add(entry)
    return entry


def query(
    *,
    actor_id: uuid.UUID | None = None,
    action: str | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
) -> Select:
    statement = select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    if actor_id is not None:
        statement = statement.where(AuditLog.actor_id == actor_id)
    if action:
        statement = statement.where(AuditLog.action == action)
    if target_type:
        statement = statement.where(AuditLog.target_type == target_type)
    if target_id is not None:
        statement = statement.where(AuditLog.target_id == target_id)
    return statement


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Minimal ``{field: [old, new]}`` diff, so the log records the change not the whole row."""
    changed: dict[str, Any] = {}
    for key, new_value in after.items():
        old_value = before.get(key)
        if old_value != new_value:
            changed[key] = [old_value, new_value]
    return changed
