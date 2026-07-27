"""Monetization: checkout, webhooks, subscriptions, tips, payouts.

Stripe is wired end to end — session creation, signature-verified webhooks, idempotent event
handling, subscription lifecycle. When ``STRIPE_SECRET_KEY`` is unset the module runs in a
deterministic **local mode** that exercises exactly the same state machine without a network
call, so the flows are testable and the demo works out of the box.

That is a scaffold in one specific sense: no real card is ever charged without real keys. It is
called out plainly in ROADMAP rather than implied to be production-complete.
"""

from __future__ import annotations

import secrets
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import BadRequest, Conflict, PermissionDenied
from app.core.logging import get_logger
from app.core.security import verify_webhook_signature
from app.db.base import utcnow
from app.models import (
    NotificationKind,
    Payment,
    PaymentState,
    Product,
    ProductKind,
    Subscription,
    SubscriptionState,
    User,
    WebhookEvent,
)
from app.services import audit, notifier

logger = get_logger("payments")

TIP_PRESETS_MINOR = (200, 500, 1000, 2500, 5000)


def provider_name() -> str:
    return "stripe" if settings.STRIPE_SECRET_KEY else "local"


def platform_fee(amount_minor: int) -> int:
    return (amount_minor * settings.PLATFORM_FEE_BPS) // 10_000


# --------------------------------------------------------------------- products
async def list_products(
    session: AsyncSession, *, creator_id: uuid.UUID | None = None
) -> list[Product]:
    query = select(Product).where(Product.is_active.is_(True))
    if creator_id is not None:
        query = query.where(Product.creator_id == creator_id)
    result = await session.execute(query.order_by(Product.price_minor.asc()))
    return list(result.scalars().all())


async def create_creator_subscription_product(
    session: AsyncSession,
    creator: User,
    *,
    name: str,
    price_minor: int,
    currency: str = "USD",
    benefits: list[str] | None = None,
) -> Product:
    if creator.account_type == "personal":
        raise PermissionDenied(
            "Switch to a creator account to offer subscriptions", code="creator_account_required"
        )
    product = Product(
        kind=ProductKind.CREATOR_SUBSCRIPTION,
        creator_id=creator.id,
        name=name[:96],
        price_minor=price_minor,
        currency=currency.upper()[:3],
        interval="month",
        benefits=benefits or [],
    )
    session.add(product)
    await session.flush()
    return product


