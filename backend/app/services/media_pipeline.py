"""Media pipeline: validate, transform, derive.

Three stages, deliberately separated:

1. **Intent** (request path, fast) — validate the declared MIME type and size against the
   configured caps, create a ``pending`` row, hand back a presigned PUT.
2. **Complete** (request path, fast) — confirm the object exists in storage, sniff its real
   magic bytes, then enqueue processing. Nothing expensive happens here.
3. **Process** (worker, slow) — strip EXIF, generate renditions, compute the blurhash, build
   the HLS ladder, extract the waveform, write everything back and flip the state to ``ready``.

The split matters because stage 3 is CPU-bound. Running FFmpeg inside the API process would
block the event loop for every other request on that worker.
"""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import (
    BadRequest,
    MediaNotReady,
    PayloadTooLarge,
    UnsupportedMedia,
)
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models import Media, MediaKind, MediaRendition, MediaState, User
from app.services import storage
from app.utils import blurhash as blurhash_util
from app.utils.ids import uuid7

logger = get_logger("media")

SIZE_CAPS: dict[MediaKind, int] = {
    MediaKind.IMAGE: settings.MAX_IMAGE_BYTES,
    MediaKind.GIF: settings.MAX_IMAGE_BYTES,
    MediaKind.STICKER: settings.MAX_IMAGE_BYTES,
    MediaKind.VIDEO: settings.MAX_VIDEO_BYTES,
    MediaKind.VIDEO_NOTE: settings.MAX_VIDEO_BYTES,
    MediaKind.AUDIO: settings.MAX_FILE_BYTES,
    MediaKind.VOICE: settings.MAX_IMAGE_BYTES,
    MediaKind.FILE: settings.MAX_FILE_BYTES,
}

ALLOWED_MIMES: dict[MediaKind, list[str]] = {
    MediaKind.IMAGE: settings.ALLOWED_IMAGE_MIMES,
    MediaKind.GIF: ["image/gif", "video/mp4", "image/webp"],
    MediaKind.STICKER: ["image/webp", "image/png", "video/webm"],
    MediaKind.VIDEO: settings.ALLOWED_VIDEO_MIMES,
    MediaKind.VIDEO_NOTE: settings.ALLOWED_VIDEO_MIMES,
    MediaKind.AUDIO: settings.ALLOWED_AUDIO_MIMES,
    MediaKind.VOICE: settings.ALLOWED_AUDIO_MIMES,
}

STORAGE_PREFIX: dict[MediaKind, str] = {
    MediaKind.IMAGE: "images",
    MediaKind.GIF: "gifs",
    MediaKind.STICKER: "stickers",
    MediaKind.VIDEO: "videos",
    MediaKind.VIDEO_NOTE: "notes",
    MediaKind.AUDIO: "audio",
    MediaKind.VOICE: "voice",
    MediaKind.FILE: "files",
}


@dataclass(frozen=True)
class UploadTicket:
    media: Media
    upload_url: str
    headers: dict[str, str]
    expires_in: int


