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
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import and_, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.storage import get_storage_adapter
from ..config import get_settings
from ..models.associations import MediaLegacy, StoryLegacy
from ..models.derived_text import KIND_DESCRIPTION, DerivedText
from ..models.media import Media, MediaUpload
from ..models.story import Story
from ..models.story_attachment import StoryAttachment
from ..models.user import User
from ..schemas.media import UploadUrlRequest
from ..schemas.world import (
    WorldAttachmentList,
    WorldAttachmentWithMedia,
    WorldMediaDescriptionState,
    WorldMediaDetail,
    WorldMediaDetailsUpdate,
    WorldMediaSuggestions,
    WorldMediaUpload,
    WorldMediaUploadRequest,
    parse_attachment_range,
    world_media,
)
from .knowledge_read import KnowledgeAccess, readable_story_filters
from . import media as media_service
from .media import generate_storage_path, get_file_extension, validate_upload_request
from .media_access import (
    can_read_media,
    is_gallery_contributor,
    require_media_manage,
    require_media_read,
)
from .photos.queue import (
    PHOTO_DETAILS_KIND,
    photo_details_dedupe_key,
    queue_photo_details,
)
from ..jobs import JobRequeueError, requeue
from ..models.job import STATUS_FAILED, Job
from .photos.describe import (
    DESC_FAILED,
    DESC_READY,
    STATUS_NONE,
    description_status,
    request_description,
)
from .world_changes import note_change

logger = logging.getLogger(__name__)

MEDIA_NOT_FOUND = "Media not found"
DESCRIBE_FORBIDDEN = "Your role does not allow asking for a description"
NOT_DESCRIBABLE = "Only a prepared photo can be described"
NO_DESCRIPTION = "This photo has no description"
REMOVE_DESCRIPTION_FORBIDDEN = (
    "Only the member who asked for the description or the photo's owner can remove it"
)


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
    legacy that the caller may read there, or someone else attached it to such
    a story (photo-intake D7). The attacher is not checked: callers have
    already passed the media read rule, which counts only the owner's
    attachments, and this keeps a legacy-scoped route from serving an item
    that belongs to no part of that legacy.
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
                    media,
                    access.legacy_id,
                    in_gallery=media.id in gallery_ids,
                    viewer_id=access.user_id,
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


# --- One photo's details, suggestions and preparation (photo-intake D4, D5, D11)

PREPARATION_NOT_RETRYABLE = "This photo is not waiting for another try"
ONLY_UPLOADER_DISMISSES = "Only the uploader can dismiss a suggestion"


async def _in_legacy_view(
    db: AsyncSession, access: KnowledgeAccess, media: Media
) -> bool:
    """:func:`in_legacy_scope`, plus the uploader's own item in its origin legacy.

    A photo uploaded with ``gallery`` false is in no gallery and on no story
    yet, but its uploader started it here and may read and change it here.
    """
    if media.owner_id == access.user_id and media.upload_legacy_id == access.legacy_id:
        return True
    return await in_legacy_scope(db, access, media)


async def _load_in_scope(
    db: AsyncSession, access: KnowledgeAccess, media: Media
) -> None:
    if not await _in_legacy_view(db, access, media):
        raise HTTPException(status_code=404, detail=MEDIA_NOT_FOUND)


async def _details_job_status(db: AsyncSession, media_id: UUID) -> str | None:
    """Status of the image's ``photo.details`` job, or None when it has no row."""
    result = await db.execute(
        select(Job.status).where(
            Job.kind == PHOTO_DETAILS_KIND,
            Job.dedupe_key == photo_details_dedupe_key(media_id),
        )
    )
    return result.scalar_one_or_none()


async def _preparation_failed(db: AsyncSession, media: Media) -> bool:
    """A confirmed image still held back whose preparation has given up.

    That is a ``failed`` ``photo.details`` job. A held-back image with no job
    row at all (the row was pruned) is stuck the same way, so it counts too.
    """
    if media.confirmed_at is None or media.prepared_at is not None:
        return False
    status = await _details_job_status(db, media.id)
    return status is None or status == STATUS_FAILED


