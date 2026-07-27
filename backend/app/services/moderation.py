"""Moderation: reports, automated scoring, enforcement and appeals.

Queue priority is computed rather than chosen, from three signals:

* **Severity** of the reported reason — self-harm outranks spam, always.
* **Reporter trust** — a reporter whose past reports were upheld counts for more, which makes
  mass-report brigading much less effective.
* **Duplicate volume** — many independent reports on one item raise it.

The automated NSFW/spam scorer is an explicit **hook**, not a model. It is a deterministic
heuristic with the right interface, so plugging in a real classifier means replacing one
function. Pretending otherwise would be dishonest — see ROADMAP.
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta

from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import Conflict, NotFound
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models import (
    AccountStatus,
    Appeal,
    AppealState,
    Chat,
    Comment,
    CommentState,
    Message,
    MessageState,
    ModerationAction,
    ModerationVerdict,
    NotificationKind,
    Post,
    PostState,
    Report,
    ReportReason,
    ReportState,
    ReportTarget,
    Story,
    User,
)
from app.services import audit, cache, notifier

logger = get_logger("moderation")

SEVERITY: dict[ReportReason, int] = {
    ReportReason.SELF_HARM: 100,
    ReportReason.ILLEGAL: 95,
    ReportReason.VIOLENCE: 90,
    ReportReason.HATE_SPEECH: 85,
    ReportReason.HARASSMENT: 75,
    ReportReason.NUDITY: 70,
    ReportReason.IMPERSONATION: 60,
    ReportReason.MISINFORMATION: 50,
    ReportReason.INTELLECTUAL_PROPERTY: 45,
    ReportReason.SPAM: 30,
    ReportReason.OTHER: 20,
}

SPAM_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:free|earn|win)\s+(?:\$|£|€)?\s*\d{2,}", re.IGNORECASE),
    re.compile(r"(?:click|tap)\s+(?:here|link)\s+(?:now|below)", re.IGNORECASE),
    re.compile(r"(?:t\.me|bit\.ly|tinyurl)/\S+", re.IGNORECASE),
    re.compile(r"(?:crypto|forex|binary\s+option)\s+(?:signal|profit|invest)", re.IGNORECASE),
    re.compile(r"(?:follow|dm)\s+(?:for|me)\s+(?:free|f4f|followback)", re.IGNORECASE),
)


def spam_score(body: str) -> float:
    """Heuristic spam likelihood in 0..1.

    Deliberately transparent: pattern hits, URL density, and shouting. It catches the obvious
    cases and is honest about being a placeholder for a trained classifier.
    """
    if not body.strip():
        return 0.0

    score = 0.0
    for pattern in SPAM_PATTERNS:
        if pattern.search(body):
            score += 0.28

    words = body.split()
    if words:
        url_ratio = sum(1 for word in words if word.startswith(("http://", "https://"))) / len(
            words
        )
        score += min(0.3, url_ratio * 1.5)

    letters = [ch for ch in body if ch.isalpha()]
    if len(letters) > 20:
        shouting = sum(1 for ch in letters if ch.isupper()) / len(letters)
        if shouting > 0.7:
            score += 0.2

    if len(set(words)) < len(words) / 3 and len(words) > 12:
        score += 0.15  # heavy repetition

    return round(min(1.0, score), 4)


def nsfw_score_stub(mime_type: str, dimensions: tuple[int | None, int | None]) -> float:
    """Placeholder NSFW scorer.

    Returns a neutral 0.0 — it has the right signature and call sites, and a real model drops in
    here. Reporting a fabricated confidence would be worse than reporting none. See ROADMAP.
    """
    return 0.0


async def reporter_trust(session: AsyncSession, reporter_id: uuid.UUID | None) -> float:
    """Multiplier in 0.5..1.5 based on the reporter's history of upheld reports."""
    if reporter_id is None:
        return 0.8
    total = await session.scalar(
        select(func.count()).select_from(Report).where(Report.reporter_id == reporter_id)
    )
    if not total:
        return 1.0
    upheld = await session.scalar(
        select(func.count())
        .select_from(Report)
        .where(Report.reporter_id == reporter_id, Report.state == ReportState.ACTIONED)
    )
    ratio = (upheld or 0) / total
    return round(0.5 + ratio, 3)


