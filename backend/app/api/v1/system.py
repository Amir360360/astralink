"""Notifications, calls, moderation, admin, payments, bots and insights endpoints.

Grouped into one module because each router is small and they share a lot of imports; the
routers themselves stay separate so their paths and tags remain distinct in the OpenAPI schema.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, status
from sqlalchemy import select

from app.config import settings
from app.core.exceptions import BadRequest, NotFound, PermissionDenied
from app.core.pagination import encode_cursor
from app.core.permissions import get_user_or_404
from app.core.rate_limit import limit_write
from app.db.base import utcnow
from app.deps import (
    CurrentBot,
    CurrentUser,
    Pagination,
    SessionDep,
    StaffUser,
    VerifiedUser,
)
from app.models import (
    Appeal,
    AuditLog,
    Bot,
    Call,
    FeatureFlag,
    ModerationVerdict,
    Payment,
    Product,
    Report,
    ReportReason,
    ReportState,
    ReportTarget,
    Subscription,
    User,
)
from app.schemas.common import CountResponse, CursorPage, OkResponse
from app.schemas.messaging import (
    BotCommandIn,
    BotCreatedOut,
    BotOut,
    BotSendMessageRequest,
    BotUpdateOut,
    CallOut,
    CreateBotRequest,
    IceServer,
    MessageOut,
    SetWebhookRequest,
    StartCallRequest,
    UpdateBotRequest,
)
from app.schemas.system import (
    AdminMetrics,
    AdminUserOut,
    AppealOut,
    AuditLogOut,
    CheckoutRequest,
    CheckoutResponse,
    CreateAnnouncementRequest,
    CreateAppealRequest,
    CreateReportRequest,
    EarningsSummary,
    FeatureFlagOut,
    MarkReadRequest,
    NotificationOut,
    NotificationPreferenceItem,
    NotificationPreferencesOut,
    PaymentOut,
    ProductOut,
    PushSubscribeRequest,
    ReportOut,
    ResolveReportRequest,
    SubscriptionOut,
    SuspendUserRequest,
    TipRequest,
    UpdateFeatureFlagRequest,
    UpdatePreferencesRequest,
    VapidKeyResponse,
)
from app.schemas.user import AudienceInsights, InsightsSummary
from app.services import (
    bots as bot_service,
)
from app.services import (
    calls as call_service,
)
from app.services import (
    insights as insights_service,
)
from app.services import (
    moderation as moderation_service,
)
from app.services import (
    notifier,
    serializers,
)
from app.services import (
    payments as payment_service,
)

notifications_router = APIRouter(prefix="/notifications", tags=["notifications"])
calls_router = APIRouter(prefix="/calls", tags=["calls"])
moderation_router = APIRouter(prefix="/moderation", tags=["moderation"])
admin_router = APIRouter(prefix="/admin", tags=["admin"])
payments_router = APIRouter(prefix="/payments", tags=["payments"])
bots_router = APIRouter(prefix="/bots", tags=["bots"])
insights_router = APIRouter(prefix="/insights", tags=["insights"])


# ===================================================================== notifications
@notifications_router.get(
    "",
    response_model=CursorPage[NotificationOut],
    summary="Notification centre (batched)",
    description=(
        "Notifications sharing a kind and target within a time window are collapsed into one "
        "entry, so a viral post produces 'Ali and 47 others liked your photo' rather than 48 rows."
    ),
)
async def list_notifications(
    session: SessionDep, page: Pagination, user: CurrentUser
) -> CursorPage[NotificationOut]:
    before_id = page.cursor_value("i")
    items = await notifier.list_batched(
        session,
        user,
        limit=page.limit,
        before_id=uuid.UUID(before_id) if before_id else None,
    )
    return CursorPage[NotificationOut](
        items=items,
        next_cursor=encode_cursor({"i": str(items[-1].id)}) if len(items) == page.limit else None,
        has_more=len(items) == page.limit,
    )


@notifications_router.get("/unread-count", response_model=CountResponse, summary="Badge count")
async def unread_count(session: SessionDep, user: CurrentUser) -> CountResponse:
    return CountResponse(count=await notifier.unread_count(session, user.id))


@notifications_router.post("/read", response_model=CountResponse, summary="Mark notifications read")
async def mark_notifications_read(
    payload: MarkReadRequest, session: SessionDep, user: CurrentUser
) -> CountResponse:
    marked = await notifier.mark_read(session, user, payload.notification_ids)
    await session.commit()
    return CountResponse(count=marked)


@notifications_router.get(
    "/preferences",
    response_model=NotificationPreferencesOut,
    summary="Your notification preferences",
)
async def get_preferences(session: SessionDep, user: CurrentUser) -> NotificationPreferencesOut:
    from app.models import NotificationChannel, NotificationKind, NotificationPreference

    result = await session.execute(
        select(NotificationPreference).where(NotificationPreference.user_id == user.id)
    )
    stored = {(p.kind, p.channel): p.enabled for p in result.scalars().all()}

    # Return the *effective* preference for every combination, including defaults, so a client
    # can render the full settings screen from one response.
    items: list[NotificationPreferenceItem] = []
    for kind in NotificationKind:
        for channel in NotificationChannel:
            enabled = stored.get(
                (kind, channel), kind not in notifier.DEFAULT_OFF.get(channel, set())
            )
            items.append(
                NotificationPreferenceItem(kind=str(kind), channel=str(channel), enabled=enabled)
            )
    return NotificationPreferencesOut(preferences=items)


@notifications_router.put(
    "/preferences", response_model=OkResponse, summary="Update notification preferences"
)
async def update_preferences(
    payload: UpdatePreferencesRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.models import NotificationChannel, NotificationKind, NotificationPreference
    from app.utils.ids import uuid7

    for item in payload.preferences:
        try:
            kind = NotificationKind(item.kind)
            channel = NotificationChannel(item.channel)
        except ValueError:
            continue
        await session.execute(
            pg_insert(NotificationPreference)
            .values(
                id=uuid7(),
                user_id=user.id,
                kind=kind,
                channel=channel,
                enabled=item.enabled,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            .on_conflict_do_update(
                index_elements=[
                    NotificationPreference.user_id,
                    NotificationPreference.kind,
                    NotificationPreference.channel,
                ],
                set_={"enabled": item.enabled},
            )
        )
    await session.commit()
    return OkResponse(message="Preferences saved")


@notifications_router.post(
    "/push/subscribe", response_model=OkResponse, summary="Register for Web Push"
)
async def subscribe_push(
    payload: PushSubscribeRequest,
    request: Request,
    session: SessionDep,
    user: CurrentUser,
) -> OkResponse:
    await notifier.register_push(
        session,
        user,
        endpoint=payload.endpoint,
        p256dh=payload.p256dh,
        auth=payload.auth,
        user_agent=request.headers.get("user-agent", ""),
    )
    await session.commit()
    return OkResponse(message="Push notifications enabled for this device")


@notifications_router.delete(
    "/push/subscribe", response_model=OkResponse, summary="Unregister from Web Push"
)
async def unsubscribe_push(
    payload: PushSubscribeRequest, session: SessionDep, user: CurrentUser
) -> OkResponse:
    await notifier.unregister_push(session, user, payload.endpoint)
    await session.commit()
    return OkResponse(message="Push notifications disabled for this device")


@notifications_router.get(
    "/push/vapid-key", response_model=VapidKeyResponse, summary="VAPID public key"
)
async def vapid_key() -> VapidKeyResponse:
    return VapidKeyResponse(
        public_key=settings.VAPID_PUBLIC_KEY, configured=bool(settings.VAPID_PUBLIC_KEY)
    )


# ===================================================================== calls
@calls_router.post(
    "", response_model=CallOut, status_code=status.HTTP_201_CREATED, summary="Start a call"
)
async def start_call(
    payload: StartCallRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> CallOut:
    from app.models import CallKind

    call = await call_service.start_call(
        session,
        user,
        chat_id=payload.chat_id,
        peer_id=payload.user_id,
        kind=CallKind(payload.kind),
    )
    await session.commit()
    return await _call_out(session, call, user)


async def _call_out(session: SessionDep, call: Call, viewer: User) -> CallOut:
    initiator = await session.get(User, call.initiator_id)
    participant_ids = [p.user_id for p in call.participants]
    users_result = await session.execute(select(User).where(User.id.in_(participant_ids)))
    users = list(users_result.scalars().all())
    briefs = await serializers.user_briefs(session, [*users, initiator])  # type: ignore[list-item]

    return CallOut(
        id=call.id,
        chat_id=call.chat_id,
        kind=str(call.kind),
        state=str(call.state),
        initiator=briefs[call.initiator_id],
        participants=[briefs[u.id] for u in users if u.id in briefs],
        ice_servers=[IceServer(**server) for server in call_service.ice_servers()],
        duration_seconds=call.duration_seconds,
        started_at=call.started_at,
        ended_at=call.ended_at,
        created_at=call.created_at,
    )


@calls_router.post("/{call_id}/answer", response_model=CallOut, summary="Answer a call")
async def answer_call(call_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> CallOut:
    call = await session.get(Call, call_id)
    if call is None:
        raise NotFound("Call not found")
    await call_service.answer_call(session, call, user)
    await session.commit()
    return await _call_out(session, call, user)


@calls_router.post("/{call_id}/decline", response_model=CallOut, summary="Decline a call")
async def decline_call(call_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> CallOut:
    call = await session.get(Call, call_id)
    if call is None:
        raise NotFound("Call not found")
    await call_service.decline_call(session, call, user)
    await session.commit()
    return await _call_out(session, call, user)


@calls_router.post("/{call_id}/end", response_model=CallOut, summary="End a call")
async def end_call(call_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> CallOut:
    call = await session.get(Call, call_id)
    if call is None:
        raise NotFound("Call not found")
    await call_service.end_call(session, call, user)
    await session.commit()
    return await _call_out(session, call, user)


@calls_router.get("/history", response_model=list[CallOut], summary="Your call log")
async def call_history(session: SessionDep, user: CurrentUser) -> list[CallOut]:
    calls = await call_service.history(session, user)
    return [await _call_out(session, call, user) for call in calls]


# ===================================================================== moderation
@moderation_router.post(
    "/reports",
    response_model=ReportOut,
    status_code=status.HTTP_201_CREATED,
    summary="Report content or an account",
)
async def create_report(
    payload: CreateReportRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> ReportOut:
    report = await moderation_service.create_report(
        session,
        user,
        target_type=ReportTarget(payload.target_type),
        target_id=payload.target_id,
        reason=ReportReason(payload.reason),
        details=payload.details,
    )
    await session.commit()
    return await _report_out(session, report)


async def _report_out(session: SessionDep, report: Report) -> ReportOut:
    users_needed = [uid for uid in (report.reporter_id, report.target_owner_id) if uid]
    briefs = {}
    if users_needed:
        result = await session.execute(select(User).where(User.id.in_(users_needed)))
        briefs = await serializers.user_briefs(session, list(result.scalars().all()))

    return ReportOut(
        id=report.id,
        target_type=str(report.target_type),
        target_id=report.target_id,
        reason=str(report.reason),
        state=str(report.state),
        details=report.details,
        priority=report.priority,
        duplicate_count=report.duplicate_count,
        automated_score=report.automated_score,
        reporter=briefs.get(report.reporter_id) if report.reporter_id else None,
        target_owner=briefs.get(report.target_owner_id) if report.target_owner_id else None,
        snapshot=report.snapshot,
        created_at=report.created_at,
        resolved_at=report.resolved_at,
    )


@moderation_router.get(
    "/reports/mine", response_model=list[ReportOut], summary="Reports you have filed"
)
async def my_reports(session: SessionDep, user: CurrentUser) -> list[ReportOut]:
    result = await session.execute(
        select(Report)
        .where(Report.reporter_id == user.id)
        .order_by(Report.created_at.desc())
        .limit(100)
    )
    return [await _report_out(session, report) for report in result.scalars().all()]


@moderation_router.post(
    "/appeals",
    response_model=AppealOut,
    status_code=status.HTTP_201_CREATED,
    summary="Appeal a moderation decision",
)
async def create_appeal(
    payload: CreateAppealRequest, session: SessionDep, user: CurrentUser
) -> AppealOut:
    appeal = await moderation_service.create_appeal(session, user, payload.action_id, payload.body)
    await session.commit()
    return AppealOut.model_validate(appeal)


@moderation_router.get("/appeals", response_model=list[AppealOut], summary="Your appeals")
async def my_appeals(session: SessionDep, user: CurrentUser) -> list[AppealOut]:
    result = await session.execute(
        select(Appeal).where(Appeal.user_id == user.id).order_by(Appeal.created_at.desc())
    )
    return [AppealOut.model_validate(appeal) for appeal in result.scalars().all()]


# ===================================================================== admin
@admin_router.get(
    "/reports",
    response_model=CursorPage[ReportOut],
    summary="Moderation queue (priority ordered)",
)
async def moderation_queue(
    session: SessionDep,
    page: Pagination,
    staff: StaffUser,
    state: Annotated[str | None, Query()] = None,
    reason: Annotated[str | None, Query()] = None,
) -> CursorPage[ReportOut]:
    query = moderation_service.queue_query(
        state=ReportState(state) if state else None,
        reason=ReportReason(reason) if reason else None,
    ).limit(page.fetch_limit)

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    return CursorPage[ReportOut](
        items=[await _report_out(session, report) for report in visible],
        next_cursor=None,
        has_more=has_more,
    )


@admin_router.post(
    "/reports/{report_id}/resolve", response_model=ReportOut, summary="Resolve a report"
)
async def resolve_report(
    report_id: uuid.UUID,
    payload: ResolveReportRequest,
    session: SessionDep,
    staff: StaffUser,
) -> ReportOut:
    report = await session.get(Report, report_id)
    if report is None:
        raise NotFound("Report not found")
    await moderation_service.resolve_report(
        session,
        report,
        staff,
        verdict=ModerationVerdict(payload.verdict),
        note=payload.note,
        suspension_days=payload.suspension_days,
    )
    await session.commit()
    return await _report_out(session, report)


@admin_router.post(
    "/users/{user_id}/shadow-ban", response_model=OkResponse, summary="Shadow-ban an account"
)
async def shadow_ban(user_id: uuid.UUID, session: SessionDep, staff: StaffUser) -> OkResponse:
    subject = await get_user_or_404(session, user_id)
    await moderation_service.shadow_ban(session, staff, subject)
    await session.commit()
    return OkResponse(message=f"@{subject.username} shadow-banned")


@admin_router.post(
    "/users/{user_id}/suspend", response_model=OkResponse, summary="Suspend an account"
)
async def suspend_user(
    user_id: uuid.UUID,
    payload: SuspendUserRequest,
    session: SessionDep,
    staff: StaffUser,
) -> OkResponse:
    subject = await get_user_or_404(session, user_id)
    if subject.is_staff:
        raise PermissionDenied("Staff accounts cannot be suspended through this endpoint")
    await moderation_service.suspend(
        session, staff, subject, days=payload.days, reason=payload.reason
    )
    await session.commit()
    return OkResponse(
        message=f"@{subject.username} suspended"
        + (f" for {payload.days} day(s)" if payload.days else " indefinitely")
    )


@admin_router.get("/users", response_model=CursorPage[AdminUserOut], summary="Search accounts")
async def admin_users(
    session: SessionDep,
    page: Pagination,
    staff: StaffUser,
    q: Annotated[str | None, Query(max_length=64)] = None,
    account_status: Annotated[str | None, Query()] = None,
) -> CursorPage[AdminUserOut]:
    from app.models import AccountStatus

    query = select(User).order_by(User.created_at.desc()).limit(page.fetch_limit)
    if q:
        pattern = f"%{q.lower()}%"
        from sqlalchemy import func, or_

        query = query.where(
            or_(
                User.username_lower.like(pattern),
                func.lower(User.display_name).like(pattern),
                User.email.like(pattern),
            )
        )
    if account_status:
        query = query.where(User.status == AccountStatus(account_status))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]
    briefs = await serializers.user_briefs(session, visible)

    return CursorPage[AdminUserOut](
        items=[
            AdminUserOut(
                **briefs[u.id].model_dump(),
                email=u.email,
                status=str(u.status),
                strike_count=u.strike_count,
                trust_score=u.trust_score,
                follower_count=u.follower_count,
                post_count=u.post_count,
                created_at=u.created_at,
                last_login_at=u.last_login_at,
                suspended_until=u.suspended_until,
            )
            for u in visible
        ],
        next_cursor=None,
        has_more=has_more,
    )


@admin_router.get("/metrics", response_model=AdminMetrics, summary="Platform metrics")
async def admin_metrics(session: SessionDep, staff: StaffUser) -> AdminMetrics:
    return AdminMetrics(**await insights_service.admin_metrics(session))


@admin_router.get(
    "/audit-log", response_model=CursorPage[AuditLogOut], summary="Immutable audit trail"
)
async def audit_log(
    session: SessionDep,
    page: Pagination,
    staff: StaffUser,
    action: Annotated[str | None, Query()] = None,
    actor_id: uuid.UUID | None = None,
) -> CursorPage[AuditLogOut]:
    from app.services import audit

    query = audit.query(action=action, actor_id=actor_id).limit(page.fetch_limit)
    cursor_id = page.cursor_value("i")
    if cursor_id:
        query = query.where(AuditLog.id < uuid.UUID(cursor_id))

    rows = list((await session.execute(query)).scalars().all())
    has_more = len(rows) > page.limit
    visible = rows[: page.limit]

    actor_ids = {row.actor_id for row in visible if row.actor_id}
    briefs = {}
    if actor_ids:
        result = await session.execute(select(User).where(User.id.in_(actor_ids)))
        briefs = await serializers.user_briefs(session, list(result.scalars().all()))

    return CursorPage[AuditLogOut](
        items=[
            AuditLogOut(
                id=row.id,
                actor=briefs.get(row.actor_id) if row.actor_id else None,
                actor_kind=row.actor_kind,
                action=row.action,
                target_type=row.target_type,
                target_id=row.target_id,
                ip_address=row.ip_address,
                request_id=row.request_id,
                changes=row.changes,
                created_at=row.created_at,
            )
            for row in visible
        ],
        next_cursor=encode_cursor({"i": str(visible[-1].id)}) if has_more and visible else None,
        has_more=has_more,
    )


@admin_router.get("/feature-flags", response_model=list[FeatureFlagOut], summary="Feature flags")
async def feature_flags(session: SessionDep, staff: StaffUser) -> list[FeatureFlagOut]:
    result = await session.execute(select(FeatureFlag).order_by(FeatureFlag.key))
    return [FeatureFlagOut.model_validate(flag) for flag in result.scalars().all()]


@admin_router.put(
    "/feature-flags/{key}", response_model=FeatureFlagOut, summary="Create or update a flag"
)
async def update_feature_flag(
    key: str,
    payload: UpdateFeatureFlagRequest,
    session: SessionDep,
    staff: StaffUser,
) -> FeatureFlagOut:
    result = await session.execute(select(FeatureFlag).where(FeatureFlag.key == key))
    flag = result.scalar_one_or_none()
    if flag is None:
        flag = FeatureFlag(key=key[:64], description=payload.description or "")
        session.add(flag)

    for field in ("enabled", "rollout_percentage", "allowlist_user_ids", "payload", "description"):
        value = getattr(payload, field)
        if value is not None:
            setattr(flag, field, value)
    flag.updated_by_id = staff.id

    from app.services import audit

    await audit.record(
        session,
        actor_id=staff.id,
        action="admin.feature_flag_updated",
        target_type="feature_flag",
        changes={"key": key},
    )
    await session.commit()
    return FeatureFlagOut.model_validate(flag)


@admin_router.post(
    "/announcements",
    response_model=OkResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Broadcast an announcement",
)
async def create_announcement(
    payload: CreateAnnouncementRequest, session: SessionDep, staff: StaffUser
) -> OkResponse:
    from app.models import Announcement

    announcement = Announcement(
        title=payload.title,
        body=payload.body,
        author_id=staff.id,
        audience=payload.audience,
        locale=payload.locale,
        starts_at=payload.starts_at,
        ends_at=payload.ends_at,
    )
    session.add(announcement)
    await session.commit()

    from app.workers.tasks import deliver_announcement

    deliver_announcement.delay(str(announcement.id))
    return OkResponse(message="Announcement queued for delivery")


# ===================================================================== payments
@payments_router.get("/products", response_model=list[ProductOut], summary="Available products")
async def list_products(
    session: SessionDep, creator_id: uuid.UUID | None = None
) -> list[ProductOut]:
    products = await payment_service.list_products(session, creator_id=creator_id)
    creator_ids = {p.creator_id for p in products if p.creator_id}
    briefs = {}
    if creator_ids:
        result = await session.execute(select(User).where(User.id.in_(creator_ids)))
        briefs = await serializers.user_briefs(session, list(result.scalars().all()))

    return [
        ProductOut(
            id=product.id,
            kind=str(product.kind),
            name=product.name,
            description=product.description,
            price_minor=product.price_minor,
            currency=product.currency,
            interval=product.interval,
            benefits=product.benefits,
            creator=briefs.get(product.creator_id) if product.creator_id else None,
        )
        for product in products
    ]


@payments_router.post(
    "/checkout", response_model=CheckoutResponse, summary="Start a checkout session"
)
async def create_checkout(
    payload: CheckoutRequest, session: SessionDep, user: VerifiedUser
) -> CheckoutResponse:
    product = await session.get(Product, payload.product_id)
    if product is None:
        raise NotFound("Product not found")
    result = await payment_service.create_checkout(
        session,
        user,
        product,
        success_url=payload.success_url,
        cancel_url=payload.cancel_url,
    )
    await session.commit()
    return CheckoutResponse(**result)


@payments_router.post(
    "/webhook",
    response_model=OkResponse,
    summary="Payment provider webhook",
    description=(
        "Signature-verified and idempotent: an event ID is recorded on first receipt, so "
        "retries and out-of-order deliveries are safe."
    ),
)
async def payment_webhook(
    request: Request,
    session: SessionDep,
    stripe_signature: Annotated[str | None, Header(alias="Stripe-Signature")] = None,
) -> OkResponse:
    body = await request.body()
    result = await payment_service.handle_webhook(session, body, stripe_signature)
    await session.commit()
    return OkResponse(message="Webhook processed", ok=bool(result.get("ok")))


@payments_router.get(
    "/subscriptions", response_model=list[SubscriptionOut], summary="Your subscriptions"
)
async def list_subscriptions(session: SessionDep, user: CurrentUser) -> list[SubscriptionOut]:
    result = await session.execute(
        select(Subscription, Product)
        .join(Product, Product.id == Subscription.product_id)
        .where(Subscription.subscriber_id == user.id)
        .order_by(Subscription.created_at.desc())
    )
    rows = list(result.all())
    creator_ids = {p.creator_id for _, p in rows if p.creator_id}
    briefs = {}
    if creator_ids:
        users = await session.execute(select(User).where(User.id.in_(creator_ids)))
        briefs = await serializers.user_briefs(session, list(users.scalars().all()))

    return [
        SubscriptionOut(
            id=subscription.id,
            product=ProductOut(
                id=product.id,
                kind=str(product.kind),
                name=product.name,
                description=product.description,
                price_minor=product.price_minor,
                currency=product.currency,
                interval=product.interval,
                benefits=product.benefits,
                creator=briefs.get(product.creator_id) if product.creator_id else None,
            ),
            state=str(subscription.state),
            current_period_end=subscription.current_period_end,
            cancel_at_period_end=subscription.cancel_at_period_end,
            created_at=subscription.created_at,
        )
        for subscription, product in rows
    ]


@payments_router.delete(
    "/subscriptions/{subscription_id}", response_model=OkResponse, summary="Cancel a subscription"
)
async def cancel_subscription(
    subscription_id: uuid.UUID, session: SessionDep, user: CurrentUser
) -> OkResponse:
    subscription = await session.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFound("Subscription not found")
    await payment_service.cancel_subscription(session, subscription, user)
    await session.commit()
    return OkResponse(message="Subscription will end at the close of the current period")


@payments_router.post("/tips", response_model=CheckoutResponse, summary="Send a tip to a creator")
async def create_tip(
    payload: TipRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_write)],
) -> CheckoutResponse:
    creator = await get_user_or_404(session, payload.creator_id)
    payment, checkout = await payment_service.create_tip(
        session,
        user,
        creator,
        amount_minor=payload.amount_minor,
        currency=payload.currency,
        message=payload.message,
    )
    await session.commit()
    return CheckoutResponse(
        checkout_url=checkout["checkout_url"],
        session_id=checkout["session_id"],
        provider=checkout["provider"],
        amount_minor=payment.amount_minor,
        currency=payment.currency,
    )


@payments_router.get("/earnings", response_model=EarningsSummary, summary="Your creator earnings")
async def earnings(session: SessionDep, user: CurrentUser) -> EarningsSummary:
    return EarningsSummary(**await payment_service.earnings(session, user))


@payments_router.get("/history", response_model=list[PaymentOut], summary="Your payment history")
async def payment_history(session: SessionDep, user: CurrentUser) -> list[PaymentOut]:
    from sqlalchemy import or_

    result = await session.execute(
        select(Payment)
        .where(or_(Payment.payer_id == user.id, Payment.payee_id == user.id))
        .order_by(Payment.created_at.desc())
        .limit(100)
    )
    payments = list(result.scalars().all())
    user_ids = {uid for p in payments for uid in (p.payer_id, p.payee_id) if uid}
    briefs = {}
    if user_ids:
        users = await session.execute(select(User).where(User.id.in_(user_ids)))
        briefs = await serializers.user_briefs(session, list(users.scalars().all()))

    return [
        PaymentOut(
            id=p.id,
            kind=p.kind,
            amount_minor=p.amount_minor,
            platform_fee_minor=p.platform_fee_minor,
            currency=p.currency,
            state=str(p.state),
            payer=briefs.get(p.payer_id) if p.payer_id else None,
            payee=briefs.get(p.payee_id) if p.payee_id else None,
            message=p.message,
            created_at=p.created_at,
        )
        for p in payments
    ]


# ===================================================================== bots
@bots_router.post(
    "",
    response_model=BotCreatedOut,
    status_code=status.HTTP_201_CREATED,
    summary="Register a bot",
    description="The token is returned **once**. Store it securely; rotate it if lost.",
)
async def create_bot(
    payload: CreateBotRequest, session: SessionDep, user: VerifiedUser
) -> BotCreatedOut:
    bot, token = await bot_service.create_bot(
        session,
        user,
        username=payload.username,
        name=payload.name,
        description=payload.description,
        can_join_groups=payload.can_join_groups,
        supports_inline=payload.supports_inline,
    )
    await session.commit()
    base = await _bot_out(session, bot)
    return BotCreatedOut(**base.model_dump(), token=token)


async def _bot_out(session: SessionDep, bot: Bot) -> BotOut:
    bot_user = await session.get(User, bot.user_id)
    briefs = await serializers.user_briefs(session, [bot_user])  # type: ignore[list-item]
    return BotOut(
        id=bot.id,
        user=briefs[bot.user_id],
        name=bot.name,
        description=bot.description,
        commands=[BotCommandIn(command=c.command, description=c.description) for c in bot.commands],
        webhook_url=bot.webhook_url,
        uses_webhook=bot.uses_webhook,
        can_join_groups=bot.can_join_groups,
        supports_inline=bot.supports_inline,
        is_active=bot.is_active,
        created_at=bot.created_at,
    )


@bots_router.get("", response_model=list[BotOut], summary="Bots you own")
async def list_bots(session: SessionDep, user: CurrentUser) -> list[BotOut]:
    result = await session.execute(
        select(Bot).where(Bot.owner_id == user.id).order_by(Bot.created_at.desc())
    )
    return [await _bot_out(session, bot) for bot in result.scalars().all()]


@bots_router.patch("/{bot_id}", response_model=BotOut, summary="Update a bot")
async def update_bot(
    bot_id: uuid.UUID,
    payload: UpdateBotRequest,
    session: SessionDep,
    user: CurrentUser,
) -> BotOut:
    bot = await bot_service.get_owned_bot(session, bot_id, user)
    changes = payload.model_dump(exclude_unset=True)
    if payload.commands is not None:
        changes["commands"] = [c.model_dump() for c in payload.commands]
    await bot_service.update_bot(session, bot, user, changes)
    await session.commit()
    return await _bot_out(session, bot)


@bots_router.post(
    "/{bot_id}/token/rotate", response_model=BotCreatedOut, summary="Rotate a bot token"
)
async def rotate_token(bot_id: uuid.UUID, session: SessionDep, user: CurrentUser) -> BotCreatedOut:
    bot = await bot_service.get_owned_bot(session, bot_id, user)
    token = await bot_service.rotate_token(session, bot, user)
    await session.commit()
    base = await _bot_out(session, bot)
    return BotCreatedOut(**base.model_dump(), token=token)


@bots_router.post("/{bot_id}/webhook", response_model=BotOut, summary="Set or clear a webhook")
async def set_webhook(
    bot_id: uuid.UUID,
    payload: SetWebhookRequest,
    session: SessionDep,
    user: CurrentUser,
) -> BotOut:
    bot = await bot_service.get_owned_bot(session, bot_id, user)
    await bot_service.set_webhook(session, bot, user, url=payload.url, secret=payload.secret)
    await session.commit()
    return await _bot_out(session, bot)


@bots_router.get(
    "/updates",
    response_model=list[BotUpdateOut],
    summary="Poll for updates (bot token required)",
)
async def bot_updates(
    session: SessionDep,
    bot: CurrentBot,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> list[BotUpdateOut]:
    updates = await bot_service.fetch_updates(session, bot, limit=limit)
    await session.commit()
    return [BotUpdateOut.model_validate(update) for update in updates]


@bots_router.post(
    "/updates/ack", response_model=CountResponse, summary="Acknowledge updates (bot token)"
)
async def ack_updates(
    session: SessionDep, bot: CurrentBot, update_ids: list[uuid.UUID]
) -> CountResponse:
    count = await bot_service.acknowledge(session, bot, update_ids[:1000])
    await session.commit()
    return CountResponse(count=count)


@bots_router.post(
    "/send-message", response_model=MessageOut, summary="Send a message as a bot (bot token)"
)
async def bot_send_message(
    payload: BotSendMessageRequest, session: SessionDep, bot: CurrentBot
) -> MessageOut:
    from app.api.v1.chats import _messages_out
    from app.core.permissions import get_chat_membership, require_can_send
    from app.services import messages as message_service

    bot_user = await session.get(User, bot.user_id)
    if bot_user is None:
        raise NotFound("Bot account not found")

    chat, member = await get_chat_membership(session, payload.chat_id, bot_user.id)
    await require_can_send(session, chat, member)

    message = await message_service.send_message(
        session,
        chat,
        member,
        bot_user,
        text=payload.text,
        entities=[entity.model_dump() for entity in payload.entities],
        reply_to_id=payload.reply_to_id,
        silent=payload.silent,
        bot_id=bot.id,
        inline_keyboard=payload.inline_keyboard,
    )
    await session.commit()
    hydrated = await message_service.load_message(session, message.id)
    items = await _messages_out(session, [hydrated], bot_user, chat)
    return items[0]


@bots_router.post(
    "/answer-callback",
    response_model=OkResponse,
    summary="Answer an inline-keyboard callback (bot token)",
)
async def answer_callback(
    session: SessionDep,
    bot: CurrentBot,
    callback_id: Annotated[str, Query(max_length=64)],
    text: Annotated[str, Query(max_length=200)] = "",
) -> OkResponse:
    from app.core.events import publish, user_topic

    # The callback ID encodes the user who pressed the button, so the answer goes only to them.
    try:
        target_user_id = uuid.UUID(callback_id.split(":")[0])
    except (ValueError, IndexError) as exc:
        raise BadRequest("Malformed callback id", code="bad_callback") from exc

    await publish(
        user_topic(target_user_id),
        "bot.callback_answer",
        {"bot_id": str(bot.id), "callback_id": callback_id, "text": text},
    )
    return OkResponse(message="Callback answered")


# ===================================================================== insights
@insights_router.get("/account", response_model=InsightsSummary, summary="Your account insights")
async def account_insights(
    session: SessionDep,
    user: CurrentUser,
    days: Annotated[int, Query(ge=1, le=90)] = 28,
) -> InsightsSummary:
    return await insights_service.account_summary(session, user, days=days)


@insights_router.get(
    "/audience", response_model=AudienceInsights, summary="Follower growth and best times"
)
async def audience_insights(
    session: SessionDep,
    user: CurrentUser,
    days: Annotated[int, Query(ge=7, le=90)] = 28,
) -> AudienceInsights:
    return await insights_service.audience(session, user, days=days)