async def _media_detail(
    db: AsyncSession, access: KnowledgeAccess, media: Media
) -> WorldMediaDetail:
    """The media with the uploader-only fields filled for the uploader."""
    base = world_media(
        media,
        access.legacy_id,
        in_gallery=await in_legacy_gallery(db, media.id, access.legacy_id),
        viewer_id=access.user_id,
    )
    detail = WorldMediaDetail.model_validate(base.model_dump())
    await _fill_description(db, access, media, detail)
    if media.owner_id != access.user_id:
        # The uploader-only fields stay unset, so the route omits them.
        return detail
    detail.preparation_failed = await _preparation_failed(db, media)
    # Only a suggestion that exists is sent, so an absent key means none.
    offered: dict[str, date | str] = {}
    if media.suggested_taken_on is not None:
        offered["taken_on"] = media.suggested_taken_on
    if media.suggested_place is not None:
        offered["place"] = media.suggested_place
    if offered:
        detail.suggestions = WorldMediaSuggestions.model_validate(offered)
    return detail


async def _can_contribute_to_photo(
    db: AsyncSession, access: KnowledgeAccess, media: Media
) -> bool:
    """The owner, or an ``advocate`` or above in this legacy or a gallery legacy.

    The caller already reads the photo through this legacy. A member who is an
    ``admirer`` here but an ``advocate`` in another legacy whose gallery holds
    the photo may contribute to it there, so that counts too (photo-intake D6).
    """
    if media.owner_id == access.user_id or access.can_review:
        return True
    return await is_gallery_contributor(db, media.id, access.user_id)


def _describable(media: Media) -> bool:
    """A prepared photo: a confirmed, prepared image that is not a captured page.

    Captured pages are read, not described, and recordings are not images.
    """
    return (
        media.confirmed_at is not None
        and media.prepared_at is not None
        and media.content_type.startswith("image/")
        and not media.from_capture
    )


async def _description_requester(
    db: AsyncSession, media_id: UUID
) -> tuple[bool, UUID | None]:
    """(a description exists, who asked for it)."""
    row = (
        await db.execute(
            select(DerivedText.requested_by_user_id).where(
                DerivedText.media_id == media_id,
                DerivedText.kind == KIND_DESCRIPTION,
            )
        )
    ).first()
    return (row is not None, row[0] if row is not None else None)


async def _fill_description(
    db: AsyncSession,
    access: KnowledgeAccess,
    media: Media,
    detail: WorldMediaDetail,
) -> None:
    """Set ``description_status``, ``can_describe`` and ``can_remove_description``."""
    status = await description_status(db, media.id)
    detail.description_status = status  # type: ignore[assignment]
    detail.can_describe = (
        status in (STATUS_NONE, DESC_FAILED)
        and _describable(media)
        and await _can_contribute_to_photo(db, access, media)
    )
    can_remove = False
    if status == DESC_READY:
        _, requester = await _description_requester(db, media.id)
        can_remove = media.owner_id == access.user_id or requester == access.user_id
    detail.can_remove_description = can_remove


async def request_media_description(
    db: AsyncSession, access: KnowledgeAccess, media_id: UUID
) -> WorldMediaDescriptionState:
    """``requestMediaDescription``: ask for a photo's description.

    404 for a photo the caller may not read in this legacy; 403 for a caller
    who is not the owner or an ``advocate`` or above (an admirer included); 409
    for an item that is not a prepared photo (held back, a recording, a captured
    page). Otherwise ``request_description`` answers: the current state when one
    exists or is on its way, else one job is queued. Raises ``AIRateLimitError``
    when the caller is over the limit (the route answers 429).
    """
    media = await require_media_read(
        db, media_id, access.user_id, surface="world_describe"
    )
    await _load_in_scope(db, access, media)
    if not await _can_contribute_to_photo(db, access, media):
        raise HTTPException(status_code=403, detail=DESCRIBE_FORBIDDEN)
    if not _describable(media):
        raise HTTPException(status_code=409, detail=NOT_DESCRIBABLE)
    user = await db.get(User, access.user_id)
    if user is None:  # the caller was deleted mid-request
        raise HTTPException(status_code=404, detail=MEDIA_NOT_FOUND)
    status = await request_description(db, media, user, access.legacy_id)
    logger.info(
        "media.description_requested",
        extra={
            "media_id": str(media_id),
            "user_id": str(access.user_id),
            "status": status,
        },
    )
    return WorldMediaDescriptionState(description_status=status)  # type: ignore[arg-type]


