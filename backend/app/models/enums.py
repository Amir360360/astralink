"""Every enumeration used by the schema, in one place.

Stored as VARCHAR + CHECK rather than native PostgreSQL enums (see ``db/base.py``), so
adding a member is an ordinary migration instead of a lock-taking ``ALTER TYPE``.
"""

from __future__ import annotations

import enum

# ``enum.StrEnum`` (3.11+) makes members genuine ``str`` instances whose ``str()`` is the
# value, which is exactly what SQLAlchemy's VARCHAR binding and Pydantic serialisation want.
StrEnum = enum.StrEnum


# ------------------------------------------------------------------ accounts
class AccountType(StrEnum):
    PERSONAL = "personal"
    CREATOR = "creator"
    BUSINESS = "business"


class AccountStatus(StrEnum):
    ACTIVE = "active"
    UNVERIFIED = "unverified"
    DEACTIVATED = "deactivated"
    SUSPENDED = "suspended"
    SHADOW_BANNED = "shadow_banned"
    PENDING_DELETION = "pending_deletion"


class PresencePrivacy(StrEnum):
    EVERYONE = "everyone"
    FOLLOWERS = "followers"
    NOBODY = "nobody"


class VerificationChannel(StrEnum):
    EMAIL = "email"
    PHONE = "phone"


class OAuthProvider(StrEnum):
    GOOGLE = "google"
    APPLE = "apple"


# ------------------------------------------------------------------ social graph
class FollowState(StrEnum):
    ACTIVE = "active"
    PENDING = "pending"
    REJECTED = "rejected"


class MuteScope(StrEnum):
    POSTS = "posts"
    STORIES = "stories"
    ALL = "all"


# ------------------------------------------------------------------ content
class PostKind(StrEnum):
    IMAGE = "image"
    CAROUSEL = "carousel"
    VIDEO = "video"
    REEL = "reel"
    REPOST = "repost"


class PostVisibility(StrEnum):
    PUBLIC = "public"
    FOLLOWERS = "followers"
    CLOSE_FRIENDS = "close_friends"
    PRIVATE = "private"


