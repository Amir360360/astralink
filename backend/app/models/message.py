"""Messages, rich-text entities, reactions and read receipts.

Two details are worth flagging:

**Sequence numbers.** Each chat has a monotonically increasing ``seq``. UUIDv7 keys already
sort by time, but a per-chat integer gives clients a cheap "am I missing anything?" check and
makes "load 50 messages before seq 1200" an exact index seek. The value is allocated by an
atomic ``UPDATE chats SET message_count = message_count + 1 RETURNING`` in the same
transaction, so there are no gaps and no races.

**Delete-for-me vs delete-for-everyone.** Deleting for everyone flips ``state`` and clears the
body. Deleting for yourself writes a row into ``message_deletions`` — the message stays intact
for everyone else, and the read path anti-joins against that table.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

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
    TimestampMixin,
    UUIDPrimaryKey,
    string_enum,
)
from app.models.enums import EntityKind, MessageKind, MessageState


class Message(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "messages"

    chat_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    sender_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    bot_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("bots.id", ondelete="SET NULL")
    )
    topic_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("chat_topics.id", ondelete="CASCADE"), index=True
    )

    kind: Mapped[MessageKind] = mapped_column(
        string_enum(MessageKind, "message_kind"), nullable=False, default=MessageKind.TEXT
    )
    state: Mapped[MessageState] = mapped_column(
        string_enum(MessageState, "message_state"), nullable=False, default=MessageState.SENT
    )

    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Client-supplied idempotency key: replaying an offline queue cannot duplicate a message.
    client_id: Mapped[str | None] = mapped_column(String(64))

    reply_to_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("messages.id", ondelete="SET NULL")
    )
    forward_from_message_id: Mapped[uuid.UUID | None] = mapped_column(GUID())
    forward_from_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    forward_from_chat_id: Mapped[uuid.UUID | None] = mapped_column(GUID())
    forward_signature: Mapped[str | None] = mapped_column(String(96))

    album_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), index=True)
    shared_post_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("posts.id", ondelete="SET NULL")
    )
    shared_story_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("stories.id", ondelete="SET NULL")
    )
    sticker_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("stickers.id", ondelete="SET NULL")
    )
    location_lat: Mapped[float | None] = mapped_column(Float)
    location_lng: Mapped[float | None] = mapped_column(Float)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)
    inline_keyboard: Mapped[list[list[dict[str, Any]]] | None] = mapped_column(JSONBOrJSON)

    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_silent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_service: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    self_destruct_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    view_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    entities: Mapped[list[MessageEntity]] = relationship(
        "MessageEntity",
        back_populates="message",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="MessageEntity.offset",
    )
    attachments: Mapped[list[MessageMedia]] = relationship(
        "MessageMedia",
        back_populates="message",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="MessageMedia.position",
    )
    reactions: Mapped[list[Reaction]] = relationship(
        "Reaction", back_populates="message", lazy="selectin", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("chat_id", "seq", name="uq_message_seq"),
        # History paging: descending seq within a chat. Excludes scheduled drafts so they
        # never leak into the timeline.
        Index(
            "ix_messages_chat_seq_live",
            "chat_id",
            "seq",
            postgresql_where=text("state <> 'scheduled'"),
        ),
        Index("ix_messages_chat_created", "chat_id", "created_at"),
        Index(
            "ix_messages_topic_seq",
            "topic_id",
            "seq",
            postgresql_where=text("topic_id IS NOT NULL"),
        ),
        Index(
            "ix_messages_scheduled_due",
            "scheduled_at",
            postgresql_where=text("state = 'scheduled'"),
        ),
        Index(
            "ix_messages_self_destruct",
            "self_destruct_at",
            postgresql_where=text("self_destruct_at IS NOT NULL"),
        ),
        Index(
            "ix_messages_client_id",
            "chat_id",
            "sender_id",
            "client_id",
            unique=True,
            postgresql_where=text("client_id IS NOT NULL"),
        ),
        CheckConstraint("seq > 0", name="seq_positive"),
    )

    @property
    def is_deleted(self) -> bool:
        return self.state == MessageState.DELETED


class MessageEntity(Base, UUIDPrimaryKey):
    """A formatting range over ``Message.body``, in UTF-16 code units.

    UTF-16 offsets look eccentric from Python, but they are what ``String.prototype`` uses in
    JavaScript, so the client can slice the string without re-encoding — and emoji stop
    shifting every subsequent range by one.
    """

    __tablename__ = "message_entities"

    message_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[EntityKind] = mapped_column(string_enum(EntityKind, "entity_kind"), nullable=False)
    offset: Mapped[int] = mapped_column(Integer, nullable=False)
    length: Mapped[int] = mapped_column(Integer, nullable=False)
    url: Mapped[str | None] = mapped_column(String(2048))
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    language: Mapped[str | None] = mapped_column(String(24))  # for `pre` blocks
    custom_emoji_id: Mapped[uuid.UUID | None] = mapped_column(GUID())

    message: Mapped[Message] = relationship("Message", back_populates="entities")

    # ``offset`` is a reserved word in SQL, hence the quoting inside the raw CHECK text.
    __table_args__ = (CheckConstraint('"offset" >= 0 AND length > 0', name="entity_range_valid"),)


class MessageMedia(Base, UUIDPrimaryKey):
    __tablename__ = "message_medias"

    message_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    media_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    spoiler: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    caption: Mapped[str] = mapped_column(Text, nullable=False, default="")

    message: Mapped[Message] = relationship("Message", back_populates="attachments")
    media: Mapped[Any] = relationship("Media", lazy="joined")

    __table_args__ = (UniqueConstraint("message_id", "position", name="uq_message_media_pos"),)


class Reaction(Base, UUIDPrimaryKey):
    __tablename__ = "reactions"

    message_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    emoji: Mapped[str] = mapped_column(String(32), nullable=False)
    custom_emoji_id: Mapped[uuid.UUID | None] = mapped_column(GUID())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    message: Mapped[Message] = relationship("Message", back_populates="reactions")

    __table_args__ = (
        # One reaction per emoji per user per message — toggling is a delete, not a duplicate.
        UniqueConstraint("message_id", "user_id", "emoji", name="uq_reaction_once"),
        Index("ix_reactions_message", "message_id"),
    )


class ReadReceipt(Base, UUIDPrimaryKey):
    """Per-member read position. One row per (chat, user), updated in place.

    Storing a *watermark* rather than a row per (message, user) turns read receipts in a
    200 000-member group from a write storm into a single UPDATE.
    """

    __tablename__ = "read_receipts"

    chat_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    up_to_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("chat_id", "user_id", name="uq_read_receipt"),
        Index("ix_read_receipts_chat_seq", "chat_id", "up_to_seq"),
    )


class MessageDeletion(Base, UUIDPrimaryKey):
    """ "Delete for me": the message survives for everyone else."""

    __tablename__ = "message_deletions"

    message_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("message_id", "user_id", name="uq_message_deletion"),
        Index("ix_message_deletions_user", "user_id"),
    )


class StarredMessage(Base, UUIDPrimaryKey):
    """Saved Messages — the personal bookmark list."""

    __tablename__ = "starred_messages"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "message_id", name="uq_starred_once"),
        Index("ix_starred_user_created", "user_id", "created_at"),
    )
