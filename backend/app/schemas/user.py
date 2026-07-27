"""User, profile and social-graph schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import Field, HttpUrl, field_validator

from app.schemas.common import ORMModel, StrictModel, UserBrief, ViewerState


class ProfileLink(StrictModel):
    title: str = Field(max_length=48)
    url: HttpUrl


class UserPublic(UserBrief):
    """A profile as seen by someone else."""

    bio: str = ""
    pronouns: str | None = None
    links: list[dict] = Field(default_factory=list)
    location: str | None = None
    cover_url: str | None = None
    accent_hue: int = 211
    follower_count: int = 0
    following_count: int = 0
    post_count: int = 0
    created_at: datetime | None = None
    last_seen_at: datetime | None = Field(
        default=None, description="Null when the user's presence privacy hides it"
    )
    is_online: bool = False
    viewer: ViewerState = Field(default_factory=ViewerState)


class UserPrivate(UserPublic):
    """The caller's own profile, including settings never exposed to others."""

    email: str | None = None
    phone: str | None = None
    locale: str = "en"
    timezone: str = "UTC"
    theme: str = "system"
    account_type: str = "personal"
    status: str = "active"
    is_staff: bool = False
    totp_enabled: bool = False
    presence_privacy: str = "everyone"
    read_receipts_enabled: bool = True
    allow_message_requests: bool = True
    hide_like_counts: bool = False
    comment_keyword_filters: list[str] = Field(default_factory=list)
    unread_notification_count: int = 0
    email_verified_at: datetime | None = None
    deletion_scheduled_at: datetime | None = None


class UpdateProfileRequest(StrictModel):
    """Every field optional; omitted fields are left untouched (PATCH semantics)."""

    display_name: str | None = Field(default=None, max_length=64)
    bio: str | None = Field(default=None, max_length=500)
    pronouns: str | None = Field(default=None, max_length=32)
    location: str | None = Field(default=None, max_length=96)
    links: list[ProfileLink] | None = Field(default=None, max_length=5)
    username: str | None = Field(default=None, min_length=2, max_length=30)
    accent_hue: int | None = Field(default=None, ge=0, le=360)
    is_private: bool | None = None
    account_type: str | None = Field(default=None, pattern=r"^(personal|creator|business)$")
    locale: str | None = Field(default=None, pattern=r"^(en|fa)$")
    timezone: str | None = Field(default=None, max_length=64)
    theme: str | None = Field(default=None, pattern=r"^(system|light|dark)$")
    presence_privacy: str | None = Field(default=None, pattern=r"^(everyone|followers|nobody)$")
    read_receipts_enabled: bool | None = None
    allow_message_requests: bool | None = None
    hide_like_counts: bool | None = None
    comment_keyword_filters: list[str] | None = Field(default=None, max_length=100)

    @field_validator("comment_keyword_filters")
    @classmethod
    def _clean_filters(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return [word.strip()[:48] for word in value if word.strip()][:100]


class SetAvatarRequest(StrictModel):
    media_id: uuid.UUID


class MuteRequest(StrictModel):
    scope: str = Field(default="all", pattern=r"^(posts|stories|all)$")


class CloseFriendsRequest(StrictModel):
    user_ids: list[uuid.UUID] = Field(max_length=200)


class FollowResponse(ORMModel):
    state: str = Field(description="active when followed, pending for a private account")
    follower_count: int
    viewer: ViewerState


class FollowRequestOut(ORMModel):
    id: uuid.UUID
    user: UserBrief
    created_at: datetime


class SuggestedUser(ORMModel):
    user: UserBrief
    reason: str = Field(examples=["followed_by_3_people_you_follow"])
    mutual_count: int = 0
    score: float = 0.0


class BlockedUserOut(ORMModel):
    user: UserBrief
    created_at: datetime


class AccountDeletionResponse(ORMModel):
    scheduled_at: datetime
    grace_days: int
    message: str


class DataExportOut(ORMModel):
    id: uuid.UUID
    state: str
    created_at: datetime
    completed_at: datetime | None = None
    download_url: str | None = None
    size_bytes: int = 0


class InsightsSummary(ORMModel):
    reach: int
    impressions: int
    profile_visits: int
    follower_delta: int
    engagement_rate: float
    period_days: int


class FollowerSeriesPoint(ORMModel):
    date: str
    followers: int
    gained: int
    lost: int


class AudienceInsights(ORMModel):
    series: list[FollowerSeriesPoint]
    best_hours_utc: list[int] = Field(
        description="Hours of day, ranked by historical engagement of your followers"
    )
    top_locales: dict[str, int] = Field(default_factory=dict)
