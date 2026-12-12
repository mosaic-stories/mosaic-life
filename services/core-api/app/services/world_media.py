"""Legacy-scoped media helpers for the World media operations.

``story-attachments`` design D5. The routes in ``app/routes/world_media.py`` call
these; the media read rule itself stays in ``media_access``.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import yaml
from ..schemas.multipart import MultipartUpload, RecordingOptions
from ..config.settings import normalize_content_type
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import and_, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.storage import get_storage_adapter
from ..config import get_settings
from ..models.associations import MediaLegacy, StoryLegacy
from ..models.media import Media, MediaUpload
from ..models.story import Story
from ..models.story_attachment import StoryAttachment
from ..schemas.media import UploadUrlRequest
from ..schemas.world import (
    WorldAttachmentList,
    WorldAttachmentWithMedia,
    WorldMediaUpload,
    WorldMediaUploadRequest,
    parse_attachment_range,
    world_media,
)
from .knowledge_read import KnowledgeAccess, readable_story_filters
from .media import generate_storage_path, get_file_extension, validate_upload_request
from .media_access import can_read_media

logger = logging.getLogger(__name__)

MEDIA_NOT_FOUND = "Media not found"


def recording_options() -> RecordingOptions:
    settings = get_settings()
    wording = Path(__file__).parents[1] / "config" / "recording_consent.yaml"
    return RecordingOptions(
        **yaml.safe_load(wording.read_text()),
        max_audio_seconds=settings.max_audio_seconds,
        max_audio_upload_bytes=settings.max_audio_upload_bytes,
        allowed_audio_types=settings.allowed_audio_types,
    )


async def create_world_upload(
    db: AsyncSession, access: KnowledgeAccess, data: WorldMediaUploadRequest
) -> WorldMediaUpload | MultipartUpload:
    """Create the pending media row for a World upload and issue its upload URL.

    The row is owned by the caller and records the route legacy as its upload
    origin; that is committed BEFORE the URL is issued, so a URL never exists
    for an upload whose origin was not stored. The origin grants no reads. The
    item joins this legacy's gallery only when ``data.gallery`` is true, and
    only becomes visible there once confirmed.
    """
    settings = get_settings()
    mime = normalize_content_type(data.content_type)
    audio = mime in settings.allowed_audio_types
    consent = None
    if audio:
        if data.gallery:
            raise HTTPException(422, "Recordings belong to stories.")
        if data.consent is None or data.consent.version != recording_options().version:
            raise HTTPException(422, "Please confirm before keeping this recording.")
        if data.size_bytes > settings.max_audio_upload_bytes:
            raise HTTPException(
                400,
                f"Recordings can be up to {settings.max_audio_upload_bytes / 1024**2:g} MB.",
            )
        consent = {
            **data.consent.model_dump(),
            "confirmed_by": str(access.user_id),
            "confirmed_at": datetime.now(UTC).isoformat(),
        }
    else:
        validate_upload_request(
            UploadUrlRequest(
                filename=data.filename,
                content_type=mime,
                size_bytes=data.size_bytes,
                legacies=None,
            )
        )

    media_id = uuid4()
    storage_path = generate_storage_path(
        access.user_id, media_id, get_file_extension(data.filename)
    )
    # Keep the reference until the commit: the identity map holds rows weakly.
    media = Media(
        id=media_id,
        owner_id=access.user_id,
        filename=data.filename,
        content_type=mime,
        consent=consent,
        size_bytes=data.size_bytes,
        storage_path=storage_path,
        upload_legacy_id=access.legacy_id,
    )
    db.add(media)
    await db.flush()
    if data.gallery:
        db.add(
            MediaLegacy(
                media_id=media_id,
                legacy_id=access.legacy_id,
                role="primary",
                position=0,
            )
        )
    if audio or data.size_bytes > 16 * 1024**2:
        storage = get_storage_adapter()
        size = max(8 * 1024**2, (data.size_bytes + 9999) // 10000)
        count = (data.size_bytes + size - 1) // size
        expiry = datetime.now(UTC) + timedelta(days=6)
        uid = await asyncio.to_thread(storage.create_multipart, storage_path, mime)
        try:
            db.add(
                MediaUpload(
                    media_id=media_id,
                    upload_id=uid,
                    part_size=size,
                    part_count=count,
                    declared_size=data.size_bytes,
                    expires_at=expiry,
                )
            )
            await db.commit()
        except Exception:
            await asyncio.to_thread(storage.abort_multipart, storage_path, uid)
            raise
        return MultipartUpload(
            mode="parts",
            media_id=media_id,
            part_size=size,
            part_count=count,
            expires_at=expiry,
        )
    await db.commit()

    upload_url = get_storage_adapter().generate_upload_url(storage_path, mime)
    logger.info(
        "media.upload_url_generated",
        extra={
            "media_id": str(media_id),
            "user_id": str(access.user_id),
            "legacy_id": str(access.legacy_id),
            "gallery": data.gallery,
            "surface": "world",
        },
    )
    return WorldMediaUpload(
        media_id=media_id,
        upload_url=upload_url,
        upload_headers={"Content-Type": mime},
        expires_at=datetime.now(UTC)
        + timedelta(seconds=get_settings().upload_url_expiry_seconds),
    )


async def in_legacy_gallery(db: AsyncSession, media_id: UUID, legacy_id: UUID) -> bool:
    """Whether the item is in this legacy's gallery."""
    return bool(
        await db.scalar(
            select(
                exists().where(
                    MediaLegacy.media_id == media_id, MediaLegacy.legacy_id == legacy_id
                )
            )
        )
    )


