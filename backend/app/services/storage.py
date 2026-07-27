"""Object storage: presigned uploads and signed read URLs.

The API never streams media bytes through itself. Uploads go directly from the client to
S3/MinIO with a presigned PUT, and reads go to a signed URL. That keeps large-body I/O off the
event loop entirely — a single 2 GB upload proxied through the API would occupy a worker for
minutes.

boto3 is synchronous, so every call is pushed to a thread with ``anyio.to_thread``. Presigning
is pure local computation (no network), but ``put_object``/``get_object`` genuinely block.
"""

from __future__ import annotations

import mimetypes
from functools import lru_cache
from typing import Any

import anyio

from app.config import settings
from app.core.logging import get_logger

logger = get_logger("storage")

# Magic-byte signatures. We sniff the *actual* bytes rather than trusting the declared
# Content-Type, because a client can claim anything. A "image/jpeg" that is really an HTML
# file is a stored-XSS vector on any origin that serves it inline.
MAGIC_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"RIFF", "image/webp"),  # refined by the WEBP tag at offset 8
    (b"\x00\x00\x00\x18ftyp", "video/mp4"),
    (b"\x00\x00\x00\x20ftyp", "video/mp4"),
    (b"\x1a\x45\xdf\xa3", "video/webm"),
    (b"OggS", "audio/ogg"),
    (b"ID3", "audio/mpeg"),
    (b"%PDF-", "application/pdf"),
)


def sniff_mime(header: bytes) -> str | None:
    """Identify a MIME type from the first bytes of a file."""
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    if header[4:12].startswith(b"ftyp"):
        brand = header[8:12]
        if brand in (b"avif", b"avis"):
            return "image/avif"
        if brand in (b"qt  ",):
            return "video/quicktime"
        return "video/mp4"
    for signature, mime in MAGIC_SIGNATURES:
        if header.startswith(signature):
            return mime
    return None


def mime_matches_declared(sniffed: str | None, declared: str) -> bool:
    """Allow a family match: an ``image/jpeg`` sniffed as ``image/jpeg`` is fine, and a
    declared ``video/mp4`` sniffed as ``video/quicktime`` is a container nuance, not an
    attack. A declared image that sniffs as a video is rejected."""
    if sniffed is None:
        return False
    if sniffed == declared:
        return True
    return sniffed.split("/")[0] == declared.split("/")[0]


@lru_cache(maxsize=1)
def _client() -> Any:
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT_URL,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        region_name=settings.S3_REGION,
        use_ssl=settings.S3_USE_SSL,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},  # MinIO needs path style
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


def object_key(prefix: str, media_id: str, extension: str) -> str:
    """Shard by the first two hex characters of the ID.

    Flat prefixes make S3 listings slow and hot-spot a single partition; a two-level shard
    spreads writes across 256 prefixes.
    """
    shard = media_id.replace("-", "")[:2]
    return f"{prefix}/{shard}/{media_id}{extension}"


def extension_for(mime_type: str, fallback: str = "") -> str:
    guessed = mimetypes.guess_extension(mime_type, strict=False)
    if guessed in (".jpe", ".jpeg"):
        return ".jpg"
    return guessed or fallback


async def ensure_bucket() -> None:
    """Create the bucket if it is missing. Idempotent, run at startup."""

    def _ensure() -> None:
        client = _client()
        try:
            client.head_bucket(Bucket=settings.S3_BUCKET)
        except Exception:
            try:
                client.create_bucket(Bucket=settings.S3_BUCKET)
                logger.info("storage.bucket_created", bucket=settings.S3_BUCKET)
            except Exception as exc:
                logger.warning("storage.bucket_unavailable", error=str(exc))

    await anyio.to_thread.run_sync(_ensure)


async def presign_put(key: str, mime_type: str, size_bytes: int) -> dict[str, Any]:
    """Presigned PUT URL. Content-Type is part of the signature, so the client cannot
    upload a different type than it declared."""

    def _sign() -> str:
        return _client().generate_presigned_url(
            "put_object",
            Params={
                "Bucket": settings.S3_BUCKET,
                "Key": key,
                "ContentType": mime_type,
            },
            ExpiresIn=settings.PRESIGNED_URL_TTL_SECONDS,
        )

    url = await anyio.to_thread.run_sync(_sign)
    return {
        "url": url,
        "headers": {"Content-Type": mime_type, "Content-Length": str(size_bytes)},
        "expires_in": settings.PRESIGNED_URL_TTL_SECONDS,
    }


async def presign_get(key: str, ttl_seconds: int | None = None) -> str:
    ttl = ttl_seconds or settings.MEDIA_URL_SIGNING_TTL_SECONDS

    def _sign() -> str:
        return _client().generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.S3_BUCKET, "Key": key},
            ExpiresIn=ttl,
        )

    return await anyio.to_thread.run_sync(_sign)


def public_url(key: str) -> str:
    """Unsigned URL, for objects intentionally world-readable (avatars, channel photos)."""
    return f"{settings.S3_PUBLIC_URL}/{settings.S3_BUCKET}/{key}"


async def put_bytes(key: str, data: bytes, mime_type: str) -> None:
    def _put() -> None:
        _client().put_object(
            Bucket=settings.S3_BUCKET,
            Key=key,
            Body=data,
            ContentType=mime_type,
            CacheControl="public, max-age=31536000, immutable",
        )

    await anyio.to_thread.run_sync(_put)


async def get_bytes(key: str, *, byte_range: str | None = None) -> bytes:
    def _get() -> bytes:
        kwargs: dict[str, Any] = {"Bucket": settings.S3_BUCKET, "Key": key}
        if byte_range:
            kwargs["Range"] = byte_range
        response = _client().get_object(**kwargs)
        body: bytes = response["Body"].read()
        return body

    return await anyio.to_thread.run_sync(_get)


async def head_object(key: str) -> dict[str, Any] | None:
    def _head() -> dict[str, Any] | None:
        try:
            return dict(_client().head_object(Bucket=settings.S3_BUCKET, Key=key))
        except Exception:
            return None

    return await anyio.to_thread.run_sync(_head)


async def delete_object(key: str) -> None:
    def _delete() -> None:
        _client().delete_object(Bucket=settings.S3_BUCKET, Key=key)

    await anyio.to_thread.run_sync(_delete)


async def storage_healthy() -> bool:
    def _check() -> bool:
        try:
            _client().head_bucket(Bucket=settings.S3_BUCKET)
            return True
        except Exception:
            return False

    return await anyio.to_thread.run_sync(_check)
