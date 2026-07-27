"""Chats, groups, channels, membership, topics and invite links.

One table, three kinds (ARCHITECTURE D3). What actually differs between a group and a
channel is a *permission profile*, not a storage layout:

* ``direct`` — exactly two members, no admins, no invite links.
* ``group`` — many members, roles, optional forum topics, everyone may post by default.
* ``channel`` — many subscribers, only admins post, optional linked discussion group.

Per-user chat state (mute, pin, archive, unread, wallpaper, draft) lives on ``ChatMember``
rather than on ``Chat``, because it is inherently per-viewer.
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
)
from app.models.enums import ChatKind, ChatMemberRole

# Granular member permissions, mirroring Telegram's model. Stored as a JSON object on the
# chat (defaults) and optionally overridden per member.
DEFAULT_GROUP_PERMISSIONS: dict[str, bool] = {
    "send_messages": True,
    "send_media": True,
    "send_stickers": True,
    "send_polls": True,
    "embed_links": True,
    "add_members": True,
    "pin_messages": False,
    "change_info": False,
    "manage_topics": False,
}

DEFAULT_ADMIN_RIGHTS: dict[str, bool] = {
    "change_info": True,
    "delete_messages": True,
    "ban_members": True,
    "invite_users": True,
    "pin_messages": True,
    "manage_topics": True,
    "post_messages": True,
    "edit_messages": True,
    "manage_call": True,
    "promote_members": False,
    "anonymous": False,
}


class Chat(Base, UUIDPrimaryKey, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "chats"

    kind: Mapped[ChatKind] = mapped_column(string_enum(ChatKind, "chat_kind"), nullable=False)
    title: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    about: Mapped[str] = mapped_column(Text, nullable=False, default="")
    username: Mapped[str | None] = mapped_column(String(32), unique=True)  # public channels
    photo_media_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="SET NULL")
    )
    creator_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    # ---- direct-chat fast lookup: sorted pair key, so opening a DM is one indexed read
    dm_key: Mapped[str | None] = mapped_column(String(80), unique=True)

    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_forum: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_broadcast: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_paid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    join_requires_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    slow_mode_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    self_destruct_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    default_permissions: Mapped[dict[str, Any]] = mapped_column(
        JSONBOrJSON, nullable=False, default=lambda: dict(DEFAULT_GROUP_PERMISSIONS)
    )
    anti_spam_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # ---- channel ↔ discussion group link
    linked_chat_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("chats.id", ondelete="SET NULL")
    )

    member_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_message_id: Mapped[uuid.UUID | None] = mapped_column(GUID())
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    pinned_message_id: Mapped[uuid.UUID | None] = mapped_column(GUID())

    # ---- secret-chat scaffold: public keys only, server never sees private material
    e2e_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    e2e_public_keys: Mapped[dict[str, Any]] = mapped_column(
        JSONBOrJSON, nullable=False, default=dict
    )

    members: Mapped[list[ChatMember]] = relationship(
        "ChatMember", back_populates="chat", lazy="noload", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_chats_kind_last_message", "kind", "last_message_at"),
        Index(
            "ix_chats_public_channels",
            "username",
            postgresql_where=text("kind = 'channel' AND is_public = true"),
        ),
        CheckConstraint("slow_mode_seconds >= 0", name="slow_mode_non_negative"),
        CheckConstraint("kind <> 'direct' OR dm_key IS NOT NULL", name="direct_chat_needs_dm_key"),
    )

    @staticmethod
    def make_dm_key(user_a: uuid.UUID, user_b: uuid.UUID) -> str:
        """Order-independent key so ``(a,b)`` and ``(b,a)`` resolve to the same chat."""
        first, second = sorted([str(user_a), str(user_b)])
        return f"{first}:{second}"

    @property
    def is_channel(self) -> bool:
        return self.kind == ChatKind.CHANNEL


class ChatMember(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "chat_members"

    chat_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[ChatMemberRole] = mapped_column(
        string_enum(ChatMemberRole, "chat_member_role"),
        nullable=False,
        default=ChatMemberRole.MEMBER,
    )
    custom_title: Mapped[str | None] = mapped_column(String(32))
    admin_rights: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)
    permission_overrides: Mapped[dict[str, Any]] = mapped_column(
        JSONBOrJSON, nullable=False, default=dict
    )

    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    banned_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    restricted_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # ---- per-viewer chat state
    last_read_message_id: Mapped[uuid.UUID | None] = mapped_column(GUID())
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unread_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unread_mention_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    muted_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mute_forever: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    wallpaper: Mapped[str | None] = mapped_column(String(96))
    draft_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    draft_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    folder_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("chat_folders.id", ondelete="SET NULL")
    )
    last_message_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    chat: Mapped[Chat] = relationship("Chat", back_populates="members", lazy="joined")

    __table_args__ = (
        UniqueConstraint("chat_id", "user_id", name="uq_chat_member"),
        # The chat-list query: my active memberships ordered by the chat's last activity.
        Index(
            "ix_chat_members_user_active",
            "user_id",
            "is_archived",
            postgresql_where=text("role NOT IN ('left', 'banned')"),
        ),
        Index("ix_chat_members_chat_role", "chat_id", "role"),
        CheckConstraint("unread_count >= 0", name="unread_non_negative"),
    )

    @property
    def is_active(self) -> bool:
        return self.role not in (ChatMemberRole.LEFT, ChatMemberRole.BANNED)

    @property
    def is_admin(self) -> bool:
        return self.role in (ChatMemberRole.OWNER, ChatMemberRole.ADMIN)

    def effective_permissions(self, chat_defaults: dict[str, Any]) -> dict[str, bool]:
        """Chat defaults, overlaid with per-member overrides; admins get everything."""
        if self.is_admin:
            return dict.fromkeys(DEFAULT_GROUP_PERMISSIONS, True)
        merged = dict(DEFAULT_GROUP_PERMISSIONS)
        merged.update({k: bool(v) for k, v in (chat_defaults or {}).items()})
        merged.update({k: bool(v) for k, v in (self.permission_overrides or {}).items()})
        if self.role == ChatMemberRole.RESTRICTED:
            merged["send_media"] = False
            merged["send_stickers"] = False
        return merged


class ChatTopic(Base, UUIDPrimaryKey, TimestampMixin):
    """Forum topic (thread) inside a group."""

    __tablename__ = "chat_topics"

    chat_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(96), nullable=False)
    icon_emoji: Mapped[str] = mapped_column(String(16), nullable=False, default="💬")
    creator_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    is_closed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_general: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_chat_topics_chat_activity", "chat_id", "last_message_at"),)


class InviteLink(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "invite_links"

    chat_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    creator_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    member_limit: Mapped[int | None] = mapped_column(Integer)
    requires_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def is_usable(self) -> bool:
        from app.db.base import utcnow

        if self.revoked_at is not None:
            return False
        if self.expires_at is not None and self.expires_at <= utcnow():
            return False
        return not (self.member_limit is not None and self.use_count >= self.member_limit)


class JoinRequest(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "join_requests"

    chat_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    invite_link_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("invite_links.id", ondelete="SET NULL")
    )
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (UniqueConstraint("chat_id", "user_id", name="uq_join_request"),)


class ChatFolder(Base, UUIDPrimaryKey, TimestampMixin):
    """Telegram-style chat folder with include/exclude rules."""

    __tablename__ = "chat_folders"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(48), nullable=False)
    emoji: Mapped[str] = mapped_column(String(16), nullable=False, default="📁")
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    include_kinds: Mapped[list[str]] = mapped_column(JSONBOrJSON, nullable=False, default=list)
    include_chat_ids: Mapped[list[str]] = mapped_column(JSONBOrJSON, nullable=False, default=list)
    exclude_chat_ids: Mapped[list[str]] = mapped_column(JSONBOrJSON, nullable=False, default=list)
    exclude_muted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    exclude_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_chat_folder_name"),)