async def in_legacy_scope(
    db: AsyncSession, access: KnowledgeAccess, media: Media
) -> bool:
    """Whether the item belongs to this legacy's world for the caller.

    It is in the legacy's gallery, or its owner attached it to a story of this
    legacy that the caller may read there. Callers have already passed the
    media read rule; this keeps a legacy-scoped route from serving an item that
    belongs to no part of that legacy.
    """
    if await in_legacy_gallery(db, media.id, access.legacy_id):
        return True
    attached = (
        select(StoryAttachment.media_id)
        .join(Story, Story.id == StoryAttachment.story_id)
        .join(
            StoryLegacy,
            and_(
                StoryLegacy.story_id == Story.id,
                StoryLegacy.legacy_id == access.legacy_id,
            ),
        )
        .where(
            StoryAttachment.media_id == media.id,
            StoryAttachment.added_by == media.owner_id,
            *readable_story_filters(access),
        )
        .exists()
    )
    return bool(await db.scalar(select(attached)))


async def list_readable_attachments(
    db: AsyncSession, access: KnowledgeAccess, story: Story
) -> WorldAttachmentList:
    """The story's attachments the caller may read, in position order.

    An attachment whose media the caller may not read is left out entirely, so
    the viewer sees no trace of it.
    """
    rows = (
        (
            await db.execute(
                select(StoryAttachment)
                .where(StoryAttachment.story_id == story.id)
                .order_by(StoryAttachment.position, StoryAttachment.media_id)
            )
        )
        .scalars()
        .all()
    )
    media_by_id: dict[UUID, Media] = {}
    if rows:
        media_by_id = {
            m.id: m
            for m in (
                await db.execute(
                    select(Media).where(Media.id.in_([r.media_id for r in rows]))
                )
            )
            .scalars()
            .all()
        }
        gallery_ids = set(
            (
                await db.execute(
                    select(MediaLegacy.media_id).where(
                        MediaLegacy.legacy_id == access.legacy_id,
                        MediaLegacy.media_id.in_(list(media_by_id)),
                    )
                )
            )
            .scalars()
            .all()
        )
    else:
        gallery_ids = set()

    attachments: list[WorldAttachmentWithMedia] = []
    for row in rows:
        media = media_by_id.get(row.media_id)
        if media is None:
            continue
        allowed, _reason = await can_read_media(
            db, media, access.user_id, surface="world_attachments"
        )
        if not allowed:
            continue
        attachments.append(
            WorldAttachmentWithMedia(
                media=world_media(
                    media, access.legacy_id, in_gallery=media.id in gallery_ids
                ),
                role=row.role,  # type: ignore[arg-type]
                position=row.position,
                range=parse_attachment_range(row.range),
            )
        )
    return WorldAttachmentList(attachments=attachments)


async def require_story_in_legacy(
    db: AsyncSession, legacy_id: UUID, story_id: UUID
) -> None:
    """404 unless the story belongs to this legacy (before any read check)."""
    in_legacy = await db.scalar(
        select(StoryLegacy.story_id).where(
            and_(StoryLegacy.story_id == story_id, StoryLegacy.legacy_id == legacy_id)
        )
    )
    if in_legacy is None:
        raise HTTPException(status_code=404, detail="Story not found")