async def remove_media_description(
    db: AsyncSession, access: KnowledgeAccess, media_id: UUID
) -> None:
    """``removeMediaDescription``: the requester or the photo's owner removes it.

    404 for a photo the caller may not read in this legacy, and for a photo with
    no description. 403 for any other reader. Runs under the media row lock, so
    it cannot cross a job writing the description.
    """
    media = await require_media_read(
        db, media_id, access.user_id, surface="world_describe_remove"
    )
    await _load_in_scope(db, access, media)
    await db.execute(select(Media.id).where(Media.id == media.id).with_for_update())
    exists_, requester = await _description_requester(db, media.id)
    if not exists_:
        await db.rollback()
        raise HTTPException(status_code=404, detail=NO_DESCRIPTION)
    if media.owner_id != access.user_id and requester != access.user_id:
        await db.rollback()
        raise HTTPException(status_code=403, detail=REMOVE_DESCRIPTION_FORBIDDEN)
    # Imported here: ``derived_text`` imports this module.
    from .derived_text import delete_derived_text

    await delete_derived_text(db, media.id, KIND_DESCRIPTION, user_id=access.user_id)


async def get_media_detail(
    db: AsyncSession, access: KnowledgeAccess, media_id: UUID
) -> WorldMediaDetail:
    """``getMedia``: 404 for anyone who may not read the item in this legacy."""
    media = await require_media_read(db, media_id, access.user_id, surface="world_get")
    await _load_in_scope(db, access, media)
    return await _media_detail(db, access, media)


async def update_media_details(
    db: AsyncSession,
    access: KnowledgeAccess,
    media_id: UUID,
    data: WorldMediaDetailsUpdate,
) -> WorldMediaDetail:
    """``updateMediaDetails``: edit under ``require_media_manage``; dismiss is owner only.

    Only the fields sent are written. A change to caption, date or location
    notes ``media.updated`` in each legacy that carries the item, unless the
    image is still held back (nobody else can see it, and ``photo.details``
    notes its creation). Dismissing clears the suggestion column for good;
    nothing in the knowledge layer is touched.
    """
    media = await require_media_manage(
        db, media_id, access.user_id, surface="world_details"
    )
    await _load_in_scope(db, access, media)
    if data.dismiss and media.owner_id != access.user_id:
        raise HTTPException(status_code=403, detail=ONLY_UPLOADER_DISMISSES)

    # Load the legacies before the write, so a change is seen by the tripwire.
    visible = media.confirmed_at is not None and media.prepared_at is not None
    legacy_ids = (
        await media_service._load_world_legacies(db, media.id) if visible else []
    )

    edits = data.model_dump(exclude_unset=True, exclude={"dismiss"})
    for name, value in edits.items():
        setattr(media, name, value)
    if "taken_on" in data.dismiss:
        media.suggested_taken_on = None
    if "place" in data.dismiss:
        media.suggested_place = None
    if edits:
        for legacy_id in sorted(set(legacy_ids), key=str):
            note_change(db, legacy_id, "media.updated", "media", media.id)
    await db.commit()
    await db.refresh(media)
    logger.info(
        "media.details_updated",
        extra={
            "media_id": str(media_id),
            "user_id": str(access.user_id),
            "fields": sorted(edits),
            "dismissed": list(data.dismiss),
        },
    )
    return await _media_detail(db, access, media)


async def retry_preparation(
    db: AsyncSession, access: KnowledgeAccess, media_id: UUID
) -> WorldMediaDetail:
    """``retryMediaPreparation``: run ``photo.details`` again for a failed photo.

    Uploader only. 409 unless the image is confirmed, still held back, and its
    job has failed (or has no row left, in which case one is queued). A job
    that is queued, running, waiting or already succeeded is not touched.
    """
    media = await require_media_read(
        db, media_id, access.user_id, surface="world_retry"
    )
    await _load_in_scope(db, access, media)
    if media.owner_id != access.user_id:
        raise HTTPException(status_code=403, detail="Only the uploader can do this")
    if not await _preparation_failed(db, media):
        raise HTTPException(status_code=409, detail=PREPARATION_NOT_RETRYABLE)
    job = (
        await db.execute(
            select(Job).where(
                Job.kind == PHOTO_DETAILS_KIND,
                Job.dedupe_key == photo_details_dedupe_key(media.id),
            )
        )
    ).scalar_one_or_none()
    try:
        if job is None:
            await queue_photo_details(db, media)
        else:
            await requeue(db, job)
    except JobRequeueError:
        await db.rollback()
        raise HTTPException(status_code=409, detail=PREPARATION_NOT_RETRYABLE) from None
    await db.commit()
    await db.refresh(media)
    logger.info(
        "media.preparation_retried",
        extra={"media_id": str(media_id), "user_id": str(access.user_id)},
    )
    return await _media_detail(db, access, media)