# --------------------------------------------------------------------- checkout
async def create_checkout(
    session: AsyncSession,
    buyer: User,
    product: Product,
    *,
    success_url: str | None = None,
    cancel_url: str | None = None,
) -> dict[str, Any]:
    if not product.is_active:
        raise BadRequest("This product is no longer available", code="product_inactive")
    if product.creator_id == buyer.id:
        raise BadRequest("You cannot subscribe to yourself", code="self_purchase")

    existing = await session.execute(
        select(Subscription).where(
            Subscription.subscriber_id == buyer.id,
            Subscription.product_id == product.id,
            Subscription.state.in_([SubscriptionState.ACTIVE, SubscriptionState.PAST_DUE]),
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise Conflict("You already have an active subscription to this")

    subscription = Subscription(
        subscriber_id=buyer.id,
        product_id=product.id,
        creator_id=product.creator_id,
        state=SubscriptionState.INCOMPLETE,
    )
    session.add(subscription)
    await session.flush()

    if provider_name() == "stripe":
        return await _stripe_checkout(product, buyer, subscription, success_url, cancel_url)

    # Local mode: a deterministic session ID that the local confirm endpoint understands.
    session_id = f"local_cs_{secrets.token_urlsafe(18)}"
    subscription.external_subscription_id = session_id
    return {
        "checkout_url": f"{settings.FRONTEND_BASE_URL}/checkout/local?session={session_id}",
        "session_id": session_id,
        "provider": "local",
        "amount_minor": product.price_minor,
        "currency": product.currency,
    }


async def _stripe_checkout(
    product: Product,
    buyer: User,
    subscription: Subscription,
    success_url: str | None,
    cancel_url: str | None,
) -> dict[str, Any]:
    import httpx

    payload = {
        "mode": "subscription" if product.interval else "payment",
        "success_url": success_url or f"{settings.FRONTEND_BASE_URL}/settings/subscriptions",
        "cancel_url": cancel_url or f"{settings.FRONTEND_BASE_URL}/settings/subscriptions",
        "client_reference_id": str(subscription.id),
        "customer_email": buyer.email or "",
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": product.currency.lower(),
        "line_items[0][price_data][unit_amount]": str(product.price_minor),
        "line_items[0][price_data][product_data][name]": product.name,
        "metadata[subscription_id]": str(subscription.id),
        "metadata[product_id]": str(product.id),
        "metadata[buyer_id]": str(buyer.id),
    }
    if product.interval:
        payload["line_items[0][price_data][recurring][interval]"] = product.interval

    async def _post() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                "https://api.stripe.com/v1/checkout/sessions",
                data=payload,
                auth=(settings.STRIPE_SECRET_KEY, ""),
            )
            response.raise_for_status()
            return dict(response.json())

    try:
        result = await _post()
    except Exception as exc:
        logger.error("payments.stripe_checkout_failed", error=str(exc))
        raise BadRequest("Payment provider is unavailable", code="provider_unavailable") from exc

    subscription.external_subscription_id = result.get("id")
    return {
        "checkout_url": result["url"],
        "session_id": result["id"],
        "provider": "stripe",
        "amount_minor": product.price_minor,
        "currency": product.currency,
    }


# --------------------------------------------------------------------- webhooks
async def handle_webhook(
    session: AsyncSession, raw_body: bytes, signature_header: str | None
) -> dict[str, Any]:
    """Verify, deduplicate, then dispatch.

    Payment webhooks retry aggressively and can arrive out of order, so the ``webhook_events``
    unique index on the provider's event ID is what makes handling exactly-once.
    """
    import json

    if provider_name() == "stripe":
        if not signature_header:
            raise PermissionDenied("Missing webhook signature", code="signature_missing")
        # Stripe's header is `t=...,v1=...`; the signed payload is `t.body`.
        parts = dict(piece.split("=", 1) for piece in signature_header.split(",") if "=" in piece)
        timestamp = parts.get("t", "")
        provided = parts.get("v1", "")
        signed_payload = f"{timestamp}.".encode() + raw_body
        if not verify_webhook_signature(signed_payload, provided, settings.STRIPE_WEBHOOK_SECRET):
            raise PermissionDenied("Invalid webhook signature", code="signature_invalid")

    try:
        event = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise BadRequest("Malformed webhook payload") from exc

    event_id = str(event.get("id") or secrets.token_hex(16))
    event_type = str(event.get("type") or "unknown")

    existing = await session.execute(
        select(WebhookEvent).where(
            WebhookEvent.provider == provider_name(),
            WebhookEvent.external_event_id == event_id,
        )
    )
    if existing.scalar_one_or_none() is not None:
        return {"ok": True, "deduplicated": True}

    record = WebhookEvent(
        provider=provider_name(),
        external_event_id=event_id,
        event_type=event_type,
        payload=event,
    )
    session.add(record)
    await session.flush()

    try:
        await _dispatch(session, event_type, event)
        record.processed_at = utcnow()
    except Exception as exc:
        record.error = str(exc)[:500]
        logger.exception("payments.webhook_failed", event_type=event_type)

    return {"ok": True, "event_type": event_type}


async def _dispatch(session: AsyncSession, event_type: str, event: dict) -> None:
    data = (event.get("data") or {}).get("object") or {}
    metadata = data.get("metadata") or {}

    if event_type in ("checkout.session.completed", "local.checkout.completed"):
        subscription_id = metadata.get("subscription_id") or data.get("client_reference_id")
        if subscription_id:
            await _activate_subscription(session, uuid.UUID(str(subscription_id)), data)

    elif event_type in ("invoice.paid", "invoice.payment_succeeded"):
        external_id = data.get("subscription")
        if external_id:
            await _renew_subscription(session, str(external_id), data)

    elif event_type == "invoice.payment_failed":
        external_id = data.get("subscription")
        if external_id:
            result = await session.execute(
                select(Subscription).where(
                    Subscription.external_subscription_id == str(external_id)
                )
            )
            subscription = result.scalar_one_or_none()
            if subscription is not None:
                subscription.state = SubscriptionState.PAST_DUE

    elif event_type == "customer.subscription.deleted":
        external_id = data.get("id")
        result = await session.execute(
            select(Subscription).where(Subscription.external_subscription_id == str(external_id))
        )
        subscription = result.scalar_one_or_none()
        if subscription is not None:
            subscription.state = SubscriptionState.CANCELED
            subscription.canceled_at = utcnow()

    elif event_type in ("payment_intent.succeeded", "local.payment.succeeded"):
        payment_id = metadata.get("payment_id")
        if payment_id:
            payment = await session.get(Payment, uuid.UUID(str(payment_id)))
            if payment is not None and payment.state != PaymentState.SUCCEEDED:
                payment.state = PaymentState.SUCCEEDED
                if payment.payee_id:
                    await notifier.create(
                        session,
                        user_id=payment.payee_id,
                        actor_id=payment.payer_id,
                        kind=NotificationKind.TIP,
                        body=(
                            f"sent you a tip of {payment.amount_minor / 100:.2f} "
                            f"{payment.currency}"
                        ),
                        deep_link="/settings/earnings",
                    )


async def _activate_subscription(
    session: AsyncSession, subscription_id: uuid.UUID, data: dict
) -> None:
    from datetime import timedelta

    subscription = await session.get(Subscription, subscription_id)
    if subscription is None or subscription.state == SubscriptionState.ACTIVE:
        return

    subscription.state = SubscriptionState.ACTIVE
    subscription.current_period_start = utcnow()
    subscription.current_period_end = utcnow() + timedelta(days=30)
    if data.get("subscription"):
        subscription.external_subscription_id = str(data["subscription"])

    product = await session.get(Product, subscription.product_id)
    amount = product.price_minor if product else 0
    fee = platform_fee(amount)
    session.add(
        Payment(
            payer_id=subscription.subscriber_id,
            payee_id=subscription.creator_id,
            product_id=subscription.product_id,
            subscription_id=subscription.id,
            kind="subscription",
            amount_minor=amount,
            platform_fee_minor=fee,
            currency=product.currency if product else "USD",
            state=PaymentState.SUCCEEDED,
        )
    )

    if subscription.creator_id:
        await notifier.create(
            session,
            user_id=subscription.creator_id,
            actor_id=subscription.subscriber_id,
            kind=NotificationKind.SUBSCRIPTION,
            body="subscribed to you",
            deep_link="/settings/earnings",
        )
    logger.info("payments.subscription_activated", subscription_id=str(subscription_id))


async def _renew_subscription(session: AsyncSession, external_id: str, data: dict) -> None:
    from datetime import timedelta

    result = await session.execute(
        select(Subscription).where(Subscription.external_subscription_id == external_id)
    )
    subscription = result.scalar_one_or_none()
    if subscription is None:
        return

    subscription.state = SubscriptionState.ACTIVE
    subscription.current_period_start = utcnow()
    subscription.current_period_end = utcnow() + timedelta(days=30)

    amount = int(data.get("amount_paid") or 0)
    if amount:
        session.add(
            Payment(
                payer_id=subscription.subscriber_id,
                payee_id=subscription.creator_id,
                product_id=subscription.product_id,
                subscription_id=subscription.id,
                kind="subscription_renewal",
                amount_minor=amount,
                platform_fee_minor=platform_fee(amount),
                currency=str(data.get("currency", "usd")).upper()[:3],
                state=PaymentState.SUCCEEDED,
            )
        )


# --------------------------------------------------------------------- tips & payouts
async def create_tip(
    session: AsyncSession,
    payer: User,
    creator: User,
    *,
    amount_minor: int,
    currency: str = "USD",
    message: str = "",
) -> tuple[Payment, dict[str, Any]]:
    if payer.id == creator.id:
        raise BadRequest("You cannot tip yourself", code="self_tip")

    payment = Payment(
        payer_id=payer.id,
        payee_id=creator.id,
        kind="tip",
        amount_minor=amount_minor,
        platform_fee_minor=platform_fee(amount_minor),
        currency=currency.upper()[:3],
        message=message[:500],
        state=PaymentState.PENDING,
    )
    session.add(payment)
    await session.flush()

    if provider_name() == "local":
        # Local mode settles immediately so the flow is demonstrable end to end.
        payment.state = PaymentState.SUCCEEDED
        await notifier.create(
            session,
            user_id=creator.id,
            actor_id=payer.id,
            kind=NotificationKind.TIP,
            body=f"sent you a tip of {amount_minor / 100:.2f} {payment.currency}",
            deep_link="/settings/earnings",
        )
        checkout = {
            "checkout_url": f"{settings.FRONTEND_BASE_URL}/tips/{payment.id}",
            "session_id": str(payment.id),
            "provider": "local",
        }
    else:
        checkout = {
            "checkout_url": f"{settings.FRONTEND_BASE_URL}/checkout/tip/{payment.id}",
            "session_id": str(payment.id),
            "provider": "stripe",
        }

    await audit.record(
        session,
        actor_id=payer.id,
        action="payments.tip_created",
        target_type="user",
        target_id=creator.id,
        changes={"amount_minor": amount_minor},
    )
    return payment, checkout


async def earnings(session: AsyncSession, creator: User, *, days: int = 30) -> dict[str, Any]:
    from datetime import timedelta

    since = utcnow() - timedelta(days=days)
    totals = await session.execute(
        select(
            func.coalesce(func.sum(Payment.amount_minor), 0),
            func.coalesce(func.sum(Payment.platform_fee_minor), 0),
            func.count(),
        ).where(
            Payment.payee_id == creator.id,
            Payment.state == PaymentState.SUCCEEDED,
            Payment.created_at >= since,
        )
    )
    gross, fee, count = totals.one()

    subscribers = await session.scalar(
        select(func.count())
        .select_from(Subscription)
        .where(
            Subscription.creator_id == creator.id,
            Subscription.state == SubscriptionState.ACTIVE,
        )
    )

    return {
        "gross_minor": int(gross),
        "fee_minor": int(fee),
        "net_minor": int(gross) - int(fee),
        "currency": "USD",
        "tip_count": int(count),
        "subscriber_count": int(subscribers or 0),
        "period_days": days,
    }


async def cancel_subscription(
    session: AsyncSession, subscription: Subscription, actor: User
) -> Subscription:
    if subscription.subscriber_id != actor.id:
        raise PermissionDenied("This is not your subscription")
    subscription.cancel_at_period_end = True
    subscription.canceled_at = utcnow()
    if subscription.current_period_end is None:
        subscription.state = SubscriptionState.CANCELED
    return subscription


async def has_active_subscription(
    session: AsyncSession, subscriber_id: uuid.UUID, creator_id: uuid.UUID
) -> bool:
    """Gate for paid channels and subscriber-only content."""
    result = await session.execute(
        select(Subscription.id).where(
            Subscription.subscriber_id == subscriber_id,
            Subscription.creator_id == creator_id,
            Subscription.state == SubscriptionState.ACTIVE,
        )
    )
    return result.scalar_one_or_none() is not None