# --------------------------------------------------------------------- stage 1
async def create_upload_intent(
    session: AsyncSession,
    owner: User,
    *,
    kind: MediaKind,
    mime_type: str,
    size_bytes: int,
    filename: str | None = None,
    sha256: str | None = None,
    width: int | None = None,
    height: int | None = None,
    duration_seconds: float | None = None,
) -> UploadTicket:
    cap = SIZE_CAPS.get(kind, settings.MAX_FILE_BYTES)
    if size_bytes > cap:
        raise PayloadTooLarge(
            f"{kind} uploads are limited to {cap // (1024 * 1024)} MB",
            detail={"max_bytes": cap, "provided_bytes": size_bytes},
        )

    allowed = ALLOWED_MIMES.get(kind)
    if allowed is not None and mime_type not in allowed:
        raise UnsupportedMedia(
            f"{mime_type} is not an accepted type for {kind}",
            detail={"allowed": allowed},
        )

    # Deduplicate by content hash: re-uploading the same photo reuses the processed object
    # instead of paying for the transcode again.
    if sha256:
        existing = await session.execute(
            select(Media).where(
                Media.owner_id == owner.id,
                Media.sha256 == sha256,
                Media.state == MediaState.READY,
            )
        )
        duplicate = existing.scalar_one_or_none()
        if duplicate is not None:
            logger.info("media.dedup_hit", media_id=str(duplicate.id))
            return UploadTicket(media=duplicate, upload_url="", headers={}, expires_in=0)

    media_id = uuid7()
    extension = storage.extension_for(mime_type, Path(filename or "").suffix or ".bin")
    key = storage.object_key(STORAGE_PREFIX.get(kind, "files"), str(media_id), extension)

    media = Media(
        id=media_id,
        owner_id=owner.id,
        kind=kind,
        state=MediaState.PENDING,
        object_key=key,
        bucket=settings.S3_BUCKET,
        mime_type=mime_type,
        declared_mime_type=mime_type,
        size_bytes=size_bytes,
        sha256=sha256,
        width=width,
        height=height,
        duration_seconds=duration_seconds,
        original_filename=(filename or "")[:255] or None,
    )
    session.add(media)
    await session.flush()

    presigned = await storage.presign_put(key, mime_type, size_bytes)
    return UploadTicket(
        media=media,
        upload_url=presigned["url"],
        headers=presigned["headers"],
        expires_in=presigned["expires_in"],
    )


# --------------------------------------------------------------------- stage 2
async def complete_upload(
    session: AsyncSession, media: Media, *, sha256: str | None = None, alt_text: str | None = None
) -> Media:
    """Confirm the object landed, verify its real type, then queue processing."""
    if media.state == MediaState.READY:
        return media

    head = await storage.head_object(media.object_key)
    if head is None:
        raise BadRequest("Upload has not arrived in storage yet", code="upload_missing")

    actual_size = int(head.get("ContentLength", 0))
    cap = SIZE_CAPS.get(media.kind, settings.MAX_FILE_BYTES)
    if actual_size > cap:
        await storage.delete_object(media.object_key)
        media.state = MediaState.FAILED
        media.error_message = "Uploaded object exceeds the size cap"
        await session.flush()
        raise PayloadTooLarge(detail={"max_bytes": cap, "actual_bytes": actual_size})

    # Magic-byte verification: the declared Content-Type is a claim, not evidence.
    header = await storage.get_bytes(media.object_key, byte_range="bytes=0-63")
    sniffed = storage.sniff_mime(header)
    if media.kind != MediaKind.FILE and not storage.mime_matches_declared(
        sniffed, media.declared_mime_type
    ):
        await storage.delete_object(media.object_key)
        media.state = MediaState.QUARANTINED
        media.error_message = f"Content does not match declared type (sniffed: {sniffed})"
        await session.flush()
        logger.warning(
            "media.mime_mismatch",
            media_id=str(media.id),
            declared=media.declared_mime_type,
            sniffed=sniffed,
        )
        raise UnsupportedMedia("File content does not match its declared type")

    if sniffed:
        media.mime_type = sniffed
    media.size_bytes = actual_size
    if sha256:
        media.sha256 = sha256
    if alt_text is not None:
        media.alt_text = alt_text[:1000]
    media.state = MediaState.PROCESSING
    media.processing_started_at = utcnow()
    await session.flush()
    return media


def require_ready(media: Media) -> None:
    if media.state != MediaState.READY:
        raise MediaNotReady(detail={"media_id": str(media.id), "state": str(media.state)})