class PostState(StrEnum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    ARCHIVED = "archived"
    REMOVED = "removed"


class MediaKind(StrEnum):
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    VOICE = "voice"
    VIDEO_NOTE = "video_note"
    GIF = "gif"
    FILE = "file"
    STICKER = "sticker"


class MediaState(StrEnum):
    PENDING = "pending"
    UPLOADING = "uploading"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    QUARANTINED = "quarantined"


class LikeTarget(StrEnum):
    POST = "post"
    COMMENT = "comment"
    STORY = "story"
    MESSAGE = "message"
    REEL = "reel"


class CommentState(StrEnum):
    VISIBLE = "visible"
    PENDING = "pending"  # restrict mode: awaits author approval
    HIDDEN = "hidden"
    REMOVED = "removed"


class StickerKind(StrEnum):
    POLL = "poll"
    QUESTION = "question"
    QUIZ = "quiz"
    SLIDER = "slider"
    MENTION = "mention"
    LINK = "link"
    LOCATION = "location"
    HASHTAG = "hashtag"
    MUSIC = "music"


# ------------------------------------------------------------------ messaging
class ChatKind(StrEnum):
    DIRECT = "direct"
    GROUP = "group"
    CHANNEL = "channel"


class ChatMemberRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    RESTRICTED = "restricted"
    BANNED = "banned"
    LEFT = "left"


class MessageKind(StrEnum):
    TEXT = "text"
    PHOTO = "photo"
    VIDEO = "video"
    VOICE = "voice"
    VIDEO_NOTE = "video_note"
    FILE = "file"
    STICKER = "sticker"
    GIF = "gif"
    ALBUM = "album"
    LOCATION = "location"
    CONTACT = "contact"
    POLL = "poll"
    SERVICE = "service"  # "X joined", "title changed", …
    CALL = "call"
    POST_SHARE = "post_share"
    STORY_REPLY = "story_reply"


class MessageState(StrEnum):
    SENDING = "sending"
    SENT = "sent"
    EDITED = "edited"
    DELETED = "deleted"
    SCHEDULED = "scheduled"


class EntityKind(StrEnum):
    BOLD = "bold"
    ITALIC = "italic"
    UNDERLINE = "underline"
    STRIKE = "strike"
    SPOILER = "spoiler"
    CODE = "code"
    PRE = "pre"
    QUOTE = "quote"
    LINK = "link"
    URL = "url"
    EMAIL = "email"
    MENTION = "mention"
    HASHTAG = "hashtag"
    COMMAND = "command"
    CUSTOM_EMOJI = "custom_emoji"


class CallKind(StrEnum):
    AUDIO = "audio"
    VIDEO = "video"
    GROUP_AUDIO = "group_audio"
    GROUP_VIDEO = "group_video"


class CallState(StrEnum):
    RINGING = "ringing"
    ACTIVE = "active"
    ENDED = "ended"
    DECLINED = "declined"
    MISSED = "missed"
    FAILED = "failed"


# ------------------------------------------------------------------ notifications
class NotificationKind(StrEnum):
    FOLLOW = "follow"
    FOLLOW_REQUEST = "follow_request"
    FOLLOW_ACCEPTED = "follow_accepted"
    LIKE = "like"
    COMMENT = "comment"
    COMMENT_REPLY = "comment_reply"
    COMMENT_LIKE = "comment_like"
    MENTION = "mention"
    TAG = "tag"
    STORY_REACTION = "story_reaction"
    STORY_MENTION = "story_mention"
    MESSAGE = "message"
    CHANNEL_POST = "channel_post"
    CHAT_INVITE = "chat_invite"
    JOIN_REQUEST = "join_request"
    CALL_MISSED = "call_missed"
    LIVE_STARTED = "live_started"
    POST_FROM_FOLLOWING = "post_from_following"
    SUBSCRIPTION = "subscription"
    TIP = "tip"
    MODERATION = "moderation"
    ANNOUNCEMENT = "announcement"


class NotificationChannel(StrEnum):
    IN_APP = "in_app"
    PUSH = "push"
    EMAIL = "email"


# ------------------------------------------------------------------ moderation
class ReportTarget(StrEnum):
    POST = "post"
    COMMENT = "comment"
    USER = "user"
    MESSAGE = "message"
    CHAT = "chat"
    CHANNEL = "channel"
    STORY = "story"


class ReportReason(StrEnum):
    SPAM = "spam"
    NUDITY = "nudity"
    HATE_SPEECH = "hate_speech"
    VIOLENCE = "violence"
    HARASSMENT = "harassment"
    SELF_HARM = "self_harm"
    MISINFORMATION = "misinformation"
    IMPERSONATION = "impersonation"
    INTELLECTUAL_PROPERTY = "intellectual_property"
    ILLEGAL = "illegal"
    OTHER = "other"


class ReportState(StrEnum):
    OPEN = "open"
    TRIAGED = "triaged"
    ACTIONED = "actioned"
    DISMISSED = "dismissed"
    ESCALATED = "escalated"


class ModerationVerdict(StrEnum):
    NO_ACTION = "no_action"
    WARNING = "warning"
    CONTENT_REMOVED = "content_removed"
    CONTENT_LIMITED = "content_limited"
    SHADOW_BAN = "shadow_ban"
    TEMP_SUSPENSION = "temp_suspension"
    PERMANENT_BAN = "permanent_ban"


class AppealState(StrEnum):
    PENDING = "pending"
    UPHELD = "upheld"
    OVERTURNED = "overturned"


# ------------------------------------------------------------------ commerce
class ProductKind(StrEnum):
    CREATOR_SUBSCRIPTION = "creator_subscription"
    PAID_CHANNEL = "paid_channel"
    TIP = "tip"
    PLATFORM_PLUS = "platform_plus"


class SubscriptionState(StrEnum):
    INCOMPLETE = "incomplete"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELED = "canceled"
    EXPIRED = "expired"


class PaymentState(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REFUNDED = "refunded"
