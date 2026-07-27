"""Media upload endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, UploadFile, status

from app.config import settings
from app.core.exceptions import BadRequest, PayloadTooLarge
from app.core.permissions import get_own_media
from app.core.rate_limit import limit_upload
from app.deps import SessionDep, VerifiedUser
from app.models import MediaKind, MediaState
from app.schemas.common import MediaOut, OkResponse
from app.schemas.content import UploadCompleteRequest, UploadIntentRequest, UploadIntentResponse
from app.services import media_pipeline, serializers, storage

router = APIRouter(prefix="/media", tags=["media"])


@router.post(
    "/upload-intent",
    response_model=UploadIntentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Reserve a media object and get a presigned upload URL",
    description=(
        "Validates the declared type and size, then returns a presigned PUT URL. "
        "Upload the bytes **directly** to that URL — do not proxy them through the API. "
        "Then call `/media/{id}/complete`.\n\n"
        "If you supply `sha256` and you have uploaded that exact content before, the existing "
        "processed object is returned and `upload_url` is empty."
    ),
)
async def upload_intent(
    payload: UploadIntentRequest,
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_upload)],
) -> UploadIntentResponse:
    ticket = await media_pipeline.create_upload_intent(
        session,
        user,
        kind=MediaKind(payload.kind),
        mime_type=payload.mime_type,
        size_bytes=payload.size_bytes,
        filename=payload.filename,
        sha256=payload.sha256,
        width=payload.width,
        height=payload.height,
        duration_seconds=payload.duration_seconds,
    )
    await session.commit()
    return UploadIntentResponse(
        media_id=ticket.media.id,
        upload_url=ticket.upload_url,
        headers=ticket.headers,
        expires_in=ticket.expires_in,
        chunk_size=settings.UPLOAD_CHUNK_BYTES,
    )


@router.post(
    "/{media_id}/complete",
    response_model=MediaOut,
    summary="Finish an upload and queue processing",
    responses={415: {"description": "Content does not match its declared type"}},
)
async def complete_upload(
    media_id: uuid.UUID,
    payload: UploadCompleteRequest,
    session: SessionDep,
    user: VerifiedUser,
) -> MediaOut:
    media = await get_own_media(session, media_id, user)
    await media_pipeline.complete_upload(
        session, media, sha256=payload.sha256, alt_text=payload.alt_text
    )
    await session.commit()

    from app.workers.tasks import process_media_task

    process_media_task.delay(str(media.id))
    return await serializers.media_out(media)  # type: ignore[return-value]


@router.post(
    "/{media_id}/chunk",
    response_model=MediaOut,
    summary="Append a chunk (resumable fallback upload)",
    description=(
        "For clients that cannot use presigned URLs, or for very large files behind flaky "
        "connections. Chunks are buffered in object storage and concatenated on completion. "
        "Prefer the presigned flow whenever possible — it keeps large bodies off the API."
    ),
)
async def upload_chunk(
    media_id: uuid.UUID,
    request: Request,
    chunk: Annotated[UploadFile, File(description="Raw chunk bytes")],
    session: SessionDep,
    user: VerifiedUser,
    _: Annotated[None, Depends(limit_upload)],
) -> MediaOut:
    media = await get_own_media(session, media_id, user)
    if media.state == MediaState.READY:
        raise BadRequest("This upload is already complete", code="already_complete")

    index_header = request.headers.get("x-chunk-index")
    if index_header is None or not index_header.isdigit():
        raise BadRequest("X-Chunk-Index header is required", code="missing_chunk_index")
    index = int(index_header)

    body = await chunk.read()
    if len(body) > settings.UPLOAD_CHUNK_BYTES * 2:
        raise PayloadTooLarge("Chunk is larger than the negotiated chunk size")

    await storage.put_bytes(f"{media.object_key}.part{index:06d}", body, "application/octet-stream")
    media.state = MediaState.UPLOADING
    media.chunks_received = max(media.chunks_received, index + 1)
    await session.commit()
    return await serializers.media_out(media)  # type: ignore[return-value]


@router.get("/{media_id}", response_model=MediaOut, summary="Media metadata and URLs")
async def get_media(media_id: uuid.UUID, session: SessionDep, user: VerifiedUser) -> MediaOut:
    media = await get_own_media(session, media_id, user)
    return await serializers.media_out(media)  # type: ignore[return-value]


@router.delete("/{media_id}", response_model=OkResponse, summary="Delete unattached media")
async def delete_media(media_id: uuid.UUID, session: SessionDep, user: VerifiedUser) -> OkResponse:
    """Only *unattached* media can be deleted here.

    Once a media object is part of a post or message, deleting it would leave a hole in someone
    else's timeline — deleting the post is the correct operation.
    """
    from sqlalchemy import func, select

    from app.models import MessageMedia, PostMedia

    media = await get_own_media(session, media_id, user)

    in_posts = await session.scalar(
        select(func.count()).select_from(PostMedia).where(PostMedia.media_id == media_id)
    )
    in_messages = await session.scalar(
        select(func.count()).select_from(MessageMedia).where(MessageMedia.media_id == media_id)
    )
    if int(in_posts or 0) or int(in_messages or 0):
        raise BadRequest(
            "This media is in use — delete the post or message instead", code="media_in_use"
        )

    await storage.delete_object(media.object_key)
    for rendition in media.renditions:
        await storage.delete_object(rendition.object_key)
    await session.delete(media)
    await session.commit()
    return OkResponse(message="Media deleted")