# --------------------------------------------------------------------- stage 3
async def process_media(session: AsyncSession, media_id: uuid.UUID) -> Media:
    """The worker entry point. Idempotent: safe to retry after a crash."""
    media = await session.get(Media, media_id)
    if media is None:
        raise BadRequest("Media not found")
    if media.state == MediaState.READY:
        return media

    try:
        source = await storage.get_bytes(media.object_key)
        if media.kind in (MediaKind.IMAGE, MediaKind.GIF, MediaKind.STICKER):
            await _process_image(session, media, source)
        elif media.kind in (MediaKind.VIDEO, MediaKind.VIDEO_NOTE):
            await _process_video(session, media, source)
        elif media.kind in (MediaKind.AUDIO, MediaKind.VOICE):
            await _process_audio(session, media, source)
        else:
            media.exif_stripped = False  # opaque files are stored as-is

        media.state = MediaState.READY
        media.processed_at = utcnow()
        media.error_message = None
    except Exception as exc:
        logger.exception("media.processing_failed", media_id=str(media_id))
        media.state = MediaState.FAILED
        media.error_message = str(exc)[:500]

    await session.flush()
    return media


async def _process_image(session: AsyncSession, media: Media, source: bytes) -> None:
    """Strip EXIF, emit WebP renditions, compute the blurhash.

    EXIF removal is a privacy requirement, not an optimisation: phone photos carry GPS
    coordinates, and publishing a holiday snap should not publish a home address. We rebuild
    the image from raw pixel data, which drops every metadata block including maker notes.
    """
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(source)) as opened:
        # honour orientation before discarding EXIF
        image: Image.Image = ImageOps.exif_transpose(opened) or opened
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA" if "A" in image.mode else "RGB")

        media.width, media.height = image.size

        # Blurhash from a tiny thumbnail — the DCT is O(pixels × components), so a 32 px
        # sample gives an identical-looking hash for a fraction of the work.
        thumb = image.convert("RGB").copy()
        thumb.thumbnail((32, 32))
        pixels = list(thumb.getdata())
        media.blurhash = blurhash_util.encode(pixels, thumb.width, thumb.height, 4, 3)
        media.average_color = blurhash_util.average_color(pixels)

        widths = [w for w in settings.IMAGE_RENDITIONS if w <= max(image.width, 160)]
        if image.width not in widths:
            widths.append(min(image.width, max(settings.IMAGE_RENDITIONS)))

        existing_labels = {r.label for r in media.renditions}
        for width in sorted(set(widths)):
            label = f"{width}w"
            if label in existing_labels:
                continue
            ratio = width / image.width
            resized = image.resize(
                (width, max(1, round(image.height * ratio))), Image.Resampling.LANCZOS
            )
            buffer = io.BytesIO()
            resized.convert("RGB").save(buffer, format="WEBP", quality=82, method=4)
            payload = buffer.getvalue()

            key = f"{media.object_key.rsplit('.', 1)[0]}_{label}.webp"
            await storage.put_bytes(key, payload, "image/webp")
            session.add(
                MediaRendition(
                    media_id=media.id,
                    label=label,
                    object_key=key,
                    mime_type="image/webp",
                    width=resized.width,
                    height=resized.height,
                    size_bytes=len(payload),
                )
            )

        # Re-encode the canonical object without metadata.
        clean = io.BytesIO()
        image.convert("RGB").save(clean, format="WEBP", quality=88, method=4)
        await storage.put_bytes(media.object_key, clean.getvalue(), "image/webp")
        media.mime_type = "image/webp"
        media.exif_stripped = True

    await session.flush()


async def _run(
    command: list[str],
    # ASYNC109 wants callers to own the deadline via a cancel scope, but this timeout is
    # handed to ``asyncio.wait_for`` around a *subprocess* we must also SIGKILL.
    timeout: int = 900,  # noqa: ASYNC109
) -> tuple[int, bytes, bytes]:
    """Run a subprocess off the event loop, with a hard timeout.

    ``asyncio.create_subprocess_exec`` (not ``shell``) means no shell is involved and no
    argument can be interpreted as a command — the only safe way to invoke FFmpeg.
    """
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except TimeoutError:
        process.kill()
        raise
    return process.returncode or 0, stdout, stderr


