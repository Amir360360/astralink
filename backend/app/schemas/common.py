"""Shared schema building blocks."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class ORMModel(BaseModel):
    """Base for response models read straight off an ORM object."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class StrictModel(BaseModel):
    """Base for request bodies.

    ``extra="forbid"`` is deliberate: a typo'd field name should be a 422, not a silently
    ignored setting the user believes they changed.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ErrorDetail(BaseModel):
    code: str = Field(examples=["not_found"])
    message: str = Field(examples=["Post not found"])
    detail: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


class OkResponse(BaseModel):
    ok: bool = True
    message: str | None = None


class CountResponse(BaseModel):
    count: int


class IdResponse(BaseModel):
    id: uuid.UUID


class CursorPage(BaseModel, Generic[T]):
    """Documented shape of every list response."""

    items: list[T]
    next_cursor: str | None = Field(
        default=None,
        description="Pass back as ?cursor= to fetch the next page. Null when exhausted.",
        examples=["eyJjIjoiMjAyNi0wNy0yN1QxMjowMDowMFoiLCJpIjoiMDE5..."],
    )
    has_more: bool = False
    total: int | None = None


class MediaRenditionOut(ORMModel):
    label: str
    width: int | None = None
    height: int | None = None
    mime_type: str
    url: str
    is_hls: bool = False


class MediaOut(ORMModel):
    id: uuid.UUID
    kind: str
    state: str
    mime_type: str
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    aspect_ratio: float | None = None
    blurhash: str | None = None
    average_color: str | None = None
    alt_text: str = ""
    url: str | None = None
    poster_url: str | None = None
    hls_url: str | None = None
    waveform: list[int] | None = None
    renditions: list[MediaRenditionOut] = Field(default_factory=list)
    original_filename: str | None = None
    size_bytes: int = 0


class UserBrief(ORMModel):
    """Compact author card — the shape embedded in feeds, comments and chat lists.

    Keeping this small matters: a feed page contains 20 of these, and every extra field is
    multiplied by 20 on the wire.
    """

    id: uuid.UUID
    username: str
    display_name: str
    avatar_url: str | None = None
    avatar_blurhash: str | None = None
    is_verified: bool = False
    is_private: bool = False
    account_type: str = "personal"
    is_bot: bool = False


class ViewerState(BaseModel):
    """How the *requesting* user relates to the object.

    Bundled into one object rather than scattered as top-level booleans so it is obvious which
    fields are viewer-dependent and therefore uncacheable across users.
    """

    liked: bool = False
    saved: bool = False
    following: bool = False
    follow_requested: bool = False
    followed_by: bool = False
    blocked: bool = False
    muted: bool = False
    can_view_content: bool = True
    is_close_friend: bool = False
    subscribed: bool = False


class GeoPoint(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    name: str | None = Field(default=None, max_length=160)


class EntityOut(BaseModel):
    """A rich-text range. ``offset``/``length`` are UTF-16 code units (see utils/text.py)."""

    type: str
    offset: int = Field(ge=0)
    length: int = Field(gt=0)
    url: str | None = None
    user_id: uuid.UUID | None = None
    language: str | None = None


class EntityIn(StrictModel):
    type: str = Field(pattern=r"^(bold|italic|underline|strike|spoiler|code|pre|quote|link)$")
    offset: int = Field(ge=0)
    length: int = Field(gt=0)
    url: str | None = Field(default=None, max_length=2048)
    language: str | None = Field(default=None, max_length=24)


class TimeRange(BaseModel):
    start: datetime
    end: datetime


class HealthReport(BaseModel):
    status: str
    version: str
    checks: dict[str, bool]
    degraded: list[str] = Field(default_factory=list)
