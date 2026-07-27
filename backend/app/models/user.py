"""Users, authentication artefacts and device sessions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    GUID,
    Base,
    JSONBOrJSON,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKey,
    string_enum,
    utcnow,
)
from app.models.enums import (
    AccountStatus,
    AccountType,
    NotificationChannel,
    NotificationKind,
    OAuthProvider,
    PresencePrivacy,
    VerificationChannel,
)

if TYPE_CHECKING:
    from app.models.post import Post


class User(Base, UUIDPrimaryKey, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "users"

    # ---- identity
    username: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    username_lower: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    email: Mapped[str | None] = mapped_column(String(320), unique=True)
    phone: Mapped[str | None] = mapped_column(String(24), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))

    # ---- profile
    display_name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    bio: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pronouns: Mapped[str | None] = mapped_column(String(32))
    links: Mapped[list[dict[str, Any]]] = mapped_column(JSONBOrJSON, nullable=False, default=list)
    location: Mapped[str | None] = mapped_column(String(96))
    avatar_media_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="SET NULL", use_alter=True)
    )
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="SET NULL", use_alter=True)
    )
    accent_hue: Mapped[int] = mapped_column(Integer, nullable=False, default=211)  # iOS blue

    # ---- account state
    account_type: Mapped[AccountType] = mapped_column(
        string_enum(AccountType, "account_type"), nullable=False, default=AccountType.PERSONAL
    )
    status: Mapped[AccountStatus] = mapped_column(
        string_enum(AccountStatus, "account_status"),
        nullable=False,
        default=AccountStatus.UNVERIFIED,
        index=True,
    )
    is_private: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_staff: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_bot: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    phone_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deletion_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # ---- security
    totp_secret: Mapped[str | None] = mapped_column(String(64))
    totp_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_ip: Mapped[str | None] = mapped_column(String(64))

    # ---- preferences
    locale: Mapped[str] = mapped_column(String(8), nullable=False, default="en")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    theme: Mapped[str] = mapped_column(String(16), nullable=False, default="system")
    presence_privacy: Mapped[PresencePrivacy] = mapped_column(
        string_enum(PresencePrivacy, "presence_privacy"),
        nullable=False,
        default=PresencePrivacy.EVERYONE,
    )
    read_receipts_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    allow_message_requests: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    comment_keyword_filters: Mapped[list[str]] = mapped_column(
        JSONBOrJSON, nullable=False, default=list
    )
    hide_like_counts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # ---- denormalised counters (see ARCHITECTURE D6)
    follower_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    following_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    post_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unread_notification_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # ---- moderation
    trust_score: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    strike_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    posts: Mapped[list[Post]] = relationship(
        "Post", back_populates="author", lazy="noload", foreign_keys="Post.author_id"
    )
    sessions: Mapped[list[DeviceSession]] = relationship(
        "DeviceSession", back_populates="user", lazy="noload", cascade="all, delete-orphan"
    )

    __table_args__ = (
        # Partial index: only live accounts are ever looked up by handle, so excluding
        # soft-deleted rows keeps this index small and entirely cache-resident.
        Index(
            "ix_users_username_lower_live",
            "username_lower",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_users_status_created", "status", "created_at"),
        Index("ix_users_follower_count", "follower_count"),
        CheckConstraint("char_length(username) >= 2", name="username_min_length"),
        CheckConstraint("accent_hue >= 0 AND accent_hue <= 360", name="accent_hue_range"),
        CheckConstraint("follower_count >= 0", name="follower_count_non_negative"),
        CheckConstraint("email IS NOT NULL OR phone IS NOT NULL", name="contact_required"),
    )

    # ------------------------------------------------------------ helpers
    @property
    def is_active(self) -> bool:
        return self.status in (AccountStatus.ACTIVE, AccountStatus.SHADOW_BANNED)

    @property
    def is_celebrity_threshold_candidate(self) -> bool:
        from app.config import settings

        return self.follower_count >= settings.FANOUT_CELEBRITY_THRESHOLD

    @property
    def handle(self) -> str:
        return f"@{self.username}"


class DeviceSession(Base, UUIDPrimaryKey, TimestampMixin):
    """One row per logged-in device.

    Refresh tokens are chained into a *family* by ``family_id``. Each rotation writes a new
    row with the same family; presenting a token whose row is already ``consumed_at`` means
    the token leaked, so the entire family is revoked (see ``services/auth.py``).
    """

    __tablename__ = "device_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    family_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("device_sessions.id", ondelete="SET NULL")
    )

    device_name: Mapped[str] = mapped_column(String(96), nullable=False, default="Unknown device")
    device_kind: Mapped[str] = mapped_column(String(24), nullable=False, default="web")
    user_agent: Mapped[str] = mapped_column(String(384), nullable=False, default="")
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    approx_location: Mapped[str | None] = mapped_column(String(96))

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(String(64))
    last_used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    user: Mapped[User] = relationship("User", back_populates="sessions", lazy="joined")

    __table_args__ = (
        Index("ix_device_sessions_user_active", "user_id", "revoked_at"),
        Index("ix_device_sessions_expires", "expires_at"),
    )

    @property
    def is_valid(self) -> bool:
        now = utcnow()
        return self.revoked_at is None and self.consumed_at is None and self.expires_at > now


class RecoveryCode(Base, UUIDPrimaryKey, TimestampMixin):
    """Single-use 2FA recovery codes. Stored hashed; shown to the user exactly once."""

    __tablename__ = "recovery_codes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (UniqueConstraint("user_id", "code_hash", name="uq_recovery_code"),)


class VerificationCode(Base, UUIDPrimaryKey, TimestampMixin):
    """Email/phone OTPs and password-reset tokens.

    ``attempt_count`` caps brute force per code, which matters because a 6-digit OTP has only
    a million possibilities.
    """

    __tablename__ = "verification_codes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[VerificationChannel] = mapped_column(
        string_enum(VerificationChannel, "verification_channel"), nullable=False
    )
    purpose: Mapped[str] = mapped_column(String(32), nullable=False, default="verify")
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    destination: Mapped[str] = mapped_column(String(320), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (Index("ix_verification_codes_lookup", "user_id", "purpose", "consumed_at"),)

    @property
    def is_usable(self) -> bool:
        return self.consumed_at is None and self.expires_at > utcnow() and self.attempt_count < 6


class OAuthAccount(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "oauth_accounts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[OAuthProvider] = mapped_column(
        string_enum(OAuthProvider, "oauth_provider"), nullable=False
    )
    provider_account_id: Mapped[str] = mapped_column(String(191), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    raw_profile: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("provider", "provider_account_id", name="uq_oauth_provider_account"),
    )


class PushSubscription(Base, UUIDPrimaryKey, TimestampMixin):
    """Web Push endpoint registration (VAPID)."""

    __tablename__ = "push_subscriptions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    p256dh: Mapped[str] = mapped_column(String(255), nullable=False)
    auth: Mapped[str] = mapped_column(String(255), nullable=False)
    user_agent: Mapped[str] = mapped_column(String(384), nullable=False, default="")
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (UniqueConstraint("user_id", "endpoint", name="uq_push_endpoint"),)


class NotificationPreference(Base, UUIDPrimaryKey, TimestampMixin):
    """Per-kind, per-channel opt-in. Absence of a row means "use the default"."""

    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[NotificationKind] = mapped_column(
        string_enum(NotificationKind, "notification_kind_pref"), nullable=False
    )
    channel: Mapped[NotificationChannel] = mapped_column(
        string_enum(NotificationChannel, "notification_channel"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    __table_args__ = (UniqueConstraint("user_id", "kind", "channel", name="uq_notification_pref"),)


class CloseFriend(Base, UUIDPrimaryKey, TimestampMixin):
    """The "close friends" list that gates close-friends-only stories."""

    __tablename__ = "close_friends"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    friend_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    __table_args__ = (UniqueConstraint("user_id", "friend_id", name="uq_close_friend"),)


class DataExport(Base, UUIDPrimaryKey, TimestampMixin):
    """GDPR-style export job."""

    __tablename__ = "data_exports"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    state: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    object_key: Mapped[str | None] = mapped_column(String(512))
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
