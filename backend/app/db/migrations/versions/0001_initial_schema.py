"""Initial schema: the full AstraSocial data model.

Generated from the SQLAlchemy metadata, then reviewed by hand. The partial indexes
(``postgresql_where=...``) are the important part — they keep the hot indexes small by
excluding soft-deleted and non-published rows.

Revision ID: 0001_initial
Revises:
Create Date: 2026-07-27 14:50:31.745792
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

import app.db.base

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Trigram matching powers the username/display-name autocomplete fallback when the
    # search engine is unavailable.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "hashtags",
        sa.Column("tag", sa.String(length=64), nullable=False),
        sa.Column("post_count", sa.Integer(), nullable=False),
        sa.Column("recent_post_count", sa.Integer(), nullable=False),
        sa.Column("trend_score", sa.Float(), nullable=False),
        sa.Column("is_blocked", sa.Boolean(), nullable=False),
        sa.Column("topic_slug", sa.String(length=64), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hashtags")),
        sa.UniqueConstraint("tag", name=op.f("uq_hashtags_tag")),
    )
    op.create_index(op.f("ix_hashtags_created_at"), "hashtags", ["created_at"], unique=False)
    op.create_index(op.f("ix_hashtags_topic_slug"), "hashtags", ["topic_slug"], unique=False)
    op.create_index("ix_hashtags_trend", "hashtags", ["trend_score", "post_count"], unique=False)
    op.create_table(
        "users",
        sa.Column("username", sa.String(length=30), nullable=False),
        sa.Column("username_lower", sa.String(length=30), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("phone", sa.String(length=24), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column("display_name", sa.String(length=64), nullable=False),
        sa.Column("bio", sa.Text(), nullable=False),
        sa.Column("pronouns", sa.String(length=32), nullable=True),
        sa.Column("links", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("location", sa.String(length=96), nullable=True),
        sa.Column("avatar_media_id", app.db.base.GUID(), nullable=True),
        sa.Column("cover_media_id", app.db.base.GUID(), nullable=True),
        sa.Column("accent_hue", sa.Integer(), nullable=False),
        sa.Column(
            "account_type",
            sa.Enum(
                "personal", "creator", "business", name="account_type", native_enum=False, length=48
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "unverified",
                "deactivated",
                "suspended",
                "shadow_banned",
                "pending_deletion",
                name="account_status",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("is_private", sa.Boolean(), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False),
        sa.Column("is_staff", sa.Boolean(), nullable=False),
        sa.Column("is_bot", sa.Boolean(), nullable=False),
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("phone_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deletion_scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("suspended_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("totp_secret", sa.String(length=64), nullable=True),
        sa.Column("totp_enabled", sa.Boolean(), nullable=False),
        sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_ip", sa.String(length=64), nullable=True),
        sa.Column("locale", sa.String(length=8), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("theme", sa.String(length=16), nullable=False),
        sa.Column(
            "presence_privacy",
            sa.Enum(
                "everyone",
                "followers",
                "nobody",
                name="presence_privacy",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("read_receipts_enabled", sa.Boolean(), nullable=False),
        sa.Column("allow_message_requests", sa.Boolean(), nullable=False),
        sa.Column("comment_keyword_filters", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("hide_like_counts", sa.Boolean(), nullable=False),
        sa.Column("follower_count", sa.Integer(), nullable=False),
        sa.Column("following_count", sa.Integer(), nullable=False),
        sa.Column("post_count", sa.Integer(), nullable=False),
        sa.Column("unread_notification_count", sa.Integer(), nullable=False),
        sa.Column("trust_score", sa.Float(), nullable=False),
        sa.Column("strike_count", sa.Integer(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "accent_hue >= 0 AND accent_hue <= 360", name=op.f("ck_users_accent_hue_range")
        ),
        sa.CheckConstraint("char_length(username) >= 2", name=op.f("ck_users_username_min_length")),
        sa.CheckConstraint(
            "email IS NOT NULL OR phone IS NOT NULL", name=op.f("ck_users_contact_required")
        ),
        sa.CheckConstraint(
            "follower_count >= 0", name=op.f("ck_users_follower_count_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["avatar_media_id"],
            ["medias.id"],
            name=op.f("fk_users_avatar_media_id_medias"),
            ondelete="SET NULL",
            use_alter=True,
        ),
        sa.ForeignKeyConstraint(
            ["cover_media_id"],
            ["medias.id"],
            name=op.f("fk_users_cover_media_id_medias"),
            ondelete="SET NULL",
            use_alter=True,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        sa.UniqueConstraint("phone", name=op.f("uq_users_phone")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
    )
    op.create_index(op.f("ix_users_created_at"), "users", ["created_at"], unique=False)
    op.create_index("ix_users_follower_count", "users", ["follower_count"], unique=False)
    op.create_index(op.f("ix_users_status"), "users", ["status"], unique=False)
    op.create_index("ix_users_status_created", "users", ["status", "created_at"], unique=False)
    op.create_index(op.f("ix_users_username_lower"), "users", ["username_lower"], unique=False)
    op.create_index(
        "ix_users_username_lower_live",
        "users",
        ["username_lower"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "webhook_events",
        sa.Column("provider", sa.String(length=24), nullable=False),
        sa.Column("external_event_id", sa.String(length=191), nullable=False),
        sa.Column("event_type", sa.String(length=96), nullable=False),
        sa.Column("payload", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_events")),
        sa.UniqueConstraint("provider", "external_event_id", name="uq_webhook_event"),
    )
    op.create_index(
        op.f("ix_webhook_events_created_at"), "webhook_events", ["created_at"], unique=False
    )
    op.create_table(
        "affinity_edges",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("target_id", app.db.base.GUID(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("interaction_count", sa.BigInteger(), nullable=False),
        sa.Column("last_interaction_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_signal", sa.String(length=32), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["target_id"],
            ["users.id"],
            name=op.f("fk_affinity_edges_target_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_affinity_edges_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_affinity_edges")),
        sa.UniqueConstraint("user_id", "target_id", name="uq_affinity_edge"),
    )
    op.create_index(
        op.f("ix_affinity_edges_created_at"), "affinity_edges", ["created_at"], unique=False
    )
    op.create_index("ix_affinity_user_score", "affinity_edges", ["user_id", "score"], unique=False)
    op.create_table(
        "announcements",
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("author_id", app.db.base.GUID(), nullable=True),
        sa.Column("audience", sa.String(length=32), nullable=False),
        sa.Column("locale", sa.String(length=8), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_dismissible", sa.Boolean(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_announcements_author_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_announcements")),
    )
    op.create_index(
        op.f("ix_announcements_created_at"), "announcements", ["created_at"], unique=False
    )
    op.create_table(
        "audit_logs",
        sa.Column("actor_id", app.db.base.GUID(), nullable=True),
        sa.Column("actor_kind", sa.String(length=16), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=True),
        sa.Column("target_id", app.db.base.GUID(), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("user_agent", sa.String(length=384), nullable=False),
        sa.Column("request_id", sa.String(length=32), nullable=True),
        sa.Column("changes", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_audit_logs_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index(op.f("ix_audit_logs_action"), "audit_logs", ["action"], unique=False)
    op.create_index(
        "ix_audit_logs_action_created", "audit_logs", ["action", "created_at"], unique=False
    )
    op.create_index(op.f("ix_audit_logs_actor_id"), "audit_logs", ["actor_id"], unique=False)
    op.create_index(
        "ix_audit_logs_target", "audit_logs", ["target_type", "target_id"], unique=False
    )
    op.create_table(
        "blocks",
        sa.Column("blocker_id", app.db.base.GUID(), nullable=False),
        sa.Column("blocked_id", app.db.base.GUID(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("blocker_id <> blocked_id", name=op.f("ck_blocks_no_self_block")),
        sa.ForeignKeyConstraint(
            ["blocked_id"],
            ["users.id"],
            name=op.f("fk_blocks_blocked_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["blocker_id"],
            ["users.id"],
            name=op.f("fk_blocks_blocker_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_blocks")),
        sa.UniqueConstraint("blocker_id", "blocked_id", name="uq_block_edge"),
    )
    op.create_index("ix_blocks_blocked", "blocks", ["blocked_id"], unique=False)
    op.create_index(op.f("ix_blocks_created_at"), "blocks", ["created_at"], unique=False)
    op.create_table(
        "bots",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("owner_id", app.db.base.GUID(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("webhook_url", sa.String(length=512), nullable=True),
        sa.Column("webhook_secret", sa.String(length=64), nullable=True),
        sa.Column("webhook_failure_count", sa.Integer(), nullable=False),
        sa.Column("webhook_disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("can_join_groups", sa.Boolean(), nullable=False),
        sa.Column("can_read_all_group_messages", sa.Boolean(), nullable=False),
        sa.Column("supports_inline", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("rate_limit_per_minute", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_bots_owner_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_bots_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bots")),
        sa.UniqueConstraint("user_id", name=op.f("uq_bots_user_id")),
    )
    op.create_index(op.f("ix_bots_created_at"), "bots", ["created_at"], unique=False)
    op.create_index(op.f("ix_bots_owner_id"), "bots", ["owner_id"], unique=False)
    op.create_index(op.f("ix_bots_token_hash"), "bots", ["token_hash"], unique=True)
    op.create_table(
        "chat_folders",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("name", sa.String(length=48), nullable=False),
        sa.Column("emoji", sa.String(length=16), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("include_kinds", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("include_chat_ids", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("exclude_chat_ids", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("exclude_muted", sa.Boolean(), nullable=False),
        sa.Column("exclude_read", sa.Boolean(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_chat_folders_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_folders")),
        sa.UniqueConstraint("user_id", "name", name="uq_chat_folder_name"),
    )
    op.create_index(
        op.f("ix_chat_folders_created_at"), "chat_folders", ["created_at"], unique=False
    )
    op.create_index(op.f("ix_chat_folders_user_id"), "chat_folders", ["user_id"], unique=False)
    op.create_table(
        "close_friends",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("friend_id", app.db.base.GUID(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["friend_id"],
            ["users.id"],
            name=op.f("fk_close_friends_friend_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_close_friends_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_close_friends")),
        sa.UniqueConstraint("user_id", "friend_id", name="uq_close_friend"),
    )
    op.create_index(
        op.f("ix_close_friends_created_at"), "close_friends", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_close_friends_friend_id"), "close_friends", ["friend_id"], unique=False
    )
    op.create_index(op.f("ix_close_friends_user_id"), "close_friends", ["user_id"], unique=False)
    op.create_table(
        "data_exports",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_data_exports_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_exports")),
    )
    op.create_index(
        op.f("ix_data_exports_created_at"), "data_exports", ["created_at"], unique=False
    )
    op.create_index(op.f("ix_data_exports_user_id"), "data_exports", ["user_id"], unique=False)
    op.create_table(
        "device_sessions",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("family_id", app.db.base.GUID(), nullable=False),
        sa.Column("refresh_token_hash", sa.String(length=64), nullable=False),
        sa.Column("parent_id", app.db.base.GUID(), nullable=True),
        sa.Column("device_name", sa.String(length=96), nullable=False),
        sa.Column("device_kind", sa.String(length=24), nullable=False),
        sa.Column("user_agent", sa.String(length=384), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("approx_location", sa.String(length=96), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=64), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["device_sessions.id"],
            name=op.f("fk_device_sessions_parent_id_device_sessions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_device_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_sessions")),
        sa.UniqueConstraint(
            "refresh_token_hash", name=op.f("uq_device_sessions_refresh_token_hash")
        ),
    )
    op.create_index(
        op.f("ix_device_sessions_created_at"), "device_sessions", ["created_at"], unique=False
    )
    op.create_index("ix_device_sessions_expires", "device_sessions", ["expires_at"], unique=False)
    op.create_index(
        op.f("ix_device_sessions_family_id"), "device_sessions", ["family_id"], unique=False
    )
    op.create_index(
        "ix_device_sessions_user_active", "device_sessions", ["user_id", "revoked_at"], unique=False
    )
    op.create_index(
        op.f("ix_device_sessions_user_id"), "device_sessions", ["user_id"], unique=False
    )
    op.create_table(
        "feature_flags",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("rollout_percentage", sa.Integer(), nullable=False),
        sa.Column("allowlist_user_ids", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("payload", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("updated_by_id", app.db.base.GUID(), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["users.id"],
            name=op.f("fk_feature_flags_updated_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feature_flags")),
        sa.UniqueConstraint("key", name=op.f("uq_feature_flags_key")),
    )
    op.create_index(
        op.f("ix_feature_flags_created_at"), "feature_flags", ["created_at"], unique=False
    )
    op.create_table(
        "follows",
        sa.Column("follower_id", app.db.base.GUID(), nullable=False),
        sa.Column("followee_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "active", "pending", "rejected", name="follow_state", native_enum=False, length=48
            ),
            nullable=False,
        ),
        sa.Column("notify_posts", sa.Boolean(), nullable=False),
        sa.Column("notify_stories", sa.Boolean(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("follower_id <> followee_id", name=op.f("ck_follows_no_self_follow")),
        sa.ForeignKeyConstraint(
            ["followee_id"],
            ["users.id"],
            name=op.f("fk_follows_followee_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["follower_id"],
            ["users.id"],
            name=op.f("fk_follows_follower_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_follows")),
        sa.UniqueConstraint("follower_id", "followee_id", name="uq_follow_edge"),
    )
    op.create_index(op.f("ix_follows_created_at"), "follows", ["created_at"], unique=False)
    op.create_index(
        "ix_follows_followee_active",
        "follows",
        ["followee_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("state = 'active'"),
    )
    op.create_index(
        "ix_follows_follower_active",
        "follows",
        ["follower_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("state = 'active'"),
    )
    op.create_index(
        "ix_follows_pending",
        "follows",
        ["followee_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_table(
        "likes",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "target_type",
            sa.Enum(
                "post",
                "comment",
                "story",
                "message",
                "reel",
                name="like_target",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("target_id", app.db.base.GUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_likes_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_likes")),
        sa.UniqueConstraint("user_id", "target_type", "target_id", name="uq_like_once"),
    )
    op.create_index(
        "ix_likes_target_created", "likes", ["target_type", "target_id", "created_at"], unique=False
    )
    op.create_index("ix_likes_user_created", "likes", ["user_id", "created_at"], unique=False)
    op.create_table(
        "medias",
        sa.Column("owner_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "image",
                "video",
                "audio",
                "voice",
                "video_note",
                "gif",
                "file",
                "sticker",
                name="media_kind",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column(
            "state",
            sa.Enum(
                "pending",
                "uploading",
                "processing",
                "ready",
                "failed",
                "quarantined",
                name="media_state",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("bucket", sa.String(length=96), nullable=False),
        sa.Column("mime_type", sa.String(length=96), nullable=False),
        sa.Column("declared_mime_type", sa.String(length=96), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("frame_rate", sa.Float(), nullable=True),
        sa.Column("bitrate", sa.Integer(), nullable=True),
        sa.Column("has_audio", sa.Boolean(), nullable=False),
        sa.Column("blurhash", sa.String(length=48), nullable=True),
        sa.Column("average_color", sa.String(length=9), nullable=True),
        sa.Column("alt_text", sa.Text(), nullable=False),
        sa.Column("poster_key", sa.String(length=512), nullable=True),
        sa.Column("hls_playlist_key", sa.String(length=512), nullable=True),
        sa.Column("waveform", app.db.base.JSONBOrJSON(), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        sa.Column("upload_id", sa.String(length=191), nullable=True),
        sa.Column("chunks_received", sa.Integer(), nullable=False),
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("nsfw_score", sa.Float(), nullable=True),
        sa.Column("malware_scanned", sa.Boolean(), nullable=False),
        sa.Column("exif_stripped", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_medias_size_non_negative")),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_medias_owner_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_medias")),
        sa.UniqueConstraint("bucket", "object_key", name="uq_media_object"),
    )
    op.create_index(op.f("ix_medias_created_at"), "medias", ["created_at"], unique=False)
    op.create_index(op.f("ix_medias_owner_id"), "medias", ["owner_id"], unique=False)
    op.create_index(
        "ix_medias_owner_state_created", "medias", ["owner_id", "state", "created_at"], unique=False
    )
    op.create_index(op.f("ix_medias_sha256"), "medias", ["sha256"], unique=False)
    op.create_index(op.f("ix_medias_state"), "medias", ["state"], unique=False)
    op.create_table(
        "mutes",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("muted_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "scope",
            sa.Enum("posts", "stories", "all", name="mute_scope", native_enum=False, length=48),
            nullable=False,
        ),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("user_id <> muted_id", name=op.f("ck_mutes_no_self_mute")),
        sa.ForeignKeyConstraint(
            ["muted_id"], ["users.id"], name=op.f("fk_mutes_muted_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_mutes_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mutes")),
        sa.UniqueConstraint("user_id", "muted_id", name="uq_mute_edge"),
    )
    op.create_index(op.f("ix_mutes_created_at"), "mutes", ["created_at"], unique=False)
    op.create_table(
        "notification_preferences",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "follow",
                "follow_request",
                "follow_accepted",
                "like",
                "comment",
                "comment_reply",
                "comment_like",
                "mention",
                "tag",
                "story_reaction",
                "story_mention",
                "message",
                "channel_post",
                "chat_invite",
                "join_request",
                "call_missed",
                "live_started",
                "post_from_following",
                "subscription",
                "tip",
                "moderation",
                "announcement",
                name="notification_kind_pref",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column(
            "channel",
            sa.Enum(
                "in_app", "push", "email", name="notification_channel", native_enum=False, length=48
            ),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notification_preferences_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification_preferences")),
        sa.UniqueConstraint("user_id", "kind", "channel", name="uq_notification_pref"),
    )
    op.create_index(
        op.f("ix_notification_preferences_created_at"),
        "notification_preferences",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_preferences_user_id"),
        "notification_preferences",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "notifications",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("actor_id", app.db.base.GUID(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "follow",
                "follow_request",
                "follow_accepted",
                "like",
                "comment",
                "comment_reply",
                "comment_like",
                "mention",
                "tag",
                "story_reaction",
                "story_mention",
                "message",
                "channel_post",
                "chat_invite",
                "join_request",
                "call_missed",
                "live_started",
                "post_from_following",
                "subscription",
                "tip",
                "moderation",
                "announcement",
                name="notification_kind",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("target_type", sa.String(length=24), nullable=True),
        sa.Column("target_id", app.db.base.GUID(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("payload", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("deep_link", sa.String(length=512), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("push_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("email_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_notifications_actor_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notifications_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index(
        "ix_notifications_batch",
        "notifications",
        ["user_id", "kind", "target_type", "target_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_user_created", "notifications", ["user_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_notifications_user_unread",
        "notifications",
        ["user_id"],
        unique=False,
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.create_table(
        "oauth_accounts",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "provider",
            sa.Enum("google", "apple", name="oauth_provider", native_enum=False, length=48),
            nullable=False,
        ),
        sa.Column("provider_account_id", sa.String(length=191), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("raw_profile", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_oauth_accounts_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_oauth_accounts")),
        sa.UniqueConstraint("provider", "provider_account_id", name="uq_oauth_provider_account"),
    )
    op.create_index(
        op.f("ix_oauth_accounts_created_at"), "oauth_accounts", ["created_at"], unique=False
    )
    op.create_index(op.f("ix_oauth_accounts_user_id"), "oauth_accounts", ["user_id"], unique=False)
    op.create_table(
        "push_subscriptions",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("p256dh", sa.String(length=255), nullable=False),
        sa.Column("auth", sa.String(length=255), nullable=False),
        sa.Column("user_agent", sa.String(length=384), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_push_subscriptions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_push_subscriptions")),
        sa.UniqueConstraint("user_id", "endpoint", name="uq_push_endpoint"),
    )
    op.create_index(
        op.f("ix_push_subscriptions_created_at"), "push_subscriptions", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_push_subscriptions_user_id"), "push_subscriptions", ["user_id"], unique=False
    )
    op.create_table(
        "recovery_codes",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_recovery_codes_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_codes")),
        sa.UniqueConstraint("user_id", "code_hash", name="uq_recovery_code"),
    )
    op.create_index(
        op.f("ix_recovery_codes_created_at"), "recovery_codes", ["created_at"], unique=False
    )
    op.create_index(op.f("ix_recovery_codes_user_id"), "recovery_codes", ["user_id"], unique=False)
    op.create_table(
        "reports",
        sa.Column("reporter_id", app.db.base.GUID(), nullable=True),
        sa.Column(
            "target_type",
            sa.Enum(
                "post",
                "comment",
                "user",
                "message",
                "chat",
                "channel",
                "story",
                name="report_target",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("target_id", app.db.base.GUID(), nullable=False),
        sa.Column("target_owner_id", app.db.base.GUID(), nullable=True),
        sa.Column(
            "reason",
            sa.Enum(
                "spam",
                "nudity",
                "hate_speech",
                "violence",
                "harassment",
                "self_harm",
                "misinformation",
                "impersonation",
                "intellectual_property",
                "illegal",
                "other",
                name="report_reason",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "open",
                "triaged",
                "actioned",
                "dismissed",
                "escalated",
                name="report_state",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("automated_score", sa.Float(), nullable=True),
        sa.Column("duplicate_count", sa.Integer(), nullable=False),
        sa.Column("assigned_to_id", app.db.base.GUID(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=False),
        sa.Column("snapshot", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to_id"],
            ["users.id"],
            name=op.f("fk_reports_assigned_to_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reporter_id"],
            ["users.id"],
            name=op.f("fk_reports_reporter_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["target_owner_id"],
            ["users.id"],
            name=op.f("fk_reports_target_owner_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reports")),
        sa.UniqueConstraint("reporter_id", "target_type", "target_id", name="uq_report_once"),
    )
    op.create_index(op.f("ix_reports_created_at"), "reports", ["created_at"], unique=False)
    op.create_index(
        "ix_reports_queue",
        "reports",
        ["priority", "created_at"],
        unique=False,
        postgresql_where=sa.text("state IN ('open', 'triaged', 'escalated')"),
    )
    op.create_index(op.f("ix_reports_reporter_id"), "reports", ["reporter_id"], unique=False)
    op.create_index("ix_reports_target", "reports", ["target_type", "target_id"], unique=False)
    op.create_index(
        op.f("ix_reports_target_owner_id"), "reports", ["target_owner_id"], unique=False
    )
    op.create_table(
        "restrictions",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("restricted_id", app.db.base.GUID(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "user_id <> restricted_id", name=op.f("ck_restrictions_no_self_restrict")
        ),
        sa.ForeignKeyConstraint(
            ["restricted_id"],
            ["users.id"],
            name=op.f("fk_restrictions_restricted_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_restrictions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_restrictions")),
        sa.UniqueConstraint("user_id", "restricted_id", name="uq_restriction_edge"),
    )
    op.create_index(
        op.f("ix_restrictions_created_at"), "restrictions", ["created_at"], unique=False
    )
    op.create_table(
        "sticker_packs",
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=96), nullable=False),
        sa.Column("owner_id", app.db.base.GUID(), nullable=True),
        sa.Column("is_animated", sa.Boolean(), nullable=False),
        sa.Column("is_official", sa.Boolean(), nullable=False),
        sa.Column("install_count", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_sticker_packs_owner_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sticker_packs")),
        sa.UniqueConstraint("slug", name=op.f("uq_sticker_packs_slug")),
    )
    op.create_index(
        op.f("ix_sticker_packs_created_at"), "sticker_packs", ["created_at"], unique=False
    )
    op.create_table(
        "verification_codes",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "channel",
            sa.Enum("email", "phone", name="verification_channel", native_enum=False, length=48),
            nullable=False,
        ),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("destination", sa.String(length=320), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_verification_codes_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verification_codes")),
    )
    op.create_index(
        op.f("ix_verification_codes_code_hash"), "verification_codes", ["code_hash"], unique=False
    )
    op.create_index(
        op.f("ix_verification_codes_created_at"), "verification_codes", ["created_at"], unique=False
    )
    op.create_index(
        "ix_verification_codes_lookup",
        "verification_codes",
        ["user_id", "purpose", "consumed_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_verification_codes_user_id"), "verification_codes", ["user_id"], unique=False
    )
    op.create_table(
        "audio_tracks",
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("artist", sa.String(length=160), nullable=False),
        sa.Column("media_id", app.db.base.GUID(), nullable=True),
        sa.Column("source_post_id", app.db.base.GUID(), nullable=True),
        sa.Column("owner_id", app.db.base.GUID(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("is_original", sa.Boolean(), nullable=False),
        sa.Column("is_licensed", sa.Boolean(), nullable=False),
        sa.Column("use_count", sa.Integer(), nullable=False),
        sa.Column("cover_media_id", app.db.base.GUID(), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["cover_media_id"],
            ["medias.id"],
            name=op.f("fk_audio_tracks_cover_media_id_medias"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["medias.id"],
            name=op.f("fk_audio_tracks_media_id_medias"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_audio_tracks_owner_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audio_tracks")),
    )
    op.create_index(
        op.f("ix_audio_tracks_created_at"), "audio_tracks", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_audio_tracks_source_post_id"), "audio_tracks", ["source_post_id"], unique=False
    )
    op.create_index("ix_audio_tracks_use_count", "audio_tracks", ["use_count"], unique=False)
    op.create_table(
        "bot_commands",
        sa.Column("bot_id", app.db.base.GUID(), nullable=False),
        sa.Column("command", sa.String(length=32), nullable=False),
        sa.Column("description", sa.String(length=256), nullable=False),
        sa.Column("scope", sa.String(length=24), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f("fk_bot_commands_bot_id_bots"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bot_commands")),
        sa.UniqueConstraint("bot_id", "command", "scope", name="uq_bot_command"),
    )
    op.create_index(op.f("ix_bot_commands_bot_id"), "bot_commands", ["bot_id"], unique=False)
    op.create_index(
        op.f("ix_bot_commands_created_at"), "bot_commands", ["created_at"], unique=False
    )
    op.create_table(
        "bot_updates",
        sa.Column("bot_id", app.db.base.GUID(), nullable=False),
        sa.Column("update_kind", sa.String(length=32), nullable=False),
        sa.Column("payload", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f("fk_bot_updates_bot_id_bots"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bot_updates")),
    )
    op.create_index(
        "ix_bot_updates_pending",
        "bot_updates",
        ["bot_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("acknowledged_at IS NULL"),
    )
    op.create_table(
        "chats",
        sa.Column(
            "kind",
            sa.Enum("direct", "group", "channel", name="chat_kind", native_enum=False, length=48),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("about", sa.Text(), nullable=False),
        sa.Column("username", sa.String(length=32), nullable=True),
        sa.Column("photo_media_id", app.db.base.GUID(), nullable=True),
        sa.Column("creator_id", app.db.base.GUID(), nullable=True),
        sa.Column("dm_key", sa.String(length=80), nullable=True),
        sa.Column("is_public", sa.Boolean(), nullable=False),
        sa.Column("is_forum", sa.Boolean(), nullable=False),
        sa.Column("is_broadcast", sa.Boolean(), nullable=False),
        sa.Column("is_paid", sa.Boolean(), nullable=False),
        sa.Column("join_requires_approval", sa.Boolean(), nullable=False),
        sa.Column("slow_mode_seconds", sa.Integer(), nullable=False),
        sa.Column("self_destruct_seconds", sa.Integer(), nullable=False),
        sa.Column("default_permissions", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("anti_spam_enabled", sa.Boolean(), nullable=False),
        sa.Column("linked_chat_id", app.db.base.GUID(), nullable=True),
        sa.Column("member_count", sa.Integer(), nullable=False),
        sa.Column("message_count", sa.Integer(), nullable=False),
        sa.Column("last_message_id", app.db.base.GUID(), nullable=True),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pinned_message_id", app.db.base.GUID(), nullable=True),
        sa.Column("e2e_enabled", sa.Boolean(), nullable=False),
        sa.Column("e2e_public_keys", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind <> 'direct' OR dm_key IS NOT NULL", name=op.f("ck_chats_direct_chat_needs_dm_key")
        ),
        sa.CheckConstraint("slow_mode_seconds >= 0", name=op.f("ck_chats_slow_mode_non_negative")),
        sa.ForeignKeyConstraint(
            ["creator_id"],
            ["users.id"],
            name=op.f("fk_chats_creator_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["linked_chat_id"],
            ["chats.id"],
            name=op.f("fk_chats_linked_chat_id_chats"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["photo_media_id"],
            ["medias.id"],
            name=op.f("fk_chats_photo_media_id_medias"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chats")),
        sa.UniqueConstraint("dm_key", name=op.f("uq_chats_dm_key")),
        sa.UniqueConstraint("username", name=op.f("uq_chats_username")),
    )
    op.create_index(op.f("ix_chats_created_at"), "chats", ["created_at"], unique=False)
    op.create_index(op.f("ix_chats_creator_id"), "chats", ["creator_id"], unique=False)
    op.create_index(
        "ix_chats_kind_last_message", "chats", ["kind", "last_message_at"], unique=False
    )
    op.create_index(op.f("ix_chats_last_message_at"), "chats", ["last_message_at"], unique=False)
    op.create_index(
        "ix_chats_public_channels",
        "chats",
        ["username"],
        unique=False,
        postgresql_where=sa.text("kind = 'channel' AND is_public = true"),
    )
    op.create_table(
        "collections",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("cover_media_id", app.db.base.GUID(), nullable=True),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["cover_media_id"],
            ["medias.id"],
            name=op.f("fk_collections_cover_media_id_medias"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_collections_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_collections")),
        sa.UniqueConstraint("user_id", "name", name="uq_collection_name"),
    )
    op.create_index(op.f("ix_collections_created_at"), "collections", ["created_at"], unique=False)
    op.create_index(op.f("ix_collections_user_id"), "collections", ["user_id"], unique=False)
    op.create_table(
        "highlights",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("title", sa.String(length=64), nullable=False),
        sa.Column("cover_media_id", app.db.base.GUID(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["cover_media_id"],
            ["medias.id"],
            name=op.f("fk_highlights_cover_media_id_medias"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_highlights_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_highlights")),
    )
    op.create_index(op.f("ix_highlights_created_at"), "highlights", ["created_at"], unique=False)
    op.create_index(op.f("ix_highlights_user_id"), "highlights", ["user_id"], unique=False)
    op.create_table(
        "live_streams",
        sa.Column("author_id", app.db.base.GUID(), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("ingest_key", sa.String(length=64), nullable=False),
        sa.Column("playback_url", sa.String(length=512), nullable=True),
        sa.Column("viewer_count", sa.Integer(), nullable=False),
        sa.Column("peak_viewer_count", sa.Integer(), nullable=False),
        sa.Column("heart_count", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("vod_media_id", app.db.base.GUID(), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_live_streams_author_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["vod_media_id"],
            ["medias.id"],
            name=op.f("fk_live_streams_vod_media_id_medias"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_live_streams")),
    )
    op.create_index(op.f("ix_live_streams_author_id"), "live_streams", ["author_id"], unique=False)
    op.create_index(
        op.f("ix_live_streams_created_at"), "live_streams", ["created_at"], unique=False
    )
    op.create_table(
        "media_renditions",
        sa.Column("media_id", app.db.base.GUID(), nullable=False),
        sa.Column("label", sa.String(length=24), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("mime_type", sa.String(length=96), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("bitrate", sa.Integer(), nullable=True),
        sa.Column("is_hls", sa.Boolean(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["medias.id"],
            name=op.f("fk_media_renditions_media_id_medias"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_renditions")),
        sa.UniqueConstraint("media_id", "label", name="uq_rendition_label"),
    )
    op.create_index(
        op.f("ix_media_renditions_created_at"), "media_renditions", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_media_renditions_media_id"), "media_renditions", ["media_id"], unique=False
    )
    op.create_table(
        "moderation_actions",
        sa.Column("report_id", app.db.base.GUID(), nullable=True),
        sa.Column("moderator_id", app.db.base.GUID(), nullable=True),
        sa.Column("subject_user_id", app.db.base.GUID(), nullable=True),
        sa.Column(
            "target_type",
            sa.Enum(
                "post",
                "comment",
                "user",
                "message",
                "chat",
                "channel",
                "story",
                name="action_target",
                native_enum=False,
                length=48,
            ),
            nullable=True,
        ),
        sa.Column("target_id", app.db.base.GUID(), nullable=True),
        sa.Column(
            "verdict",
            sa.Enum(
                "no_action",
                "warning",
                "content_removed",
                "content_limited",
                "shadow_ban",
                "temp_suspension",
                "permanent_ban",
                name="moderation_verdict",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_automated", sa.Boolean(), nullable=False),
        sa.Column("reverted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["moderator_id"],
            ["users.id"],
            name=op.f("fk_moderation_actions_moderator_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["reports.id"],
            name=op.f("fk_moderation_actions_report_id_reports"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["subject_user_id"],
            ["users.id"],
            name=op.f("fk_moderation_actions_subject_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_moderation_actions")),
    )
    op.create_index(
        op.f("ix_moderation_actions_created_at"), "moderation_actions", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_moderation_actions_report_id"), "moderation_actions", ["report_id"], unique=False
    )
    op.create_index(
        op.f("ix_moderation_actions_subject_user_id"),
        "moderation_actions",
        ["subject_user_id"],
        unique=False,
    )
    op.create_table(
        "stickers",
        sa.Column("pack_id", app.db.base.GUID(), nullable=False),
        sa.Column("emoji", sa.String(length=16), nullable=False),
        sa.Column("media_id", app.db.base.GUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["medias.id"],
            name=op.f("fk_stickers_media_id_medias"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["pack_id"],
            ["sticker_packs.id"],
            name=op.f("fk_stickers_pack_id_sticker_packs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stickers")),
    )
    op.create_index(op.f("ix_stickers_created_at"), "stickers", ["created_at"], unique=False)
    op.create_index(op.f("ix_stickers_pack_id"), "stickers", ["pack_id"], unique=False)
    op.create_table(
        "stories",
        sa.Column("author_id", app.db.base.GUID(), nullable=False),
        sa.Column("media_id", app.db.base.GUID(), nullable=False),
        sa.Column("caption", sa.Text(), nullable=False),
        sa.Column(
            "visibility",
            sa.Enum(
                "public",
                "followers",
                "close_friends",
                "private",
                name="story_visibility",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("allow_replies", sa.Boolean(), nullable=False),
        sa.Column("allow_sharing", sa.Boolean(), nullable=False),
        sa.Column("view_count", sa.Integer(), nullable=False),
        sa.Column("reaction_count", sa.Integer(), nullable=False),
        sa.Column("reply_count", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_stories_author_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["media_id"], ["medias.id"], name=op.f("fk_stories_media_id_medias"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stories")),
    )
    op.create_index(
        "ix_stories_author_active",
        "stories",
        ["author_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(op.f("ix_stories_created_at"), "stories", ["created_at"], unique=False)
    op.create_index("ix_stories_expires", "stories", ["expires_at"], unique=False)
    op.create_table(
        "appeals",
        sa.Column("action_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "pending", "upheld", "overturned", name="appeal_state", native_enum=False, length=48
            ),
            nullable=False,
        ),
        sa.Column("reviewer_id", app.db.base.GUID(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["action_id"],
            ["moderation_actions.id"],
            name=op.f("fk_appeals_action_id_moderation_actions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reviewer_id"],
            ["users.id"],
            name=op.f("fk_appeals_reviewer_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_appeals_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_appeals")),
        sa.UniqueConstraint("action_id", "user_id", name="uq_appeal_once"),
    )
    op.create_index(op.f("ix_appeals_action_id"), "appeals", ["action_id"], unique=False)
    op.create_index(op.f("ix_appeals_created_at"), "appeals", ["created_at"], unique=False)
    op.create_index(op.f("ix_appeals_user_id"), "appeals", ["user_id"], unique=False)
    op.create_table(
        "calls",
        sa.Column("chat_id", app.db.base.GUID(), nullable=True),
        sa.Column("initiator_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "audio",
                "video",
                "group_audio",
                "group_video",
                name="call_kind",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column(
            "state",
            sa.Enum(
                "ringing",
                "active",
                "ended",
                "declined",
                "missed",
                "failed",
                name="call_state",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column("end_reason", sa.String(length=32), nullable=True),
        sa.Column("is_video", sa.Boolean(), nullable=False),
        sa.Column("quality_stats", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["chat_id"], ["chats.id"], name=op.f("fk_calls_chat_id_chats"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["initiator_id"],
            ["users.id"],
            name=op.f("fk_calls_initiator_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calls")),
    )
    op.create_index(op.f("ix_calls_chat_id"), "calls", ["chat_id"], unique=False)
    op.create_index(op.f("ix_calls_created_at"), "calls", ["created_at"], unique=False)
    op.create_index(
        "ix_calls_initiator_created", "calls", ["initiator_id", "created_at"], unique=False
    )
    op.create_index(op.f("ix_calls_initiator_id"), "calls", ["initiator_id"], unique=False)
    op.create_table(
        "chat_members",
        sa.Column("chat_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "owner",
                "admin",
                "member",
                "restricted",
                "banned",
                "left",
                name="chat_member_role",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("custom_title", sa.String(length=32), nullable=True),
        sa.Column("admin_rights", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("permission_overrides", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("invited_by_id", app.db.base.GUID(), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("banned_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restricted_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_read_message_id", app.db.base.GUID(), nullable=True),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unread_count", sa.Integer(), nullable=False),
        sa.Column("unread_mention_count", sa.Integer(), nullable=False),
        sa.Column("is_pinned", sa.Boolean(), nullable=False),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("muted_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mute_forever", sa.Boolean(), nullable=False),
        sa.Column("wallpaper", sa.String(length=96), nullable=True),
        sa.Column("draft_text", sa.Text(), nullable=False),
        sa.Column("draft_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("folder_id", app.db.base.GUID(), nullable=True),
        sa.Column("last_message_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("unread_count >= 0", name=op.f("ck_chat_members_unread_non_negative")),
        sa.ForeignKeyConstraint(
            ["chat_id"],
            ["chats.id"],
            name=op.f("fk_chat_members_chat_id_chats"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["folder_id"],
            ["chat_folders.id"],
            name=op.f("fk_chat_members_folder_id_chat_folders"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_id"],
            ["users.id"],
            name=op.f("fk_chat_members_invited_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_chat_members_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_members")),
        sa.UniqueConstraint("chat_id", "user_id", name="uq_chat_member"),
    )
    op.create_index("ix_chat_members_chat_role", "chat_members", ["chat_id", "role"], unique=False)
    op.create_index(
        op.f("ix_chat_members_created_at"), "chat_members", ["created_at"], unique=False
    )
    op.create_index(
        "ix_chat_members_user_active",
        "chat_members",
        ["user_id", "is_archived"],
        unique=False,
        postgresql_where=sa.text("role NOT IN ('left', 'banned')"),
    )
    op.create_table(
        "chat_topics",
        sa.Column("chat_id", app.db.base.GUID(), nullable=False),
        sa.Column("title", sa.String(length=96), nullable=False),
        sa.Column("icon_emoji", sa.String(length=16), nullable=False),
        sa.Column("creator_id", app.db.base.GUID(), nullable=True),
        sa.Column("is_closed", sa.Boolean(), nullable=False),
        sa.Column("is_pinned", sa.Boolean(), nullable=False),
        sa.Column("is_general", sa.Boolean(), nullable=False),
        sa.Column("message_count", sa.Integer(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["chat_id"], ["chats.id"], name=op.f("fk_chat_topics_chat_id_chats"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["creator_id"],
            ["users.id"],
            name=op.f("fk_chat_topics_creator_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_topics")),
    )
    op.create_index(
        "ix_chat_topics_chat_activity", "chat_topics", ["chat_id", "last_message_at"], unique=False
    )
    op.create_index(op.f("ix_chat_topics_chat_id"), "chat_topics", ["chat_id"], unique=False)
    op.create_index(op.f("ix_chat_topics_created_at"), "chat_topics", ["created_at"], unique=False)
    op.create_table(
        "highlight_items",
        sa.Column("highlight_id", app.db.base.GUID(), nullable=False),
        sa.Column("story_id", app.db.base.GUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["highlight_id"],
            ["highlights.id"],
            name=op.f("fk_highlight_items_highlight_id_highlights"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["story_id"],
            ["stories.id"],
            name=op.f("fk_highlight_items_story_id_stories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_highlight_items")),
        sa.UniqueConstraint("highlight_id", "story_id", name="uq_highlight_item"),
    )
    op.create_index(
        op.f("ix_highlight_items_created_at"), "highlight_items", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_highlight_items_highlight_id"), "highlight_items", ["highlight_id"], unique=False
    )
    op.create_table(
        "invite_links",
        sa.Column("chat_id", app.db.base.GUID(), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("creator_id", app.db.base.GUID(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("member_limit", sa.Integer(), nullable=True),
        sa.Column("requires_approval", sa.Boolean(), nullable=False),
        sa.Column("use_count", sa.Integer(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["chat_id"],
            ["chats.id"],
            name=op.f("fk_invite_links_chat_id_chats"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["creator_id"],
            ["users.id"],
            name=op.f("fk_invite_links_creator_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invite_links")),
        sa.UniqueConstraint("code", name=op.f("uq_invite_links_code")),
    )
    op.create_index(op.f("ix_invite_links_chat_id"), "invite_links", ["chat_id"], unique=False)
    op.create_index(
        op.f("ix_invite_links_created_at"), "invite_links", ["created_at"], unique=False
    )
    op.create_table(
        "posts",
        sa.Column("author_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "image",
                "carousel",
                "video",
                "reel",
                "repost",
                name="post_kind",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column(
            "state",
            sa.Enum(
                "draft",
                "scheduled",
                "published",
                "archived",
                "removed",
                name="post_state",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column(
            "visibility",
            sa.Enum(
                "public",
                "followers",
                "close_friends",
                "private",
                name="post_visibility",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("caption", sa.Text(), nullable=False),
        sa.Column("caption_entities", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("location_name", sa.String(length=160), nullable=True),
        sa.Column("location_lat", sa.Float(), nullable=True),
        sa.Column("location_lng", sa.Float(), nullable=True),
        sa.Column("audio_track_id", app.db.base.GUID(), nullable=True),
        sa.Column("remix_of_id", app.db.base.GUID(), nullable=True),
        sa.Column("allows_remix", sa.Boolean(), nullable=False),
        sa.Column("repost_of_id", app.db.base.GUID(), nullable=True),
        sa.Column("comments_enabled", sa.Boolean(), nullable=False),
        sa.Column("hide_like_count", sa.Boolean(), nullable=False),
        sa.Column("is_pinned", sa.Boolean(), nullable=False),
        sa.Column("is_sensitive", sa.Boolean(), nullable=False),
        sa.Column("nsfw_score", sa.Float(), nullable=True),
        sa.Column("is_ad", sa.Boolean(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("like_count", sa.Integer(), nullable=False),
        sa.Column("comment_count", sa.Integer(), nullable=False),
        sa.Column("save_count", sa.Integer(), nullable=False),
        sa.Column("share_count", sa.Integer(), nullable=False),
        sa.Column("view_count", sa.Integer(), nullable=False),
        sa.Column("impression_count", sa.Integer(), nullable=False),
        sa.Column("reach_count", sa.Integer(), nullable=False),
        sa.Column("engagement_score", sa.Float(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(location_lat IS NULL) = (location_lng IS NULL)",
            name=op.f("ck_posts_location_pair_complete"),
        ),
        sa.CheckConstraint(
            "like_count >= 0 AND comment_count >= 0", name=op.f("ck_posts_counters_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["audio_track_id"],
            ["audio_tracks.id"],
            name=op.f("fk_posts_audio_track_id_audio_tracks"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_posts_author_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["remix_of_id"],
            ["posts.id"],
            name=op.f("fk_posts_remix_of_id_posts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["repost_of_id"],
            ["posts.id"],
            name=op.f("fk_posts_repost_of_id_posts"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_posts")),
    )
    op.create_index(op.f("ix_posts_audio_track_id"), "posts", ["audio_track_id"], unique=False)
    op.create_index(
        "ix_posts_author_created_live",
        "posts",
        ["author_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL AND state = 'published'"),
    )
    op.create_index(op.f("ix_posts_created_at"), "posts", ["created_at"], unique=False)
    op.create_index("ix_posts_kind_created", "posts", ["kind", "created_at"], unique=False)
    op.create_index(
        "ix_posts_published_created",
        "posts",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL AND state = 'published'"),
    )
    op.create_index(
        "ix_posts_reels_ranked",
        "posts",
        ["engagement_score", "created_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL AND kind = 'reel' AND state = 'published'"),
    )
    op.create_index(
        "ix_posts_scheduled_due",
        "posts",
        ["scheduled_at"],
        unique=False,
        postgresql_where=sa.text("state = 'scheduled'"),
    )
    op.create_table(
        "products",
        sa.Column(
            "kind",
            sa.Enum(
                "creator_subscription",
                "paid_channel",
                "tip",
                "platform_plus",
                name="product_kind",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("creator_id", app.db.base.GUID(), nullable=True),
        sa.Column("chat_id", app.db.base.GUID(), nullable=True),
        sa.Column("name", sa.String(length=96), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("price_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("interval", sa.String(length=16), nullable=True),
        sa.Column("external_price_id", sa.String(length=191), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("benefits", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("price_minor >= 0", name=op.f("ck_products_price_non_negative")),
        sa.ForeignKeyConstraint(
            ["chat_id"], ["chats.id"], name=op.f("fk_products_chat_id_chats"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["creator_id"],
            ["users.id"],
            name=op.f("fk_products_creator_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_products")),
    )
    op.create_index(op.f("ix_products_created_at"), "products", ["created_at"], unique=False)
    op.create_index(op.f("ix_products_creator_id"), "products", ["creator_id"], unique=False)
    op.create_table(
        "read_receipts",
        sa.Column("chat_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("up_to_seq", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["chat_id"],
            ["chats.id"],
            name=op.f("fk_read_receipts_chat_id_chats"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_read_receipts_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_read_receipts")),
        sa.UniqueConstraint("chat_id", "user_id", name="uq_read_receipt"),
    )
    op.create_index(
        "ix_read_receipts_chat_seq", "read_receipts", ["chat_id", "up_to_seq"], unique=False
    )
    op.create_table(
        "story_stickers",
        sa.Column("story_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "poll",
                "question",
                "quiz",
                "slider",
                "mention",
                "link",
                "location",
                "hashtag",
                "music",
                name="sticker_kind",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("geometry", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("payload", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("target_user_id", app.db.base.GUID(), nullable=True),
        sa.Column("vote_count", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["story_id"],
            ["stories.id"],
            name=op.f("fk_story_stickers_story_id_stories"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_user_id"],
            ["users.id"],
            name=op.f("fk_story_stickers_target_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_story_stickers")),
    )
    op.create_index(
        op.f("ix_story_stickers_created_at"), "story_stickers", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_story_stickers_story_id"), "story_stickers", ["story_id"], unique=False
    )
    op.create_table(
        "story_views",
        sa.Column("story_id", app.db.base.GUID(), nullable=False),
        sa.Column("viewer_id", app.db.base.GUID(), nullable=False),
        sa.Column("reaction_emoji", sa.String(length=16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["story_id"],
            ["stories.id"],
            name=op.f("fk_story_views_story_id_stories"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["viewer_id"],
            ["users.id"],
            name=op.f("fk_story_views_viewer_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_story_views")),
        sa.UniqueConstraint("story_id", "viewer_id", name="uq_story_view_once"),
    )
    op.create_index(
        "ix_story_views_story_created", "story_views", ["story_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_story_views_viewer", "story_views", ["viewer_id", "created_at"], unique=False
    )
    op.create_table(
        "ad_slots",
        sa.Column("advertiser_id", app.db.base.GUID(), nullable=True),
        sa.Column("post_id", app.db.base.GUID(), nullable=True),
        sa.Column("placement", sa.String(length=24), nullable=False),
        sa.Column("every_n", sa.Integer(), nullable=False),
        sa.Column("target_locales", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("budget_minor", sa.Integer(), nullable=False),
        sa.Column("spent_minor", sa.Integer(), nullable=False),
        sa.Column("impression_count", sa.Integer(), nullable=False),
        sa.Column("click_count", sa.Integer(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["advertiser_id"],
            ["users.id"],
            name=op.f("fk_ad_slots_advertiser_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_ad_slots_post_id_posts"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ad_slots")),
    )
    op.create_index("ix_ad_slots_active", "ad_slots", ["placement", "is_active"], unique=False)
    op.create_index(op.f("ix_ad_slots_created_at"), "ad_slots", ["created_at"], unique=False)
    op.create_table(
        "call_participants",
        sa.Column("call_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_muted", sa.Boolean(), nullable=False),
        sa.Column("is_video_enabled", sa.Boolean(), nullable=False),
        sa.Column("answered", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["call_id"],
            ["calls.id"],
            name=op.f("fk_call_participants_call_id_calls"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_call_participants_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_call_participants")),
        sa.UniqueConstraint("call_id", "user_id", name="uq_call_participant"),
    )
    op.create_index(
        "ix_call_participants_user", "call_participants", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "comments",
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("author_id", app.db.base.GUID(), nullable=False),
        sa.Column("parent_id", app.db.base.GUID(), nullable=True),
        sa.Column("root_id", app.db.base.GUID(), nullable=True),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("entities", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "visible",
                "pending",
                "hidden",
                "removed",
                name="comment_state",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("filtered_reason", sa.String(length=64), nullable=True),
        sa.Column("like_count", sa.Integer(), nullable=False),
        sa.Column("reply_count", sa.Integer(), nullable=False),
        sa.Column("is_pinned", sa.Boolean(), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("char_length(body) > 0", name=op.f("ck_comments_comment_not_empty")),
        sa.CheckConstraint("depth >= 0 AND depth <= 2", name=op.f("ck_comments_comment_max_depth")),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_comments_author_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["comments.id"],
            name=op.f("fk_comments_parent_id_comments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_comments_post_id_posts"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comments")),
    )
    op.create_index(
        "ix_comments_author_created", "comments", ["author_id", "created_at"], unique=False
    )
    op.create_index(op.f("ix_comments_created_at"), "comments", ["created_at"], unique=False)
    op.create_index(
        "ix_comments_parent_created",
        "comments",
        ["parent_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(op.f("ix_comments_parent_id"), "comments", ["parent_id"], unique=False)
    op.create_index(
        "ix_comments_pending_moderation",
        "comments",
        ["post_id"],
        unique=False,
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_index(
        "ix_comments_post_toplevel",
        "comments",
        ["post_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("parent_id IS NULL AND deleted_at IS NULL"),
    )
    op.create_index(op.f("ix_comments_root_id"), "comments", ["root_id"], unique=False)
    op.create_table(
        "feed_entries",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("author_id", app.db.base.GUID(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("reason", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["posts.id"],
            name=op.f("fk_feed_entries_post_id_posts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_feed_entries_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feed_entries")),
        sa.UniqueConstraint("user_id", "post_id", name="uq_feed_entry"),
    )
    op.create_index(
        "ix_feed_entries_user_created", "feed_entries", ["user_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_feed_entries_user_score", "feed_entries", ["user_id", "score", "post_id"], unique=False
    )
    op.create_table(
        "join_requests",
        sa.Column("chat_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("invite_link_id", app.db.base.GUID(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by_id", app.db.base.GUID(), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["chat_id"],
            ["chats.id"],
            name=op.f("fk_join_requests_chat_id_chats"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_id"],
            ["users.id"],
            name=op.f("fk_join_requests_decided_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["invite_link_id"],
            ["invite_links.id"],
            name=op.f("fk_join_requests_invite_link_id_invite_links"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_join_requests_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_join_requests")),
        sa.UniqueConstraint("chat_id", "user_id", name="uq_join_request"),
    )
    op.create_index(op.f("ix_join_requests_chat_id"), "join_requests", ["chat_id"], unique=False)
    op.create_index(
        op.f("ix_join_requests_created_at"), "join_requests", ["created_at"], unique=False
    )
    op.create_table(
        "messages",
        sa.Column("chat_id", app.db.base.GUID(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("sender_id", app.db.base.GUID(), nullable=True),
        sa.Column("bot_id", app.db.base.GUID(), nullable=True),
        sa.Column("topic_id", app.db.base.GUID(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "text",
                "photo",
                "video",
                "voice",
                "video_note",
                "file",
                "sticker",
                "gif",
                "album",
                "location",
                "contact",
                "poll",
                "service",
                "call",
                "post_share",
                "story_reply",
                name="message_kind",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column(
            "state",
            sa.Enum(
                "sending",
                "sent",
                "edited",
                "deleted",
                "scheduled",
                name="message_state",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=True),
        sa.Column("reply_to_id", app.db.base.GUID(), nullable=True),
        sa.Column("forward_from_message_id", app.db.base.GUID(), nullable=True),
        sa.Column("forward_from_user_id", app.db.base.GUID(), nullable=True),
        sa.Column("forward_from_chat_id", app.db.base.GUID(), nullable=True),
        sa.Column("forward_signature", sa.String(length=96), nullable=True),
        sa.Column("album_id", app.db.base.GUID(), nullable=True),
        sa.Column("shared_post_id", app.db.base.GUID(), nullable=True),
        sa.Column("shared_story_id", app.db.base.GUID(), nullable=True),
        sa.Column("sticker_id", app.db.base.GUID(), nullable=True),
        sa.Column("location_lat", sa.Float(), nullable=True),
        sa.Column("location_lng", sa.Float(), nullable=True),
        sa.Column("payload", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("inline_keyboard", app.db.base.JSONBOrJSON(), nullable=True),
        sa.Column("is_pinned", sa.Boolean(), nullable=False),
        sa.Column("is_silent", sa.Boolean(), nullable=False),
        sa.Column("is_service", sa.Boolean(), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("self_destruct_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("view_count", sa.Integer(), nullable=False),
        sa.Column("reaction_count", sa.Integer(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("seq > 0", name=op.f("ck_messages_seq_positive")),
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f("fk_messages_bot_id_bots"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["chat_id"], ["chats.id"], name=op.f("fk_messages_chat_id_chats"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["forward_from_user_id"],
            ["users.id"],
            name=op.f("fk_messages_forward_from_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reply_to_id"],
            ["messages.id"],
            name=op.f("fk_messages_reply_to_id_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["sender_id"],
            ["users.id"],
            name=op.f("fk_messages_sender_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shared_post_id"],
            ["posts.id"],
            name=op.f("fk_messages_shared_post_id_posts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shared_story_id"],
            ["stories.id"],
            name=op.f("fk_messages_shared_story_id_stories"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["sticker_id"],
            ["stickers.id"],
            name=op.f("fk_messages_sticker_id_stickers"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["chat_topics.id"],
            name=op.f("fk_messages_topic_id_chat_topics"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages")),
        sa.UniqueConstraint("chat_id", "seq", name="uq_message_seq"),
    )
    op.create_index(op.f("ix_messages_album_id"), "messages", ["album_id"], unique=False)
    op.create_index("ix_messages_chat_created", "messages", ["chat_id", "created_at"], unique=False)
    op.create_index(
        "ix_messages_chat_seq_live",
        "messages",
        ["chat_id", "seq"],
        unique=False,
        postgresql_where=sa.text("state <> 'scheduled'"),
    )
    op.create_index(
        "ix_messages_client_id",
        "messages",
        ["chat_id", "sender_id", "client_id"],
        unique=True,
        postgresql_where=sa.text("client_id IS NOT NULL"),
    )
    op.create_index(op.f("ix_messages_created_at"), "messages", ["created_at"], unique=False)
    op.create_index(
        "ix_messages_scheduled_due",
        "messages",
        ["scheduled_at"],
        unique=False,
        postgresql_where=sa.text("state = 'scheduled'"),
    )
    op.create_index(
        "ix_messages_self_destruct",
        "messages",
        ["self_destruct_at"],
        unique=False,
        postgresql_where=sa.text("self_destruct_at IS NOT NULL"),
    )
    op.create_index(op.f("ix_messages_sender_id"), "messages", ["sender_id"], unique=False)
    op.create_index(op.f("ix_messages_topic_id"), "messages", ["topic_id"], unique=False)
    op.create_index(
        "ix_messages_topic_seq",
        "messages",
        ["topic_id", "seq"],
        unique=False,
        postgresql_where=sa.text("topic_id IS NOT NULL"),
    )
    op.create_table(
        "post_collaborators",
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["posts.id"],
            name=op.f("fk_post_collaborators_post_id_posts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_post_collaborators_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_collaborators")),
        sa.UniqueConstraint("post_id", "user_id", name="uq_post_collaborator"),
    )
    op.create_index(
        op.f("ix_post_collaborators_created_at"), "post_collaborators", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_post_collaborators_post_id"), "post_collaborators", ["post_id"], unique=False
    )
    op.create_index(
        op.f("ix_post_collaborators_user_id"), "post_collaborators", ["user_id"], unique=False
    )
    op.create_table(
        "post_edits",
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("editor_id", app.db.base.GUID(), nullable=False),
        sa.Column("previous_caption", sa.Text(), nullable=False),
        sa.Column("previous_alt_texts", app.db.base.JSONBOrJSON(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["editor_id"],
            ["users.id"],
            name=op.f("fk_post_edits_editor_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_post_edits_post_id_posts"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_edits")),
    )
    op.create_index(op.f("ix_post_edits_created_at"), "post_edits", ["created_at"], unique=False)
    op.create_index(op.f("ix_post_edits_post_id"), "post_edits", ["post_id"], unique=False)
    op.create_table(
        "post_hashtags",
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("hashtag_id", app.db.base.GUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["hashtag_id"],
            ["hashtags.id"],
            name=op.f("fk_post_hashtags_hashtag_id_hashtags"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["posts.id"],
            name=op.f("fk_post_hashtags_post_id_posts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_hashtags")),
        sa.UniqueConstraint("post_id", "hashtag_id", name="uq_post_hashtag"),
    )
    op.create_index(
        "ix_post_hashtags_tag_created", "post_hashtags", ["hashtag_id", "created_at"], unique=False
    )
    op.create_table(
        "post_medias",
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("media_id", app.db.base.GUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("alt_text", sa.Text(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "position >= 0 AND position < 10", name=op.f("ck_post_medias_carousel_bounds")
        ),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["medias.id"],
            name=op.f("fk_post_medias_media_id_medias"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_post_medias_post_id_posts"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_medias")),
        sa.UniqueConstraint("post_id", "position", name="uq_post_media_position"),
    )
    op.create_index(op.f("ix_post_medias_created_at"), "post_medias", ["created_at"], unique=False)
    op.create_index(op.f("ix_post_medias_post_id"), "post_medias", ["post_id"], unique=False)
    op.create_table(
        "post_mentions",
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("in_caption", sa.Boolean(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["posts.id"],
            name=op.f("fk_post_mentions_post_id_posts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_post_mentions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_mentions")),
        sa.UniqueConstraint("post_id", "user_id", name="uq_post_mention"),
    )
    op.create_index(
        op.f("ix_post_mentions_created_at"), "post_mentions", ["created_at"], unique=False
    )
    op.create_index(op.f("ix_post_mentions_post_id"), "post_mentions", ["post_id"], unique=False)
    op.create_index(op.f("ix_post_mentions_user_id"), "post_mentions", ["user_id"], unique=False)
    op.create_table(
        "post_views",
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("viewer_id", app.db.base.GUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("watch_seconds", sa.Float(), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_post_views_post_id_posts"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["viewer_id"],
            ["users.id"],
            name=op.f("fk_post_views_viewer_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_views")),
    )
    op.create_index(op.f("ix_post_views_created_at"), "post_views", ["created_at"], unique=False)
    op.create_index(
        "ix_post_views_post_created", "post_views", ["post_id", "created_at"], unique=False
    )
    op.create_table(
        "saves",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("collection_id", app.db.base.GUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["collection_id"],
            ["collections.id"],
            name=op.f("fk_saves_collection_id_collections"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_saves_post_id_posts"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_saves_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saves")),
        sa.UniqueConstraint("user_id", "post_id", name="uq_save_once"),
    )
    op.create_index(op.f("ix_saves_collection_id"), "saves", ["collection_id"], unique=False)
    op.create_index("ix_saves_user_created", "saves", ["user_id", "created_at"], unique=False)
    op.create_table(
        "seen_posts",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("seen_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_seen_posts_post_id_posts"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_seen_posts_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_seen_posts")),
        sa.UniqueConstraint("user_id", "post_id", name="uq_seen_once"),
    )
    op.create_index(
        "ix_seen_posts_user_created", "seen_posts", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "shares",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("post_id", app.db.base.GUID(), nullable=False),
        sa.Column("destination", sa.String(length=24), nullable=False),
        sa.Column("destination_id", app.db.base.GUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_shares_post_id_posts"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_shares_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shares")),
    )
    op.create_index(op.f("ix_shares_post_id"), "shares", ["post_id"], unique=False)
    op.create_table(
        "story_sticker_votes",
        sa.Column("sticker_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("option_index", sa.Integer(), nullable=True),
        sa.Column("slider_value", sa.Float(), nullable=True),
        sa.Column("text_answer", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.CheckConstraint(
            "option_index IS NOT NULL OR slider_value IS NOT NULL OR text_answer IS NOT NULL",
            name=op.f("ck_story_sticker_votes_vote_has_answer"),
        ),
        sa.ForeignKeyConstraint(
            ["sticker_id"],
            ["story_stickers.id"],
            name=op.f("fk_story_sticker_votes_sticker_id_story_stickers"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_story_sticker_votes_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_story_sticker_votes")),
        sa.UniqueConstraint("sticker_id", "user_id", name="uq_sticker_vote_once"),
    )
    op.create_index(
        op.f("ix_story_sticker_votes_sticker_id"),
        "story_sticker_votes",
        ["sticker_id"],
        unique=False,
    )
    op.create_table(
        "subscriptions",
        sa.Column("subscriber_id", app.db.base.GUID(), nullable=False),
        sa.Column("product_id", app.db.base.GUID(), nullable=False),
        sa.Column("creator_id", app.db.base.GUID(), nullable=True),
        sa.Column(
            "state",
            sa.Enum(
                "incomplete",
                "active",
                "past_due",
                "canceled",
                "expired",
                name="subscription_state",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("external_subscription_id", sa.String(length=191), nullable=True),
        sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False),
        sa.Column("canceled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["creator_id"],
            ["users.id"],
            name=op.f("fk_subscriptions_creator_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_subscriptions_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["subscriber_id"],
            ["users.id"],
            name=op.f("fk_subscriptions_subscriber_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscriptions")),
        sa.UniqueConstraint(
            "external_subscription_id", name=op.f("uq_subscriptions_external_subscription_id")
        ),
        sa.UniqueConstraint("subscriber_id", "product_id", name="uq_subscription_once"),
    )
    op.create_index(
        op.f("ix_subscriptions_created_at"), "subscriptions", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_subscriptions_creator_id"), "subscriptions", ["creator_id"], unique=False
    )
    op.create_index(
        "ix_subscriptions_state_period",
        "subscriptions",
        ["state", "current_period_end"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_subscriber_id"), "subscriptions", ["subscriber_id"], unique=False
    )
    op.create_table(
        "message_deletions",
        sa.Column("message_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_message_deletions_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_message_deletions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_deletions")),
        sa.UniqueConstraint("message_id", "user_id", name="uq_message_deletion"),
    )
    op.create_index("ix_message_deletions_user", "message_deletions", ["user_id"], unique=False)
    op.create_table(
        "message_entities",
        sa.Column("message_id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "bold",
                "italic",
                "underline",
                "strike",
                "spoiler",
                "code",
                "pre",
                "quote",
                "link",
                "url",
                "email",
                "mention",
                "hashtag",
                "command",
                "custom_emoji",
                name="entity_kind",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("offset", sa.Integer(), nullable=False),
        sa.Column("length", sa.Integer(), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=True),
        sa.Column("user_id", app.db.base.GUID(), nullable=True),
        sa.Column("language", sa.String(length=24), nullable=True),
        sa.Column("custom_emoji_id", app.db.base.GUID(), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.CheckConstraint(
            '"offset" >= 0 AND length > 0', name=op.f("ck_message_entities_entity_range_valid")
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_message_entities_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_message_entities_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_entities")),
    )
    op.create_index(
        op.f("ix_message_entities_message_id"), "message_entities", ["message_id"], unique=False
    )
    op.create_table(
        "message_medias",
        sa.Column("message_id", app.db.base.GUID(), nullable=False),
        sa.Column("media_id", app.db.base.GUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("spoiler", sa.Boolean(), nullable=False),
        sa.Column("caption", sa.Text(), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["medias.id"],
            name=op.f("fk_message_medias_media_id_medias"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_message_medias_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_medias")),
        sa.UniqueConstraint("message_id", "position", name="uq_message_media_pos"),
    )
    op.create_index(
        op.f("ix_message_medias_message_id"), "message_medias", ["message_id"], unique=False
    )
    op.create_table(
        "payments",
        sa.Column("payer_id", app.db.base.GUID(), nullable=True),
        sa.Column("payee_id", app.db.base.GUID(), nullable=True),
        sa.Column("product_id", app.db.base.GUID(), nullable=True),
        sa.Column("subscription_id", app.db.base.GUID(), nullable=True),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("platform_fee_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "pending",
                "succeeded",
                "failed",
                "refunded",
                name="payment_state",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("external_payment_id", sa.String(length=191), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("failure_reason", sa.String(length=191), nullable=True),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount_minor > 0", name=op.f("ck_payments_amount_positive")),
        sa.ForeignKeyConstraint(
            ["payee_id"], ["users.id"], name=op.f("fk_payments_payee_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["payer_id"], ["users.id"], name=op.f("fk_payments_payer_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_payments_product_id_products"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("fk_payments_subscription_id_subscriptions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint("external_payment_id", name=op.f("uq_payments_external_payment_id")),
    )
    op.create_index(op.f("ix_payments_created_at"), "payments", ["created_at"], unique=False)
    op.create_index(op.f("ix_payments_payee_id"), "payments", ["payee_id"], unique=False)
    op.create_index(
        "ix_payments_payee_state", "payments", ["payee_id", "state", "created_at"], unique=False
    )
    op.create_index(op.f("ix_payments_payer_id"), "payments", ["payer_id"], unique=False)
    op.create_table(
        "reactions",
        sa.Column("message_id", app.db.base.GUID(), nullable=False),
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("emoji", sa.String(length=32), nullable=False),
        sa.Column("custom_emoji_id", app.db.base.GUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_reactions_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_reactions_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reactions")),
        sa.UniqueConstraint("message_id", "user_id", "emoji", name="uq_reaction_once"),
    )
    op.create_index("ix_reactions_message", "reactions", ["message_id"], unique=False)
    op.create_table(
        "starred_messages",
        sa.Column("user_id", app.db.base.GUID(), nullable=False),
        sa.Column("message_id", app.db.base.GUID(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", app.db.base.GUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_starred_messages_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_starred_messages_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_starred_messages")),
        sa.UniqueConstraint("user_id", "message_id", name="uq_starred_once"),
    )
    op.create_index(
        "ix_starred_user_created", "starred_messages", ["user_id", "created_at"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_starred_user_created", table_name="starred_messages")
    op.drop_table("starred_messages")
    op.drop_index("ix_reactions_message", table_name="reactions")
    op.drop_table("reactions")
    op.drop_index(op.f("ix_payments_payer_id"), table_name="payments")
    op.drop_index("ix_payments_payee_state", table_name="payments")
    op.drop_index(op.f("ix_payments_payee_id"), table_name="payments")
    op.drop_index(op.f("ix_payments_created_at"), table_name="payments")
    op.drop_table("payments")
    op.drop_index(op.f("ix_message_medias_message_id"), table_name="message_medias")
    op.drop_table("message_medias")
    op.drop_index(op.f("ix_message_entities_message_id"), table_name="message_entities")
    op.drop_table("message_entities")
    op.drop_index("ix_message_deletions_user", table_name="message_deletions")
    op.drop_table("message_deletions")
    op.drop_index(op.f("ix_subscriptions_subscriber_id"), table_name="subscriptions")
    op.drop_index("ix_subscriptions_state_period", table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_creator_id"), table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_created_at"), table_name="subscriptions")
    op.drop_table("subscriptions")
    op.drop_index(op.f("ix_story_sticker_votes_sticker_id"), table_name="story_sticker_votes")
    op.drop_table("story_sticker_votes")
    op.drop_index(op.f("ix_shares_post_id"), table_name="shares")
    op.drop_table("shares")
    op.drop_index("ix_seen_posts_user_created", table_name="seen_posts")
    op.drop_table("seen_posts")
    op.drop_index("ix_saves_user_created", table_name="saves")
    op.drop_index(op.f("ix_saves_collection_id"), table_name="saves")
    op.drop_table("saves")
    op.drop_index("ix_post_views_post_created", table_name="post_views")
    op.drop_index(op.f("ix_post_views_created_at"), table_name="post_views")
    op.drop_table("post_views")
    op.drop_index(op.f("ix_post_mentions_user_id"), table_name="post_mentions")
    op.drop_index(op.f("ix_post_mentions_post_id"), table_name="post_mentions")
    op.drop_index(op.f("ix_post_mentions_created_at"), table_name="post_mentions")
    op.drop_table("post_mentions")
    op.drop_index(op.f("ix_post_medias_post_id"), table_name="post_medias")
    op.drop_index(op.f("ix_post_medias_created_at"), table_name="post_medias")
    op.drop_table("post_medias")
    op.drop_index("ix_post_hashtags_tag_created", table_name="post_hashtags")
    op.drop_table("post_hashtags")
    op.drop_index(op.f("ix_post_edits_post_id"), table_name="post_edits")
    op.drop_index(op.f("ix_post_edits_created_at"), table_name="post_edits")
    op.drop_table("post_edits")
    op.drop_index(op.f("ix_post_collaborators_user_id"), table_name="post_collaborators")
    op.drop_index(op.f("ix_post_collaborators_post_id"), table_name="post_collaborators")
    op.drop_index(op.f("ix_post_collaborators_created_at"), table_name="post_collaborators")
    op.drop_table("post_collaborators")
    op.drop_index(
        "ix_messages_topic_seq",
        table_name="messages",
        postgresql_where=sa.text("topic_id IS NOT NULL"),
    )
    op.drop_index(op.f("ix_messages_topic_id"), table_name="messages")
    op.drop_index(op.f("ix_messages_sender_id"), table_name="messages")
    op.drop_index(
        "ix_messages_self_destruct",
        table_name="messages",
        postgresql_where=sa.text("self_destruct_at IS NOT NULL"),
    )
    op.drop_index(
        "ix_messages_scheduled_due",
        table_name="messages",
        postgresql_where=sa.text("state = 'scheduled'"),
    )
    op.drop_index(op.f("ix_messages_created_at"), table_name="messages")
    op.drop_index(
        "ix_messages_client_id",
        table_name="messages",
        postgresql_where=sa.text("client_id IS NOT NULL"),
    )
    op.drop_index(
        "ix_messages_chat_seq_live",
        table_name="messages",
        postgresql_where=sa.text("state <> 'scheduled'"),
    )
    op.drop_index("ix_messages_chat_created", table_name="messages")
    op.drop_index(op.f("ix_messages_album_id"), table_name="messages")
    op.drop_table("messages")
    op.drop_index(op.f("ix_join_requests_created_at"), table_name="join_requests")
    op.drop_index(op.f("ix_join_requests_chat_id"), table_name="join_requests")
    op.drop_table("join_requests")
    op.drop_index("ix_feed_entries_user_score", table_name="feed_entries")
    op.drop_index("ix_feed_entries_user_created", table_name="feed_entries")
    op.drop_table("feed_entries")
    op.drop_index(op.f("ix_comments_root_id"), table_name="comments")
    op.drop_index(
        "ix_comments_post_toplevel",
        table_name="comments",
        postgresql_where=sa.text("parent_id IS NULL AND deleted_at IS NULL"),
    )
    op.drop_index(
        "ix_comments_pending_moderation",
        table_name="comments",
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.drop_index(op.f("ix_comments_parent_id"), table_name="comments")
    op.drop_index(
        "ix_comments_parent_created",
        table_name="comments",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(op.f("ix_comments_created_at"), table_name="comments")
    op.drop_index("ix_comments_author_created", table_name="comments")
    op.drop_table("comments")
    op.drop_index("ix_call_participants_user", table_name="call_participants")
    op.drop_table("call_participants")
    op.drop_index(op.f("ix_ad_slots_created_at"), table_name="ad_slots")
    op.drop_index("ix_ad_slots_active", table_name="ad_slots")
    op.drop_table("ad_slots")
    op.drop_index("ix_story_views_viewer", table_name="story_views")
    op.drop_index("ix_story_views_story_created", table_name="story_views")
    op.drop_table("story_views")
    op.drop_index(op.f("ix_story_stickers_story_id"), table_name="story_stickers")
    op.drop_index(op.f("ix_story_stickers_created_at"), table_name="story_stickers")
    op.drop_table("story_stickers")
    op.drop_index("ix_read_receipts_chat_seq", table_name="read_receipts")
    op.drop_table("read_receipts")
    op.drop_index(op.f("ix_products_creator_id"), table_name="products")
    op.drop_index(op.f("ix_products_created_at"), table_name="products")
    op.drop_table("products")
    op.drop_index(
        "ix_posts_scheduled_due",
        table_name="posts",
        postgresql_where=sa.text("state = 'scheduled'"),
    )
    op.drop_index(
        "ix_posts_reels_ranked",
        table_name="posts",
        postgresql_where=sa.text("deleted_at IS NULL AND kind = 'reel' AND state = 'published'"),
    )
    op.drop_index(
        "ix_posts_published_created",
        table_name="posts",
        postgresql_where=sa.text("deleted_at IS NULL AND state = 'published'"),
    )
    op.drop_index("ix_posts_kind_created", table_name="posts")
    op.drop_index(op.f("ix_posts_created_at"), table_name="posts")
    op.drop_index(
        "ix_posts_author_created_live",
        table_name="posts",
        postgresql_where=sa.text("deleted_at IS NULL AND state = 'published'"),
    )
    op.drop_index(op.f("ix_posts_audio_track_id"), table_name="posts")
    op.drop_table("posts")
    op.drop_index(op.f("ix_invite_links_created_at"), table_name="invite_links")
    op.drop_index(op.f("ix_invite_links_chat_id"), table_name="invite_links")
    op.drop_table("invite_links")
    op.drop_index(op.f("ix_highlight_items_highlight_id"), table_name="highlight_items")
    op.drop_index(op.f("ix_highlight_items_created_at"), table_name="highlight_items")
    op.drop_table("highlight_items")
    op.drop_index(op.f("ix_chat_topics_created_at"), table_name="chat_topics")
    op.drop_index(op.f("ix_chat_topics_chat_id"), table_name="chat_topics")
    op.drop_index("ix_chat_topics_chat_activity", table_name="chat_topics")
    op.drop_table("chat_topics")
    op.drop_index(
        "ix_chat_members_user_active",
        table_name="chat_members",
        postgresql_where=sa.text("role NOT IN ('left', 'banned')"),
    )
    op.drop_index(op.f("ix_chat_members_created_at"), table_name="chat_members")
    op.drop_index("ix_chat_members_chat_role", table_name="chat_members")
    op.drop_table("chat_members")
    op.drop_index(op.f("ix_calls_initiator_id"), table_name="calls")
    op.drop_index("ix_calls_initiator_created", table_name="calls")
    op.drop_index(op.f("ix_calls_created_at"), table_name="calls")
    op.drop_index(op.f("ix_calls_chat_id"), table_name="calls")
    op.drop_table("calls")
    op.drop_index(op.f("ix_appeals_user_id"), table_name="appeals")
    op.drop_index(op.f("ix_appeals_created_at"), table_name="appeals")
    op.drop_index(op.f("ix_appeals_action_id"), table_name="appeals")
    op.drop_table("appeals")
    op.drop_index("ix_stories_expires", table_name="stories")
    op.drop_index(op.f("ix_stories_created_at"), table_name="stories")
    op.drop_index(
        "ix_stories_author_active",
        table_name="stories",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_table("stories")
    op.drop_index(op.f("ix_stickers_pack_id"), table_name="stickers")
    op.drop_index(op.f("ix_stickers_created_at"), table_name="stickers")
    op.drop_table("stickers")
    op.drop_index(op.f("ix_moderation_actions_subject_user_id"), table_name="moderation_actions")
    op.drop_index(op.f("ix_moderation_actions_report_id"), table_name="moderation_actions")
    op.drop_index(op.f("ix_moderation_actions_created_at"), table_name="moderation_actions")
    op.drop_table("moderation_actions")
    op.drop_index(op.f("ix_media_renditions_media_id"), table_name="media_renditions")
    op.drop_index(op.f("ix_media_renditions_created_at"), table_name="media_renditions")
    op.drop_table("media_renditions")
    op.drop_index(op.f("ix_live_streams_created_at"), table_name="live_streams")
    op.drop_index(op.f("ix_live_streams_author_id"), table_name="live_streams")
    op.drop_table("live_streams")
    op.drop_index(op.f("ix_highlights_user_id"), table_name="highlights")
    op.drop_index(op.f("ix_highlights_created_at"), table_name="highlights")
    op.drop_table("highlights")
    op.drop_index(op.f("ix_collections_user_id"), table_name="collections")
    op.drop_index(op.f("ix_collections_created_at"), table_name="collections")
    op.drop_table("collections")
    op.drop_index(
        "ix_chats_public_channels",
        table_name="chats",
        postgresql_where=sa.text("kind = 'channel' AND is_public = true"),
    )
    op.drop_index(op.f("ix_chats_last_message_at"), table_name="chats")
    op.drop_index("ix_chats_kind_last_message", table_name="chats")
    op.drop_index(op.f("ix_chats_creator_id"), table_name="chats")
    op.drop_index(op.f("ix_chats_created_at"), table_name="chats")
    op.drop_table("chats")
    op.drop_index(
        "ix_bot_updates_pending",
        table_name="bot_updates",
        postgresql_where=sa.text("acknowledged_at IS NULL"),
    )
    op.drop_table("bot_updates")
    op.drop_index(op.f("ix_bot_commands_created_at"), table_name="bot_commands")
    op.drop_index(op.f("ix_bot_commands_bot_id"), table_name="bot_commands")
    op.drop_table("bot_commands")
    op.drop_index("ix_audio_tracks_use_count", table_name="audio_tracks")
    op.drop_index(op.f("ix_audio_tracks_source_post_id"), table_name="audio_tracks")
    op.drop_index(op.f("ix_audio_tracks_created_at"), table_name="audio_tracks")
    op.drop_table("audio_tracks")
    op.drop_index(op.f("ix_verification_codes_user_id"), table_name="verification_codes")
    op.drop_index("ix_verification_codes_lookup", table_name="verification_codes")
    op.drop_index(op.f("ix_verification_codes_created_at"), table_name="verification_codes")
    op.drop_index(op.f("ix_verification_codes_code_hash"), table_name="verification_codes")
    op.drop_table("verification_codes")
    op.drop_index(op.f("ix_sticker_packs_created_at"), table_name="sticker_packs")
    op.drop_table("sticker_packs")
    op.drop_index(op.f("ix_restrictions_created_at"), table_name="restrictions")
    op.drop_table("restrictions")
    op.drop_index(op.f("ix_reports_target_owner_id"), table_name="reports")
    op.drop_index("ix_reports_target", table_name="reports")
    op.drop_index(op.f("ix_reports_reporter_id"), table_name="reports")
    op.drop_index(
        "ix_reports_queue",
        table_name="reports",
        postgresql_where=sa.text("state IN ('open', 'triaged', 'escalated')"),
    )
    op.drop_index(op.f("ix_reports_created_at"), table_name="reports")
    op.drop_table("reports")
    op.drop_index(op.f("ix_recovery_codes_user_id"), table_name="recovery_codes")
    op.drop_index(op.f("ix_recovery_codes_created_at"), table_name="recovery_codes")
    op.drop_table("recovery_codes")
    op.drop_index(op.f("ix_push_subscriptions_user_id"), table_name="push_subscriptions")
    op.drop_index(op.f("ix_push_subscriptions_created_at"), table_name="push_subscriptions")
    op.drop_table("push_subscriptions")
    op.drop_index(op.f("ix_oauth_accounts_user_id"), table_name="oauth_accounts")
    op.drop_index(op.f("ix_oauth_accounts_created_at"), table_name="oauth_accounts")
    op.drop_table("oauth_accounts")
    op.drop_index(
        "ix_notifications_user_unread",
        table_name="notifications",
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.drop_index("ix_notifications_user_created", table_name="notifications")
    op.drop_index("ix_notifications_batch", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index(
        op.f("ix_notification_preferences_user_id"), table_name="notification_preferences"
    )
    op.drop_index(
        op.f("ix_notification_preferences_created_at"), table_name="notification_preferences"
    )
    op.drop_table("notification_preferences")
    op.drop_index(op.f("ix_mutes_created_at"), table_name="mutes")
    op.drop_table("mutes")
    op.drop_index(op.f("ix_medias_state"), table_name="medias")
    op.drop_index(op.f("ix_medias_sha256"), table_name="medias")
    op.drop_index("ix_medias_owner_state_created", table_name="medias")
    op.drop_index(op.f("ix_medias_owner_id"), table_name="medias")
    op.drop_index(op.f("ix_medias_created_at"), table_name="medias")
    op.drop_table("medias")
    op.drop_index("ix_likes_user_created", table_name="likes")
    op.drop_index("ix_likes_target_created", table_name="likes")
    op.drop_table("likes")
    op.drop_index(
        "ix_follows_pending", table_name="follows", postgresql_where=sa.text("state = 'pending'")
    )
    op.drop_index(
        "ix_follows_follower_active",
        table_name="follows",
        postgresql_where=sa.text("state = 'active'"),
    )
    op.drop_index(
        "ix_follows_followee_active",
        table_name="follows",
        postgresql_where=sa.text("state = 'active'"),
    )
    op.drop_index(op.f("ix_follows_created_at"), table_name="follows")
    op.drop_table("follows")
    op.drop_index(op.f("ix_feature_flags_created_at"), table_name="feature_flags")
    op.drop_table("feature_flags")
    op.drop_index(op.f("ix_device_sessions_user_id"), table_name="device_sessions")
    op.drop_index("ix_device_sessions_user_active", table_name="device_sessions")
    op.drop_index(op.f("ix_device_sessions_family_id"), table_name="device_sessions")
    op.drop_index("ix_device_sessions_expires", table_name="device_sessions")
    op.drop_index(op.f("ix_device_sessions_created_at"), table_name="device_sessions")
    op.drop_table("device_sessions")
    op.drop_index(op.f("ix_data_exports_user_id"), table_name="data_exports")
    op.drop_index(op.f("ix_data_exports_created_at"), table_name="data_exports")
    op.drop_table("data_exports")
    op.drop_index(op.f("ix_close_friends_user_id"), table_name="close_friends")
    op.drop_index(op.f("ix_close_friends_friend_id"), table_name="close_friends")
    op.drop_index(op.f("ix_close_friends_created_at"), table_name="close_friends")
    op.drop_table("close_friends")
    op.drop_index(op.f("ix_chat_folders_user_id"), table_name="chat_folders")
    op.drop_index(op.f("ix_chat_folders_created_at"), table_name="chat_folders")
    op.drop_table("chat_folders")
    op.drop_index(op.f("ix_bots_token_hash"), table_name="bots")
    op.drop_index(op.f("ix_bots_owner_id"), table_name="bots")
    op.drop_index(op.f("ix_bots_created_at"), table_name="bots")
    op.drop_table("bots")
    op.drop_index(op.f("ix_blocks_created_at"), table_name="blocks")
    op.drop_index("ix_blocks_blocked", table_name="blocks")
    op.drop_table("blocks")
    op.drop_index("ix_audit_logs_target", table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_actor_id"), table_name="audit_logs")
    op.drop_index("ix_audit_logs_action_created", table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_action"), table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_index(op.f("ix_announcements_created_at"), table_name="announcements")
    op.drop_table("announcements")
    op.drop_index("ix_affinity_user_score", table_name="affinity_edges")
    op.drop_index(op.f("ix_affinity_edges_created_at"), table_name="affinity_edges")
    op.drop_table("affinity_edges")
    op.drop_index(op.f("ix_webhook_events_created_at"), table_name="webhook_events")
    op.drop_table("webhook_events")
    op.drop_index(
        "ix_users_username_lower_live",
        table_name="users",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(op.f("ix_users_username_lower"), table_name="users")
    op.drop_index("ix_users_status_created", table_name="users")
    op.drop_index(op.f("ix_users_status"), table_name="users")
    op.drop_index("ix_users_follower_count", table_name="users")
    op.drop_index(op.f("ix_users_created_at"), table_name="users")
    op.drop_table("users")
    op.drop_index("ix_hashtags_trend", table_name="hashtags")
    op.drop_index(op.f("ix_hashtags_topic_slug"), table_name="hashtags")
    op.drop_index(op.f("ix_hashtags_created_at"), table_name="hashtags")
    op.drop_table("hashtags")
