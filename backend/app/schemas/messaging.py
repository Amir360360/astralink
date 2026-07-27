"""Chat, message, channel, call and bot schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field, model_validator

from app.config import settings
from app.schemas.common import (
    EntityIn,
    EntityOut,
    MediaOut,
    ORMModel,
    StrictModel,
    UserBrief,
)


# --------------------------------------------------------------------- chats
class CreateDirectChatRequest(StrictModel):
    user_id: uuid.UUID


class CreateGroupRequest(StrictModel):
    title: str = Field(min_length=1, max_length=128)
    about: str = Field(default="", max_length=1000)
    member_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    photo_media_id: uuid.UUID | None = None
    is_forum: bool = False


class CreateChannelRequest(StrictModel):
    title: str = Field(min_length=1, max_length=128)
    about: str = Field(default="", max_length=1000)
    username: str | None = Field(
        default=None, min_length=4, max_length=32, pattern=r"^[A-Za-z0-9_]+$"
    )
    is_public: bool = True
    photo_media_id: uuid.UUID | None = None


class UpdateChatRequest(StrictModel):
    title: str | None = Field(default=None, min_length=1, max_length=128)
    about: str | None = Field(default=None, max_length=1000)
    username: str | None = Field(default=None, min_length=4, max_length=32)
    photo_media_id: uuid.UUID | None = None
    slow_mode_seconds: int | None = Field(default=None, ge=0, le=3600)
    is_forum: bool | None = None
    join_requires_approval: bool | None = None
    anti_spam_enabled: bool | None = None
    default_permissions: dict[str, bool] | None = None


class ChatPermissions(ORMModel):
    send_messages: bool = True
    send_media: bool = True
    send_stickers: bool = True
    send_polls: bool = True
    embed_links: bool = True
    add_members: bool = True
    pin_messages: bool = False
    change_info: bool = False
    manage_topics: bool = False


class MessageBrief(ORMModel):
    """Last-message preview for the chat list. Deliberately tiny."""

    id: uuid.UUID
    seq: int
    kind: str
    preview: str = Field(description="Text, or a localised placeholder like 'Photo'")
    sender: UserBrief | None = None
    created_at: datetime
    is_service: bool = False


class ChatOut(ORMModel):
    id: uuid.UUID
    kind: str
    title: str
    about: str = ""
    username: str | None = None
    photo_url: str | None = None
    photo_blurhash: str | None = None
    is_public: bool = False
    is_forum: bool = False
    is_broadcast: bool = False
    is_paid: bool = False
    member_count: int = 0
    slow_mode_seconds: int = 0
    self_destruct_seconds: int = 0
    e2e_enabled: bool = False
    last_message: MessageBrief | None = None
    pinned_message_id: uuid.UUID | None = None
    linked_chat_id: uuid.UUID | None = None

    # Viewer-scoped state
    my_role: str = "member"
    my_permissions: ChatPermissions = Field(default_factory=ChatPermissions)
    unread_count: int = 0
    unread_mention_count: int = 0
    is_pinned: bool = False
    is_archived: bool = False
    is_muted: bool = False
    draft_text: str = ""
    wallpaper: str | None = None
    folder_id: uuid.UUID | None = None

    # For direct chats: the other participant, so the client need not derive it
    peer: UserBrief | None = None
    peer_online: bool = False
    peer_last_seen_at: datetime | None = None

    created_at: datetime


class ChatMemberOut(ORMModel):
    user: UserBrief
    role: str
    custom_title: str | None = None
    admin_rights: dict[str, bool] = Field(default_factory=dict)
    joined_at: datetime | None = None
    is_online: bool = False
    restricted_until: datetime | None = None


class AddMembersRequest(StrictModel):
    user_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class UpdateMemberRequest(StrictModel):
    role: str | None = Field(default=None, pattern=r"^(admin|member|restricted)$")
    custom_title: str | None = Field(default=None, max_length=32)
    admin_rights: dict[str, bool] | None = None
    permission_overrides: dict[str, bool] | None = None


class BanMemberRequest(StrictModel):
    duration_minutes: int | None = Field(default=None, ge=1, description="Null bans permanently")
    delete_messages: bool = False


class MuteMemberRequest(StrictModel):
    duration_minutes: int = Field(ge=1, le=525600)


class CreateInviteLinkRequest(StrictModel):
    name: str = Field(default="", max_length=64)
    expires_in_hours: int | None = Field(default=None, ge=1, le=8760)
    member_limit: int | None = Field(default=None, ge=1, le=100000)
    requires_approval: bool = False


class InviteLinkOut(ORMModel):
    id: uuid.UUID
    code: str
    url: str
    name: str = ""
    expires_at: datetime | None = None
    member_limit: int | None = None
    requires_approval: bool = False
    use_count: int = 0
    is_usable: bool = True
    created_at: datetime


class CreateTopicRequest(StrictModel):
    title: str = Field(min_length=1, max_length=96)
    icon_emoji: str = Field(default="💬", max_length=16)


class UpdateTopicRequest(StrictModel):
    title: str | None = Field(default=None, min_length=1, max_length=96)
    icon_emoji: str | None = Field(default=None, max_length=16)
    is_closed: bool | None = None
    is_pinned: bool | None = None


class TopicOut(ORMModel):
    id: uuid.UUID
    title: str
    icon_emoji: str
    is_closed: bool = False
    is_pinned: bool = False
    is_general: bool = False
    message_count: int = 0
    last_message_at: datetime | None = None


class ChatFolderOut(ORMModel):
    id: uuid.UUID
    name: str
    emoji: str
    position: int
    chat_count: int = 0
    unread_count: int = 0


class CreateFolderRequest(StrictModel):
    name: str = Field(min_length=1, max_length=48)
    emoji: str = Field(default="📁", max_length=16)
    include_kinds: list[str] = Field(default_factory=list)
    include_chat_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    exclude_chat_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    exclude_muted: bool = False
    exclude_read: bool = False


class DraftRequest(StrictModel):
    text: str = Field(default="", max_length=settings.MAX_MESSAGE_LENGTH)


class MuteChatRequest(StrictModel):
    duration_minutes: int | None = Field(default=None, description="Null mutes forever; 0 unmutes")


class WallpaperRequest(StrictModel):
    wallpaper: str | None = Field(default=None, max_length=96)


class SelfDestructRequest(StrictModel):
    seconds: int = Field(ge=0, le=604800, description="0 disables the timer")


# --------------------------------------------------------------------- messages
class SendMessageRequest(StrictModel):
    text: str = Field(default="", max_length=settings.MAX_MESSAGE_LENGTH)
    entities: list[EntityIn] = Field(default_factory=list, max_length=200)
    kind: str = Field(default="text")
    media_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    reply_to_id: uuid.UUID | None = None
    topic_id: uuid.UUID | None = None
    sticker_id: uuid.UUID | None = None
    shared_post_id: uuid.UUID | None = None
    silent: bool = False
    spoiler: bool = False
    client_id: str | None = Field(
        default=None,
        max_length=64,
        description="Idempotency key. Replaying the same client_id returns the original message.",
    )
    scheduled_at: datetime | None = None
    location: dict[str, float] | None = None
    payload: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _needs_content(self) -> SendMessageRequest:
        has_content = bool(
            self.text.strip()
            or self.media_ids
            or self.sticker_id
            or self.shared_post_id
            or self.location
        )
        if not has_content:
            raise ValueError("A message needs text, media, a sticker, a shared post or a location")
        return self


class EditMessageRequest(StrictModel):
    text: str = Field(min_length=1, max_length=settings.MAX_MESSAGE_LENGTH)
    entities: list[EntityIn] = Field(default_factory=list, max_length=200)


class ForwardMessageRequest(StrictModel):
    chat_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    hide_sender: bool = False
    comment: str = Field(default="", max_length=1000)


class ReactionSummary(ORMModel):
    emoji: str
    count: int
    reacted_by_me: bool = False
    sample_user_ids: list[uuid.UUID] = Field(default_factory=list)


class ForwardInfo(ORMModel):
    from_user: UserBrief | None = None
    from_chat_id: uuid.UUID | None = None
    signature: str | None = None


class MessageOut(ORMModel):
    id: uuid.UUID
    chat_id: uuid.UUID
    seq: int
    kind: str
    state: str
    sender: UserBrief | None = None
    body: str = ""
    entities: list[EntityOut] = Field(default_factory=list)
    media: list[MediaOut] = Field(default_factory=list)
    spoiler_media: list[uuid.UUID] = Field(default_factory=list)
    reply_to: MessageBrief | None = None
    forward: ForwardInfo | None = None
    topic_id: uuid.UUID | None = None
    album_id: uuid.UUID | None = None
    shared_post_id: uuid.UUID | None = None
    reactions: list[ReactionSummary] = Field(default_factory=list)
    inline_keyboard: list[list[dict[str, Any]]] | None = None
    is_pinned: bool = False
    is_silent: bool = False
    is_service: bool = False
    is_starred: bool = False
    view_count: int = 0
    read_by_count: int = 0
    delivered: bool = True
    read: bool = False
    client_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    self_destruct_at: datetime | None = None
    created_at: datetime
    edited_at: datetime | None = None


class ReactionRequest(StrictModel):
    emoji: str = Field(min_length=1, max_length=32)


class ReadRequest(StrictModel):
    up_to_message_id: uuid.UUID | None = None
    up_to_seq: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _one_target(self) -> ReadRequest:
        if (self.up_to_message_id is None) == (self.up_to_seq is None):
            raise ValueError("Provide exactly one of up_to_message_id or up_to_seq")
        return self


class ReadReceiptOut(ORMModel):
    user: UserBrief
    up_to_seq: int
    updated_at: datetime


class DeleteMessageResponse(ORMModel):
    deleted: bool
    for_everyone: bool


class StarMessageRequest(StrictModel):
    note: str = Field(default="", max_length=1000)


# --------------------------------------------------------------------- calls
class StartCallRequest(StrictModel):
    chat_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    kind: str = Field(default="audio", pattern=r"^(audio|video|group_audio|group_video)$")

    @model_validator(mode="after")
    def _one_target(self) -> StartCallRequest:
        if (self.chat_id is None) == (self.user_id is None):
            raise ValueError("Provide exactly one of chat_id or user_id")
        return self


class IceServer(ORMModel):
    urls: list[str]
    username: str | None = None
    credential: str | None = None


class CallOut(ORMModel):
    id: uuid.UUID
    chat_id: uuid.UUID | None = None
    kind: str
    state: str
    initiator: UserBrief
    participants: list[UserBrief] = Field(default_factory=list)
    ice_servers: list[IceServer] = Field(default_factory=list)
    duration_seconds: int = 0
    started_at: datetime | None = None
    ended_at: datetime | None = None
    created_at: datetime


# --------------------------------------------------------------------- bots
class CreateBotRequest(StrictModel):
    username: str = Field(min_length=4, max_length=30, pattern=r"^[A-Za-z0-9_]+$")
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=1000)
    can_join_groups: bool = True
    supports_inline: bool = False


class BotCommandIn(StrictModel):
    command: str = Field(min_length=1, max_length=32, pattern=r"^[a-z0-9_]+$")
    description: str = Field(default="", max_length=256)


class UpdateBotRequest(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=1000)
    commands: list[BotCommandIn] | None = Field(default=None, max_length=100)
    can_join_groups: bool | None = None
    can_read_all_group_messages: bool | None = None
    supports_inline: bool | None = None
    is_active: bool | None = None


class SetWebhookRequest(StrictModel):
    url: str | None = Field(default=None, max_length=512, description="Null clears the webhook")
    secret: str | None = Field(default=None, max_length=64)


class BotOut(ORMModel):
    id: uuid.UUID
    user: UserBrief
    name: str
    description: str = ""
    commands: list[BotCommandIn] = Field(default_factory=list)
    webhook_url: str | None = None
    uses_webhook: bool = False
    can_join_groups: bool = True
    supports_inline: bool = False
    is_active: bool = True
    created_at: datetime


class BotCreatedOut(BotOut):
    token: str = Field(description="Shown once. Rotate it if you lose it.")


class BotSendMessageRequest(StrictModel):
    chat_id: uuid.UUID
    text: str = Field(min_length=1, max_length=settings.MAX_MESSAGE_LENGTH)
    entities: list[EntityIn] = Field(default_factory=list, max_length=200)
    reply_to_id: uuid.UUID | None = None
    inline_keyboard: list[list[dict[str, Any]]] | None = None
    silent: bool = False


class BotUpdateOut(ORMModel):
    id: uuid.UUID
    update_kind: str
    payload: dict[str, Any]
    created_at: datetime
