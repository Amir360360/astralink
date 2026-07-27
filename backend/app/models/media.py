"""Media objects and their derived renditions.

A ``Media`` row is created *before* the bytes exist: the client asks for an upload intent,
gets a presigned URL, and the row tracks the object through
``pending → uploading → processing → ready``. Nothing references a media object for display
until it reaches ``ready``, which is what stops a half-transcoded video appearing in a feed.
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
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import GUID, Base, JSONBOrJSON, TimestampMixin, UUIDPrimaryKey, string_enum
from app.models.enums import MediaKind, MediaState


class Media(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "medias"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[MediaKind] = mapped_column(string_enum(MediaKind, "media_kind"), nullable=False)
    state: Mapped[MediaState] = mapped_column(
        string_enum(MediaState, "media_state"),
        nullable=False,
        default=MediaState.PENDING,
        index=True,
    )

    # ---- object storage
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    bucket: Mapped[str] = mapped_column(String(96), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(96), nullable=False)
    declared_mime_type: Mapped[str] = mapped_column(String(96), nullable=False, default="")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)

    # ---- intrinsic properties
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    frame_rate: Mapped[float | None] = mapped_column(Float)
    bitrate: Mapped[int | None] = mapped_column(Integer)
    has_audio: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # ---- presentation
    blurhash: Mapped[str | None] = mapped_column(String(48))
    average_color: Mapped[str | None] = mapped_column(String(9))
    alt_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    poster_key: Mapped[str | None] = mapped_column(String(512))
    hls_playlist_key: Mapped[str | None] = mapped_column(String(512))
    waveform: Mapped[list[int] | None] = mapped_column(JSONBOrJSON)  # voice-note peaks, 0-100
    original_filename: Mapped[str | None] = mapped_column(String(255))

    # ---- pipeline bookkeeping
    upload_id: Mapped[str | None] = mapped_column(String(191))  # multipart / resumable ID
    chunks_received: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    nsfw_score: Mapped[float | None] = mapped_column(Float)
    malware_scanned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    exif_stripped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONBOrJSON, nullable=False, default=dict)

    renditions: Mapped[list[MediaRendition]] = relationship(
        "MediaRendition",
        back_populates="media",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="MediaRendition.width",
    )

    __table_args__ = (
        Index("ix_medias_owner_state_created", "owner_id", "state", "created_at"),
        UniqueConstraint("bucket", "object_key", name="uq_media_object"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
    )

    @property
    def is_ready(self) -> bool:
        return self.state == MediaState.READY

    @property
    def aspect_ratio(self) -> float | None:
        if self.width and self.height:
            return round(self.width / self.height, 4)
        return None


class MediaRendition(Base, UUIDPrimaryKey, TimestampMixin):
    """One derived output: a WebP/AVIF size, or one rung of the HLS ladder."""

    __tablename__ = "media_renditions"

    media_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(24), nullable=False)  # "640w", "720p", "poster"
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(96), nullable=False)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bitrate: Mapped[int | None] = mapped_column(Integer)
    is_hls: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    media: Mapped[Media] = relationship("Media", back_populates="renditions")

    __table_args__ = (UniqueConstraint("media_id", "label", name="uq_rendition_label"),)


class AudioTrack(Base, UUIDPrimaryKey, TimestampMixin):
    """Reels audio library entry. Original audio from a reel also gets a row, which is what
    makes "use this sound" possible."""

    __tablename__ = "audio_tracks"

    title: Mapped[str] = mapped_column(String(160), nullable=False)
    artist: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    media_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="SET NULL")
    )
    source_post_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), index=True)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    is_original: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_licensed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="SET NULL")
    )

    __table_args__ = (Index("ix_audio_tracks_use_count", "use_count"),)


class StickerPack(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "sticker_packs"

    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(96), nullable=False)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL")
    )
    is_animated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_official: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    install_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    stickers: Mapped[list[Sticker]] = relationship(
        "Sticker", back_populates="pack", lazy="selectin", cascade="all, delete-orphan"
    )


class Sticker(Base, UUIDPrimaryKey, TimestampMixin):
    __tablename__ = "stickers"

    pack_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("sticker_packs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    emoji: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    media_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("medias.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    pack: Mapped[StickerPack] = relationship("StickerPack", back_populates="stickers")
