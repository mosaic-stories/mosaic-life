"""Operations on an unfinished upload, private to its starter."""

import asyncio
import logging
from prometheus_client import Counter
from ..config import get_settings
from ..schemas.multipart import CompleteParts
from ..schemas.world import WorldMedia, world_media
from ..adapters.storage import audio_source
from ..services.audio_probe import probe_audio, InvalidAudio
from ..services.media import confirm_multipart
from ..services.world_media import in_legacy_gallery
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from opentelemetry import trace
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.storage import StorageAdapter, get_storage_adapter
from ..auth.middleware import require_auth
from ..database import get_db
from ..models.media import Media, MediaUpload
from ..schemas.multipart import (
    ReceivedPart,
    SignedPart,
    SignedParts,
    SignParts,
    UploadProgress,
)
from ..services.knowledge_read import require_knowledge_access
from .no_store import private_no_store

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}/media/{media_id}/upload",
    tags=["world-capture", "experimental"],
    dependencies=[Depends(private_no_store)],
    responses={404: {"description": "No such upload"}},
)
experimental = {"x-experimental": True}
tracer = trace.get_tracer("core-api.world")


@dataclass
class Pending:
    db: AsyncSession
    media: Media
    upload: MediaUpload
    storage: StorageAdapter


async def pending(
    legacy_id: UUID,
    media_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Pending:
    user_id = require_auth(request).user_id
    missing = HTTPException(404, "No such upload")
    row = (
        await db.execute(
            select(Media, MediaUpload)
            .join(MediaUpload)
            .where(
                Media.id == media_id,
                Media.owner_id == user_id,
                Media.upload_legacy_id == legacy_id,
                Media.confirmed_at.is_(None),
                MediaUpload.expires_at > datetime.now(UTC),
            )
            .with_for_update()
        )
    ).one_or_none()
    if not row:
        raise missing
    try:
        access = await require_knowledge_access(
            db, legacy_id=legacy_id, user_id=user_id
        )
    except HTTPException as exc:
        if exc.status_code == 403:
            raise missing from None
        raise
    if not access.can_review:
        raise missing
    return Pending(db, row[0], row[1], get_storage_adapter())


@router.post(
    "/parts",
    operation_id="signUploadParts",
    summary="Sign upload parts",
    openapi_extra=experimental,
)
async def sign_parts(data: SignParts, item: Pending = Depends(pending)) -> SignedParts:
    numbers = data.part_numbers
    if any(n < 1 or n > item.upload.part_count for n in numbers) or len(
        set(numbers)
    ) != len(numbers):
        raise HTTPException(422, "Please choose valid parts.")
    with tracer.start_as_current_span(
        "media.upload.parts.sign",
        attributes={"media_id": str(item.media.id), "count": len(numbers)},
    ):
        return SignedParts(
            parts=[
                SignedPart(
                    number=n,
                    url=item.storage.sign_part(
                        item.media.storage_path, item.upload.upload_id, n
                    ),
                )
                for n in numbers
            ]
        )


@router.get(
    "",
    operation_id="getUploadProgress",
    summary="Read received upload parts",
    openapi_extra=experimental,
)
async def progress(item: Pending = Depends(pending)) -> UploadProgress:
    upload = item.upload
    parts = await asyncio.to_thread(
        item.storage.list_parts, item.media.storage_path, upload.upload_id
    )
    return UploadProgress(
        part_count=upload.part_count,
        part_size=upload.part_size,
        expires_at=upload.expires_at,
        received=[ReceivedPart.model_validate(p, from_attributes=True) for p in parts],
    )


@router.delete(
    "",
    operation_id="abortUpload",
    summary="Abort a multipart upload",
    status_code=204,
    openapi_extra=experimental,
)
async def abort(item: Pending = Depends(pending)) -> None:
    await asyncio.to_thread(
        item.storage.abort_multipart, item.media.storage_path, item.upload.upload_id
    )
    await item.db.delete(item.upload)
    await item.db.delete(item.media)
    await item.db.commit()


logger = logging.getLogger(__name__)
completions = Counter(
    "core_api_media_upload_completions_total",
    "Multipart upload results",
    ["kind", "result"],
)


async def _verify(item: Pending) -> None:
    storage, media, upload = item.storage, item.media, item.upload
    settings = get_settings()
    audio = media.consent is not None
    limit = settings.max_audio_upload_bytes if audio else settings.max_upload_size_bytes
    size = await asyncio.to_thread(storage.get_file_size, media.storage_path)
    if size != upload.declared_size or size > limit:
        raise HTTPException(400, "The file size changed. Please choose the file again.")
    media.size_bytes = size
    if not audio:
        return
    try:
        info = await probe_audio(audio_source(storage, media.storage_path))
        if info.audio_streams != 1 or info.video_streams or not info.codec:
            raise InvalidAudio
        formats = {
            "audio/webm": ("webm", "opus"),
            "audio/ogg": ("ogg", "opus"),
            "audio/mp4": ("mp4", "aac"),
            "audio/x-m4a": ("m4a", "aac"),
            "audio/aac": ("aac", "aac"),
            "audio/mpeg": ("mp3", "mp3"),
            "audio/flac": ("flac", "flac"),
            "audio/wav": ("wav", None),
            "audio/x-wav": ("wav", None),
        }
        container, codec = formats[media.content_type]
        if container not in info.format_name.split(",") or (
            codec and info.codec != codec
        ):
            raise InvalidAudio
    except (InvalidAudio, TimeoutError):  # fmt: skip
        raise HTTPException(
            400, "We couldn’t read this recording. Please choose an audio file."
        ) from None
    if info.duration_ms > settings.max_audio_seconds * 1000:
        raise HTTPException(
            400,
            f"Recordings can be up to {settings.max_audio_seconds / 60:g} minutes long.",
        )
    media.duration_ms = info.duration_ms


@router.post(
    "/complete",
    operation_id="completeUpload",
    summary="Complete a multipart upload",
    openapi_extra=experimental,
)
async def complete(
    data: CompleteParts, legacy_id: UUID, item: Pending = Depends(pending)
) -> WorldMedia:
    db, media, upload, storage = item.db, item.media, item.upload, item.storage
    kind = "audio" if media.consent else "image"
    fields = {
        "media_id": str(media.id),
        "user_id": str(media.owner_id),
        "kind": kind,
        "parts": upload.part_count,
    }
    with tracer.start_as_current_span("media.upload.complete") as span:
        span.set_attributes(
            {"media_id": str(media.id), "kind": kind, "parts": upload.part_count}
        )
        parts = await asyncio.to_thread(
            storage.list_parts, media.storage_path, upload.upload_id
        )
        if (
            len(parts) != upload.part_count
            or len(data.parts) != len(parts)
            or sorted((p.number, p.etag) for p in data.parts)
            != [(p.number, p.etag) for p in parts]
            or any(p.number != i for i, p in enumerate(parts, 1))
        ):
            raise HTTPException(
                400, "Some parts are missing. Please resume the upload."
            )
        await asyncio.to_thread(
            storage.complete_multipart, media.storage_path, upload.upload_id, parts
        )
        try:
            await _verify(item)
        except HTTPException as exc:
            await asyncio.to_thread(storage.delete_file, media.storage_path)
            await db.delete(upload)
            await db.delete(media)
            await db.commit()
            span.set_attribute("result", "refused")
            completions.labels(kind, "refused").inc()
            logger.info("media.upload.refused", extra={**fields, "reason": exc.detail})
            raise
        await confirm_multipart(db, media, upload)
        span.set_attributes(
            {
                "result": "completed",
                "size_bytes": media.size_bytes,
                "duration_ms": media.duration_ms or 0,
            }
        )
        completions.labels(kind, "completed").inc()
        logger.info(
            "media.upload.completed",
            extra={
                **fields,
                "size_bytes": media.size_bytes,
                "duration_ms": media.duration_ms,
            },
        )
        return world_media(
            media,
            legacy_id,
            in_gallery=await in_legacy_gallery(db, media.id, legacy_id),
            viewer_id=media.owner_id,
        )
