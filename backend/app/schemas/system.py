"""Notification, moderation, admin and payment schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field

from app.schemas.common import ORMModel, StrictModel, UserBrief


# --------------------------------------------------------------------- notifications
class NotificationOut(ORMModel):
    id: uuid.UUID
    kind: str
    actors: list[UserBrief] = Field(
        description="Batched actors. One entry for a single event, several when grouped."
    )
    actor_count: int = 1
    body: str = ""
    target_type: str | None = None
    target_id: uuid.UUID | None = None
    target_preview: dict[str, Any] | None = Field(
        default=None, description="Thumbnail/blurhash of the post or story, when relevant"
    )
    deep_link: str | None = None
    read: bool = False
    created_at: datetime


class MarkReadRequest(StrictModel):
    notification_ids: list[uuid.UUID] | None = Field(
        default=None, description="Null marks everything read"
    )


class NotificationPreferenceItem(StrictModel):
    kind: str
    channel: str = Field(pattern=r"^(in_app|push|email)$")
    enabled: bool


class NotificationPreferencesOut(ORMModel):
    preferences: list[NotificationPreferenceItem]


class UpdatePreferencesRequest(StrictModel):
    preferences: list[NotificationPreferenceItem] = Field(max_length=200)


class PushSubscribeRequest(StrictModel):
    endpoint: str = Field(max_length=2048)
    p256dh: str = Field(max_length=255)
    auth: str = Field(max_length=255)


class VapidKeyResponse(ORMModel):
    public_key: str
    configured: bool = Field(description="False when the deployment has no VAPID keys set")


# --------------------------------------------------------------------- moderation
class CreateReportRequest(StrictModel):
    target_type: str = Field(pattern=r"^(post|comment|user|message|chat|channel|story)$")
    target_id: uuid.UUID
    reason: str = Field(
        pattern=r"^(spam|nudity|hate_speech|violence|harassment|self_harm|misinformation"
        r"|impersonation|intellectual_property|illegal|other)$"
    )
    details: str = Field(default="", max_length=2000)


class ReportOut(ORMModel):
    id: uuid.UUID
    target_type: str
    target_id: uuid.UUID
    reason: str
    state: str
    details: str = ""
    priority: int = 0
    duplicate_count: int = 1
    automated_score: float | None = None
    reporter: UserBrief | None = None
    target_owner: UserBrief | None = None
    snapshot: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    resolved_at: datetime | None = None


class ResolveReportRequest(StrictModel):
    verdict: str = Field(
        pattern=r"^(no_action|warning|content_removed|content_limited|shadow_ban"
        r"|temp_suspension|permanent_ban)$"
    )
    note: str = Field(default="", max_length=2000)
    suspension_days: int | None = Field(default=None, ge=1, le=3650)


class CreateAppealRequest(StrictModel):
    action_id: uuid.UUID
    body: str = Field(min_length=10, max_length=4000)


class AppealOut(ORMModel):
    id: uuid.UUID
    action_id: uuid.UUID
    state: str
    body: str
    decision_note: str = ""
    created_at: datetime
    decided_at: datetime | None = None


class SuspendUserRequest(StrictModel):
    days: int | None = Field(default=None, ge=1, le=3650, description="Null suspends indefinitely")
    reason: str = Field(min_length=1, max_length=1000)


# --------------------------------------------------------------------- admin
class AdminMetrics(ORMModel):
    users_total: int
    users_active_24h: int
    users_new_24h: int
    posts_total: int
    posts_24h: int
    messages_24h: int
    reports_open: int
    reports_backlog_hours: float
    media_processing: int
    media_failed: int
    generated_at: datetime


class FeatureFlagOut(ORMModel):
    key: str
    description: str = ""
    enabled: bool
    rollout_percentage: int
    allowlist_user_ids: list[str] = Field(default_factory=list)
    payload: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime


class UpdateFeatureFlagRequest(StrictModel):
    enabled: bool | None = None
    rollout_percentage: int | None = Field(default=None, ge=0, le=100)
    allowlist_user_ids: list[str] | None = Field(default=None, max_length=1000)
    payload: dict[str, Any] | None = None
    description: str | None = Field(default=None, max_length=1000)


class CreateAnnouncementRequest(StrictModel):
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=4000)
    audience: str = Field(default="all", pattern=r"^(all|creators|staff|verified)$")
    locale: str | None = Field(default=None, pattern=r"^(en|fa)$")
    starts_at: datetime | None = None
    ends_at: datetime | None = None


class AuditLogOut(ORMModel):
    id: uuid.UUID
    actor: UserBrief | None = None
    actor_kind: str
    action: str
    target_type: str | None = None
    target_id: uuid.UUID | None = None
    ip_address: str = ""
    request_id: str | None = None
    changes: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AdminUserOut(UserBrief):
    email: str | None = None
    status: str
    strike_count: int = 0
    trust_score: float = 1.0
    follower_count: int = 0
    post_count: int = 0
    created_at: datetime
    last_login_at: datetime | None = None
    suspended_until: datetime | None = None


# --------------------------------------------------------------------- payments
class ProductOut(ORMModel):
    id: uuid.UUID
    kind: str
    name: str
    description: str = ""
    price_minor: int = Field(description="Amount in minor units, e.g. cents")
    currency: str
    interval: str | None = None
    benefits: list[str] = Field(default_factory=list)
    creator: UserBrief | None = None


class CheckoutRequest(StrictModel):
    product_id: uuid.UUID
    success_url: str | None = Field(default=None, max_length=512)
    cancel_url: str | None = Field(default=None, max_length=512)


class CheckoutResponse(ORMModel):
    checkout_url: str
    session_id: str
    provider: str = Field(description="stripe, or local when no Stripe key is configured")
    amount_minor: int
    currency: str


class SubscriptionOut(ORMModel):
    id: uuid.UUID
    product: ProductOut
    state: str
    current_period_end: datetime | None = None
    cancel_at_period_end: bool = False
    created_at: datetime


class TipRequest(StrictModel):
    creator_id: uuid.UUID
    amount_minor: int = Field(ge=100, le=1_000_000)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    message: str = Field(default="", max_length=500)


class PaymentOut(ORMModel):
    id: uuid.UUID
    kind: str
    amount_minor: int
    platform_fee_minor: int = 0
    currency: str
    state: str
    payer: UserBrief | None = None
    payee: UserBrief | None = None
    message: str = ""
    created_at: datetime


class EarningsSummary(ORMModel):
    gross_minor: int
    net_minor: int
    fee_minor: int
    currency: str
    tip_count: int
    subscriber_count: int
    period_days: int


class AdSlotOut(ORMModel):
    id: uuid.UUID
    placement: str
    every_n: int
    post_id: uuid.UUID | None = None
    advertiser: UserBrief | None = None