async def probe(path: str) -> dict[str, Any]:
    code, stdout, _ = await _run(
        [
            settings.FFPROBE_BINARY,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            path,
        ],
        timeout=60,
    )
    if code != 0:
        return {}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        return {}


async def _process_video(session: AsyncSession, media: Media, source: bytes) -> None:
    """Build an HLS ladder plus a poster frame.

    Only rungs *below* the source resolution are produced — upscaling 480p to 1080p wastes
    bytes and bandwidth to deliver a blurrier picture.
    """
    with tempfile.TemporaryDirectory(prefix="astra-media-") as workdir:
        work = Path(workdir)
        input_path = work / "input"
        input_path.write_bytes(source)

        metadata = await probe(str(input_path))
        video_stream: dict[str, Any] = next(
            (s for s in metadata.get("streams", []) if s.get("codec_type") == "video"), {}
        )
        audio_stream = next(
            (s for s in metadata.get("streams", []) if s.get("codec_type") == "audio"), None
        )

        media.width = int(video_stream.get("width") or 0) or media.width
        media.height = int(video_stream.get("height") or 0) or media.height
        media.has_audio = audio_stream is not None
        duration = metadata.get("format", {}).get("duration")
        if duration:
            media.duration_seconds = float(duration)
        bitrate = metadata.get("format", {}).get("bit_rate")
        if bitrate:
            media.bitrate = int(bitrate)
        frame_rate = video_stream.get("avg_frame_rate", "0/1")
        if "/" in frame_rate:
            numerator, _, denominator = frame_rate.partition("/")
            if denominator and float(denominator) != 0:
                media.frame_rate = round(float(numerator) / float(denominator), 3)

        # Poster frame, one second in (frame zero is often black).
        poster_path = work / "poster.jpg"
        seek = "1" if (media.duration_seconds or 0) > 1.5 else "0"
        await _run(
            [
                settings.FFMPEG_BINARY,
                "-y",
                "-ss",
                seek,
                "-i",
                str(input_path),
                "-frames:v",
                "1",
                "-q:v",
                "3",
                str(poster_path),
            ],
            timeout=120,
        )
        if poster_path.exists():
            poster_key = f"{media.object_key.rsplit('.', 1)[0]}_poster.jpg"
            await storage.put_bytes(poster_key, poster_path.read_bytes(), "image/jpeg")
            media.poster_key = poster_key

            from PIL import Image

            with Image.open(poster_path) as poster:
                thumb = poster.convert("RGB")
                thumb.thumbnail((32, 32))
                pixels = list(thumb.getdata())
                media.blurhash = blurhash_util.encode(pixels, thumb.width, thumb.height, 4, 3)
                media.average_color = blurhash_util.average_color(pixels)

        source_height = media.height or 720
        ladder = [h for h in settings.HLS_LADDER if h <= source_height] or [
            min(settings.HLS_LADDER)
        ]
        variant_lines: list[str] = ["#EXTM3U", "#EXT-X-VERSION:3"]
        existing_labels = {r.label for r in media.renditions}

        for height in ladder:
            label = f"{height}p"
            if label in existing_labels:
                continue
            variant_dir = work / label
            variant_dir.mkdir(exist_ok=True)
            bandwidth = {240: 400_000, 480: 1_200_000, 720: 2_800_000, 1080: 5_000_000}[height]

            code, _, stderr = await _run(
                [
                    settings.FFMPEG_BINARY,
                    "-y",
                    "-i",
                    str(input_path),
                    "-vf",
                    f"scale=-2:{height}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-profile:v",
                    "main",
                    "-crf",
                    "23",
                    "-maxrate",
                    str(bandwidth),
                    "-bufsize",
                    str(bandwidth * 2),
                    "-g",
                    "48",
                    "-keyint_min",
                    "48",
                    "-sc_threshold",
                    "0",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-ac",
                    "2",
                    "-f",
                    "hls",
                    "-hls_time",
                    "4",
                    "-hls_playlist_type",
                    "vod",
                    "-hls_segment_filename",
                    str(variant_dir / "seg_%03d.ts"),
                    str(variant_dir / "index.m3u8"),
                ]
            )
            if code != 0:
                logger.warning(
                    "media.hls_rung_failed",
                    height=height,
                    error=stderr[-400:].decode(errors="replace"),
                )
                continue

            prefix = f"{media.object_key.rsplit('.', 1)[0]}_hls/{label}"
            total_bytes = 0
            for artefact in sorted(variant_dir.iterdir()):
                payload = artefact.read_bytes()
                total_bytes += len(payload)
                mime = (
                    "application/vnd.apple.mpegurl" if artefact.suffix == ".m3u8" else "video/mp2t"
                )
                await storage.put_bytes(f"{prefix}/{artefact.name}", payload, mime)

            session.add(
                MediaRendition(
                    media_id=media.id,
                    label=label,
                    object_key=f"{prefix}/index.m3u8",
                    mime_type="application/vnd.apple.mpegurl",
                    height=height,
                    size_bytes=total_bytes,
                    bitrate=bandwidth,
                    is_hls=True,
                )
            )
            variant_lines.append(f"#EXT-X-STREAM-INF:BANDWIDTH={bandwidth},RESOLUTION=?x{height}")
            variant_lines.append(f"{label}/index.m3u8")

        if len(variant_lines) > 2:
            master_key = f"{media.object_key.rsplit('.', 1)[0]}_hls/master.m3u8"
            await storage.put_bytes(
                master_key,
                ("\n".join(variant_lines) + "\n").encode(),
                "application/vnd.apple.mpegurl",
            )
            media.hls_playlist_key = master_key

    await session.flush()


