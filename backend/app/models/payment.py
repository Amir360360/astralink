"""Monetization: products, subscriptions, tips, payments and ad slots.

The Stripe integration is wired end to end — checkout session creation, webhook signature
verification, idempotent event handling — but it talks to Stripe only when
``STRIPE_SECRET_KEY`` is set. Without a key it runs in a deterministic local mode so the
flows are testable. This is stated plainly in ROADMAP rather than dressed up as complete.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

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
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import GUID, Base, JSONBOrJSON, TimestampMixin, UUIDPrimaryKey, string_enum
from app.models.enums import PaymentState, ProductKind, SubscriptionState


class Product(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "products"

    kind: Mapped[ProductKind] = mapped_column(
        string_enum(ProductKind, "product_kind"), nullable=False
    )
    creator_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    chat_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("chats.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(96), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Minor units (cents) as an integer — floats have no place in money.
    price_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    interval: Mapped[str | None] = mapped_column(String(16))  # month, year, null for one-off
    external_price_id: Mapped[str | None] = mapped_column(String(191))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    benefits: Mapped[list[str]] = mapped_column(JSONBOrJSON, nullable=False, default=list)

    __table_args__ = (CheckConstraint("price_minor >= 0", name="price_non_negative"),)


class Subscription(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "subscriptions"

    subscriber_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    creator_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    state: Mapped[SubscriptionState] = mapped_column(
        string_enum(SubscriptionState, "subscription_state"),
        nullable=False,
        default=SubscriptionState.INCOMPLETE,
    )
    external_subscription_id: Mapped[str | None] = mapped_column(String(191), unique=True)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("subscriber_id", "product_id", name="uq_subscription_once"),
        Index("ix_subscriptions_state_period", "state", "current_period_end"),
    )

    @property
    def is_current(self) -> bool:
        from app.db.base import utcnow

        if self.state != SubscriptionState.ACTIVE:
            return False
        return self.current_period_end is None or self.current_period_end > utcnow()


class Payment(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "payments"

    payer_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    payee_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("products.id", ondelete="SET NULL")
    )
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("subscriptions.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default="tip")
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    platform_fee_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    state: Mapped[PaymentState] = mapped_column(
        string_enum(PaymentState, "payment_state"), nullable=False, default=PaymentState.PENDING
    )
    external_payment_id: Mapped[str | None] = mapped_column(String(191), unique=True)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    failure_reason: Mapped[str | None] = mapped_column(String(191))

    __table_args__ = (
        Index("ix_payments_payee_state", "payee_id", "state", "created_at"),
        CheckConstraint("amount_minor > 0", name="amount_positive"),
    )


class WebhookEvent(Base, UUIDPrimaryKey, TimestampMixin):
    """Processed provider events, keyed by the provider's event ID.

    Payment webhooks are retried aggressively and can arrive out of order, so the *only*
    safe design is to record the event ID and make handling idempotent.
    """

    __tablename__ = "webhook_events"

    provider: Mapped[str] = mapped_column(String(24), nullable=False, default="stripe")
    external_event_id: Mapped[str] = mapped_column(String(191), nullable=False)
    event_type: Mapped[str] = mapped_column(String(96), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("provider", "external_event_id", name="uq_webhook_event"),)


class AdSlot(Base, UUIDPrimaryKey, TimestampMixin):
    """A feed ad placement. ``every_n`` controls injection cadence in the ranked feed."""

    __tablename__ = "ad_slots"

    advertiser_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    post_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="CASCADE")
    )
    placement: Mapped[str] = mapped_column(String(24), nullable=False, default="feed")
    every_n: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    target_locales: Mapped[list[str]] = mapped_column(JSONBOrJSON, nullable=False, default=list)
    budget_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    spent_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    impression_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    click_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (Index("ix_ad_slots_active", "placement", "is_active"),)