async def create_report(
    session: AsyncSession,
    reporter: User,
    *,
    target_type: ReportTarget,
    target_id: uuid.UUID,
    reason: ReportReason,
    details: str = "",
) -> Report:
    owner_id, snapshot = await _resolve_target(session, target_type, target_id)

    existing = await session.execute(
        select(Report).where(
            Report.reporter_id == reporter.id,
            Report.target_type == target_type,
            Report.target_id == target_id,
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise Conflict("You have already reported this")

    # Bump the duplicate counter on every open report for the same target, so the queue sees
    # the aggregate volume rather than one row per reporter.
    await session.execute(
        update(Report)
        .where(
            Report.target_type == target_type,
            Report.target_id == target_id,
            Report.state.in_([ReportState.OPEN, ReportState.TRIAGED]),
        )
        .values(duplicate_count=Report.duplicate_count + 1)
    )

    trust = await reporter_trust(session, reporter.id)
    automated = spam_score(snapshot.get("text", ""))
    duplicates = await session.scalar(
        select(func.count())
        .select_from(Report)
        .where(Report.target_type == target_type, Report.target_id == target_id)
    )

    priority = int(
        SEVERITY.get(reason, 20) * trust + min(30, int(duplicates or 0) * 3) + automated * 25
    )

    report = Report(
        reporter_id=reporter.id,
        target_type=target_type,
        target_id=target_id,
        target_owner_id=owner_id,
        reason=reason,
        details=details[:2000],
        priority=priority,
        automated_score=automated,
        duplicate_count=int(duplicates or 0) + 1,
        snapshot=snapshot,
    )
    session.add(report)
    await session.flush()

    logger.info(
        "moderation.report_created",
        report_id=str(report.id),
        target=f"{target_type}:{target_id}",
        priority=priority,
    )
    await audit.record(
        session,
        actor_id=reporter.id,
        action="moderation.reported",
        target_type=str(target_type),
        target_id=target_id,
    )
    return report


async def _resolve_target(
    session: AsyncSession, target_type: ReportTarget, target_id: uuid.UUID
) -> tuple[uuid.UUID | None, dict]:
    """Load the reported object's owner and a content snapshot.

    The snapshot matters: content can be edited or deleted between the report and the review, and
    a moderator needs to see what was actually reported.
    """
    if target_type == ReportTarget.POST:
        post = await session.get(Post, target_id)
        if post is None:
            raise NotFound("Post not found")
        return post.author_id, {"text": post.caption, "kind": str(post.kind)}
    if target_type == ReportTarget.COMMENT:
        comment = await session.get(Comment, target_id)
        if comment is None:
            raise NotFound("Comment not found")
        return comment.author_id, {"text": comment.body, "post_id": str(comment.post_id)}
    if target_type == ReportTarget.MESSAGE:
        message = await session.get(Message, target_id)
        if message is None:
            raise NotFound("Message not found")
        return message.sender_id, {"text": message.body, "chat_id": str(message.chat_id)}
    if target_type == ReportTarget.STORY:
        story = await session.get(Story, target_id)
        if story is None:
            raise NotFound("Story not found")
        return story.author_id, {"text": story.caption}
    if target_type == ReportTarget.USER:
        user = await session.get(User, target_id)
        if user is None:
            raise NotFound("User not found")
        return user.id, {"text": user.bio, "username": user.username}
    if target_type in (ReportTarget.CHAT, ReportTarget.CHANNEL):
        chat = await session.get(Chat, target_id)
        if chat is None:
            raise NotFound("Chat not found")
        return chat.creator_id, {"text": f"{chat.title}\n{chat.about}", "kind": str(chat.kind)}
    raise NotFound("Unknown report target")


def queue_query(*, state: ReportState | None = None, reason: ReportReason | None = None) -> Select:
    """Priority-ordered moderation queue."""
    query = select(Report).order_by(Report.priority.desc(), Report.created_at.asc())
    if state is not None:
        query = query.where(Report.state == state)
    else:
        query = query.where(
            Report.state.in_([ReportState.OPEN, ReportState.TRIAGED, ReportState.ESCALATED])
        )
    if reason is not None:
        query = query.where(Report.reason == reason)
    return query


async def resolve_report(
    session: AsyncSession,
    report: Report,
    moderator: User,
    *,
    verdict: ModerationVerdict,
    note: str = "",
    suspension_days: int | None = None,
) -> ModerationAction:
    """Apply a verdict, record the action, notify the subject."""
    report.state = (
        ReportState.DISMISSED if verdict == ModerationVerdict.NO_ACTION else ReportState.ACTIONED
    )
    report.resolved_at = utcnow()
    report.resolution_note = note[:2000]
    report.assigned_to_id = moderator.id

    action = ModerationAction(
        report_id=report.id,
        moderator_id=moderator.id,
        subject_user_id=report.target_owner_id,
        target_type=report.target_type,
        target_id=report.target_id,
        verdict=verdict,
        reason=note[:2000],
        expires_at=utcnow() + timedelta(days=suspension_days) if suspension_days else None,
    )
    session.add(action)

    await _enforce(session, report, verdict, suspension_days)

    if report.target_owner_id is not None and verdict != ModerationVerdict.NO_ACTION:
        await notifier.create(
            session,
            user_id=report.target_owner_id,
            kind=NotificationKind.MODERATION,
            target_type=str(report.target_type),
            target_id=report.target_id,
            body=_verdict_message(verdict),
            deep_link="/settings/account-status",
        )

    await audit.record(
        session,
        actor_id=moderator.id,
        action="moderation.resolved",
        target_type=str(report.target_type),
        target_id=report.target_id,
        changes={"verdict": str(verdict), "report_id": str(report.id)},
    )
    await session.flush()
    return action


def _verdict_message(verdict: ModerationVerdict) -> str:
    return {
        ModerationVerdict.WARNING: "Your content received a warning for breaking our rules",
        ModerationVerdict.CONTENT_REMOVED: "Your content was removed for breaking our rules",
        ModerationVerdict.CONTENT_LIMITED: "Your content's distribution has been limited",
        ModerationVerdict.SHADOW_BAN: "Your account's reach has been limited",
        ModerationVerdict.TEMP_SUSPENSION: "Your account has been temporarily suspended",
        ModerationVerdict.PERMANENT_BAN: "Your account has been permanently suspended",
    }.get(verdict, "There is an update about your content")


async def _enforce(
    session: AsyncSession,
    report: Report,
    verdict: ModerationVerdict,
    suspension_days: int | None,
) -> None:
    """Carry out the verdict against the content and/or the account."""
    if verdict in (ModerationVerdict.CONTENT_REMOVED, ModerationVerdict.CONTENT_LIMITED):
        await _act_on_content(session, report, limited=verdict == ModerationVerdict.CONTENT_LIMITED)

    if report.target_owner_id is None:
        return
    subject = await session.get(User, report.target_owner_id)
    if subject is None:
        return

    if verdict == ModerationVerdict.WARNING:
        subject.strike_count += 1
        subject.trust_score = max(0.0, subject.trust_score - 0.1)
    elif verdict == ModerationVerdict.SHADOW_BAN:
        subject.status = AccountStatus.SHADOW_BANNED
        subject.strike_count += 1
    elif verdict == ModerationVerdict.TEMP_SUSPENSION:
        subject.status = AccountStatus.SUSPENDED
        subject.suspended_until = utcnow() + timedelta(days=suspension_days or 7)
        subject.strike_count += 1
    elif verdict == ModerationVerdict.PERMANENT_BAN:
        subject.status = AccountStatus.SUSPENDED
        subject.suspended_until = None
        subject.strike_count += 1
        from app.services.auth import revoke_all_sessions

        await revoke_all_sessions(session, subject)

    await cache.invalidate_user(subject.id, subject.username)


async def _act_on_content(session: AsyncSession, report: Report, *, limited: bool) -> None:
    if report.target_type == ReportTarget.POST:
        post = await session.get(Post, report.target_id)
        if post is not None:
            if limited:
                post.is_sensitive = True
                post.engagement_score = 0.0
            else:
                post.soft_delete()
                post.state = PostState.REMOVED
            await cache.invalidate_post(post.id)
    elif report.target_type == ReportTarget.COMMENT:
        comment = await session.get(Comment, report.target_id)
        if comment is not None:
            comment.state = CommentState.HIDDEN if limited else CommentState.REMOVED
            if not limited:
                comment.soft_delete()
    elif report.target_type == ReportTarget.MESSAGE:
        message = await session.get(Message, report.target_id)
        if message is not None and not limited:
            message.state = MessageState.DELETED
            message.body = ""
    elif report.target_type == ReportTarget.STORY:
        story = await session.get(Story, report.target_id)
        if story is not None and not limited:
            story.soft_delete()


async def shadow_ban(session: AsyncSession, moderator: User, subject: User) -> ModerationAction:
    """Reduce reach without telling the account.

    Shadow-banning is deliberately quiet: a spammer who knows they are banned makes a new
    account immediately. Their content stays visible to themselves and their existing followers
    but is excluded from explore, search and recommendations.
    """
    subject.status = AccountStatus.SHADOW_BANNED
    action = ModerationAction(
        moderator_id=moderator.id,
        subject_user_id=subject.id,
        target_type=ReportTarget.USER,
        target_id=subject.id,
        verdict=ModerationVerdict.SHADOW_BAN,
        reason="Manual shadow ban",
    )
    session.add(action)
    await cache.invalidate_user(subject.id, subject.username)
    await audit.record(
        session,
        actor_id=moderator.id,
        action="moderation.shadow_banned",
        target_type="user",
        target_id=subject.id,
    )
    return action


async def suspend(
    session: AsyncSession, moderator: User, subject: User, *, days: int | None, reason: str
) -> ModerationAction:
    subject.status = AccountStatus.SUSPENDED
    subject.suspended_until = utcnow() + timedelta(days=days) if days else None
    subject.strike_count += 1

    from app.services.auth import revoke_all_sessions

    await revoke_all_sessions(session, subject)

    action = ModerationAction(
        moderator_id=moderator.id,
        subject_user_id=subject.id,
        target_type=ReportTarget.USER,
        target_id=subject.id,
        verdict=(ModerationVerdict.TEMP_SUSPENSION if days else ModerationVerdict.PERMANENT_BAN),
        reason=reason[:2000],
        expires_at=subject.suspended_until,
    )
    session.add(action)
    await cache.invalidate_user(subject.id, subject.username)
    await audit.record(
        session,
        actor_id=moderator.id,
        action="moderation.suspended",
        target_type="user",
        target_id=subject.id,
        changes={"days": days},
    )
    return action


async def create_appeal(
    session: AsyncSession, user: User, action_id: uuid.UUID, body: str
) -> Appeal:
    action = await session.get(ModerationAction, action_id)
    if action is None or action.subject_user_id != user.id:
        raise NotFound("Moderation action not found")

    existing = await session.execute(
        select(Appeal).where(Appeal.action_id == action_id, Appeal.user_id == user.id)
    )
    if existing.scalar_one_or_none() is not None:
        raise Conflict("You have already appealed this decision")

    appeal = Appeal(action_id=action_id, user_id=user.id, body=body[:4000])
    session.add(appeal)
    await session.flush()
    return appeal


async def decide_appeal(
    session: AsyncSession, appeal: Appeal, reviewer: User, *, uphold: bool, note: str = ""
) -> Appeal:
    appeal.state = AppealState.UPHELD if uphold else AppealState.OVERTURNED
    appeal.reviewer_id = reviewer.id
    appeal.decided_at = utcnow()
    appeal.decision_note = note[:2000]

    if not uphold:
        # Overturned: undo the enforcement.
        action = await session.get(ModerationAction, appeal.action_id)
        if action is not None:
            action.reverted_at = utcnow()
            subject = (
                await session.get(User, action.subject_user_id) if action.subject_user_id else None
            )
            if subject is not None:
                subject.status = AccountStatus.ACTIVE
                subject.suspended_until = None
                subject.strike_count = max(0, subject.strike_count - 1)
                await cache.invalidate_user(subject.id, subject.username)
            if action.target_type == ReportTarget.POST and action.target_id:
                post = await session.get(Post, action.target_id)
                if post is not None:
                    post.deleted_at = None
                    post.state = PostState.PUBLISHED
                    await cache.invalidate_post(post.id)

    await audit.record(
        session,
        actor_id=reviewer.id,
        action="moderation.appeal_decided",
        target_type="appeal",
        target_id=appeal.id,
        changes={"upheld": uphold},
    )
    return appeal


async def auto_flag_content(
    session: AsyncSession, *, target_type: ReportTarget, target_id: uuid.UUID, body: str
) -> Report | None:
    """Open a system report when automated scoring crosses the threshold.

    Automated detection files a report for a human rather than acting unilaterally. Machines are
    good at triage and bad at judgement.
    """
    from app.config import settings

    score = spam_score(body)
    if score < settings.SPAM_SCORE_THRESHOLD:
        return None

    owner_id, snapshot = await _resolve_target(session, target_type, target_id)
    report = Report(
        reporter_id=None,
        target_type=target_type,
        target_id=target_id,
        target_owner_id=owner_id,
        reason=ReportReason.SPAM,
        details=f"Automated spam detection (score {score})",
        priority=int(SEVERITY[ReportReason.SPAM] + score * 40),
        automated_score=score,
        snapshot=snapshot,
    )
    session.add(report)
    logger.info("moderation.auto_flagged", target=f"{target_type}:{target_id}", score=score)
    return report