async def _process_audio(session: AsyncSession, media: Media, source: bytes) -> None:
    """Extract a waveform for voice notes.

    The waveform is 64 amplitude buckets, 0–100. Precomputing it server-side means the client
    can draw the bars immediately instead of downloading and decoding the audio first.
    """
    with tempfile.TemporaryDirectory(prefix="astra-audio-") as workdir:
        work = Path(workdir)
        input_path = work / "input"
        input_path.write_bytes(source)

        metadata = await probe(str(input_path))
        duration = metadata.get("format", {}).get("duration")
        if duration:
            media.duration_seconds = float(duration)
        media.has_audio = True

        raw_path = work / "mono.raw"
        code, _, _ = await _run(
            [
                settings.FFMPEG_BINARY,
                "-y",
                "-i",
                str(input_path),
                "-ac",
                "1",
                "-ar",
                "8000",
                "-f",
                "s16le",
                str(raw_path),
            ],
            timeout=300,
        )
        if code == 0 and raw_path.exists():
            samples = raw_path.read_bytes()
            media.waveform = _waveform_from_pcm(samples, buckets=64)

    await session.flush()


def _waveform_from_pcm(samples: bytes, buckets: int = 64) -> list[int]:
    """Peak amplitude per bucket, normalised to 0–100.

    Peak rather than RMS: peaks are what make speech look like speech on a waveform, while RMS
    flattens everything into a similar-looking blob.
    """
    import array

    if len(samples) < 2:
        return [0] * buckets
    pcm = array.array("h")
    pcm.frombytes(samples[: len(samples) - (len(samples) % 2)])
    if not pcm:
        return [0] * buckets

    bucket_size = max(1, len(pcm) // buckets)
    peaks: list[int] = []
    for index in range(buckets):
        chunk = pcm[index * bucket_size : (index + 1) * bucket_size]
        peaks.append(max((abs(v) for v in chunk), default=0))

    ceiling = max(peaks) or 1
    return [min(100, round(peak * 100 / ceiling)) for peak in peaks]
