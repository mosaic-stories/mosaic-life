# services/core-api/app/services/media.py
"""Service layer for media operations."""

import logging
from collections.abc import Collection, Iterable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..adapters.storage import get_storage_adapter
from ..config import get_settings
from ..models.associations import MediaLegacy, MediaPerson, MediaTag, StoryLegacy
from ..models.capture import CaptureMedia
from ..models.derived_text import DerivedText
from ..models.legacy import Legacy, LegacyMember
from ..models.media import Media, MediaUpload
from ..models.person import Person
from ..models.story_attachment import StoryAttachment
from ..models.tag import Tag
from ..observability.metrics import MEDIA_CONFIRM_REJECTED
from ..schemas.associations import LegacyAssociationResponse
from ..schemas.media import (
    AddMediaLegacyAssociationRequest,
    MediaConfirmResponse,
    MediaDetail,
    MediaPersonCreate,
    MediaPersonResponse,
    MediaSummary,
    MediaUpdate,
    UploadUrlRequest,
    UploadUrlResponse,
)
from ..schemas.tag import TagResponse
from .media_access import (
    prepared_or_owned_by,
    require_media_manage,
    require_media_owner,
    require_media_read,
)
from .capture_rules import ensure_artwork_allowed, ensure_gallery_allowed
from .legacy import ROLE_LEVELS
from .media_storage_cleanup import attempt_storage_cleanup, enqueue_storage_cleanup
from .photos.queue import is_image, queue_photo_details
from .story_access import ACTIVE_ROLES
from .subject_discovery import legacy_known_to
from .teller import remove_unused_person, visible_people
from .world_changes import note_change

logger = logging.getLogger(__name__)

LEGACY_ADMIN_ROLES = ("creator", "admin")

# Roles that may upload through the World API (``advocate`` and above), the
# same rule as ``KnowledgeAccess.can_review``.
WORLD_UPLOAD_ROLES = tuple(
    role for role, level in ROLE_LEVELS.items() if level >= ROLE_LEVELS["advocate"]
)

# Session.info key for the rows _load_world_legacies keeps alive.
_WORLD_ROWS = "media.world_rows"


async def _member_legacy_ids(
    db: AsyncSession,
    user_id: UUID,
    legacy_ids: Collection[UUID],
    roles: Collection[str] = ACTIVE_ROLES,
) -> set[UUID]:
    """Return which of ``legacy_ids`` the user is a member of with one of ``roles``.

    Legacy-level checks only (uploading into, listing or administering a
    legacy's gallery). Whether a user may read or change a media item is
    decided in ``media_access``. Returns a set, so any number of matching
    memberships is safe.
    """
    if not legacy_ids:
        return set()
    result = await db.execute(
        select(LegacyMember.legacy_id).where(
            LegacyMember.user_id == user_id,
            LegacyMember.legacy_id.in_(list(legacy_ids)),
            LegacyMember.role.in_(list(roles)),
        )
    )
    return set(result.scalars().all())


async def _load_world_legacies(db: AsyncSession, media_id: UUID) -> list[UUID]:
    """The legacies whose World view carries a media item (story-attachments D6).

    These are its gallery legacies plus the legacies of the stories it is
    attached to. Call it BEFORE changing or deleting the item: the rows are
    loaded as entities, so the test tripwire (which reads only what the session
    holds) sees them, and a delete still finds them.
    """
    gallery = (
        (await db.execute(select(MediaLegacy).where(MediaLegacy.media_id == media_id)))
        .scalars()
        .all()
    )
    attachments = (
        (
            await db.execute(
                select(StoryAttachment).where(StoryAttachment.media_id == media_id)
            )
        )
        .scalars()
        .all()
    )
    story_ids = {row.story_id for row in attachments}
    story_legacies = (
        (
            await db.execute(
                select(StoryLegacy).where(StoryLegacy.story_id.in_(story_ids))
            )
        )
        .scalars()
        .all()
        if story_ids
        else []
    )
    # The identity map holds rows weakly. Keep these alive until the commit, so
    # the test tripwire (which reads only what the session holds) can resolve
    # the item's legacies.
    db.info[_WORLD_ROWS] = [*gallery, *attachments, *story_legacies]
    return sorted(
        {row.legacy_id for row in gallery} | {row.legacy_id for row in story_legacies},
        key=str,
    )


async def world_legacies_by_media(
    db: AsyncSession, media_ids: Collection[UUID]
) -> dict[UUID, set[UUID]]:
    """:func:`_load_world_legacies` for many items at once, for bulk deletes.

    Maps each item to its gallery legacies plus the legacies of the stories it
    is attached to; items in none are absent. Reads columns only, in two
    queries per chunk: a bulk path bypasses the test tripwire and is tested
    directly instead.
    """
    ids = sorted(set(media_ids), key=str)
    found: dict[UUID, set[UUID]] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        gallery = await db.execute(
            select(MediaLegacy.media_id, MediaLegacy.legacy_id).where(
                MediaLegacy.media_id.in_(chunk)
            )
        )
        attached = await db.execute(
            select(StoryAttachment.media_id, StoryLegacy.legacy_id)
            .join(StoryLegacy, StoryLegacy.story_id == StoryAttachment.story_id)
            .where(StoryAttachment.media_id.in_(chunk))
        )
        for media_id, legacy_id in [*gallery.all(), *attached.all()]:
            found.setdefault(media_id, set()).add(legacy_id)
    return found


async def _visible_world_legacies(db: AsyncSession, media: Media) -> list[UUID]:
    """:func:`_load_world_legacies` for a confirmed item, nothing for a pending one.

    An unconfirmed upload is visible to nobody but its owner, so a change to it
    is not a change to any legacy's view.
    """
    if media.confirmed_at is None:
        return []
    return await _load_world_legacies(db, media.id)


def _note_media(
    db: AsyncSession, kind: str, media_id: UUID, legacy_ids: Collection[UUID]
) -> None:
    """Note ``media.created``, ``media.updated`` or ``media.removed`` in each legacy."""
    for legacy_id in sorted(set(legacy_ids), key=str):
        note_change(db, legacy_id, kind, "media", media_id)


def get_file_extension(filename: str) -> str:
    """Extract file extension from filename."""
    return Path(filename).suffix.lower()


def generate_storage_path(user_id: UUID, media_id: UUID, ext: str) -> str:
    """Generate user-scoped storage path.

    Args:
        user_id: User ID who owns the media
        media_id: Media ID
        ext: File extension (including dot)

    Returns:
        Storage path in format: users/{user_id}/{media_id}{ext}
    """
    return f"users/{user_id}/{media_id}{ext}"


async def _known_legacy_names(
    db: AsyncSession, legacy_ids: Iterable[UUID], viewer_id: UUID | None
) -> dict[UUID, str]:
    """Names of the legacies among ``legacy_ids`` that the viewer may know.

    One query. ``legacy_known_to``: a public legacy, or one the viewer is an
    active member of; public only when anonymous. A gallery legacy missing from
    the result is left out of the item's ``legacies`` (id and name), so reading
    a photo never tells a viewer which private galleries also hold it. This
    changes only what is listed, never who may read the item (``media_access``).
    A legacy whose gallery the viewer lists is one they are a member of, and so
    always known.
    """
    ids = list(dict.fromkeys(legacy_ids))
    if not ids:
        return {}

    result = await db.execute(
        select(Legacy.id, Legacy.name).where(
            Legacy.id.in_(ids), legacy_known_to(viewer_id)
        )
    )
    return {row[0]: row[1] for row in result.all()}


def _legacy_entries(
    media: Media, names: dict[UUID, str]
) -> list[LegacyAssociationResponse]:
    """The item's gallery associations with legacies in ``names``, by position."""
    return [
        LegacyAssociationResponse(
            legacy_id=assoc.legacy_id,
            legacy_name=names[assoc.legacy_id],
            role=assoc.role,
            position=assoc.position,
        )
        for assoc in sorted(media.legacy_associations, key=lambda a: a.position)
        if assoc.legacy_id in names
    ]


def validate_upload_request(data: UploadUrlRequest) -> None:
    """Validate upload request parameters."""
    settings = get_settings()

    # Check file size
    if data.size_bytes > settings.max_upload_size_bytes:
        max_mb = settings.max_upload_size_bytes / (1024 * 1024)
        raise HTTPException(
            status_code=400,
            detail=f"File size exceeds maximum of {max_mb:.0f} MB",
        )

    # Check content type
    if data.content_type not in settings.allowed_content_types:
        raise HTTPException(
            status_code=400,
            detail=f"Content type '{data.content_type}' not allowed. "
            f"Allowed: {', '.join(settings.allowed_content_types)}",
        )


async def request_upload_url(
    db: AsyncSession,
    user_id: UUID,
    data: UploadUrlRequest,
) -> UploadUrlResponse:
    """Generate presigned upload URL and create pending media record.

    Media is now owned by users and can be associated with multiple legacies.
    If legacies are provided, the user must be a non-pending member of each,
    because a gallery association shares the item with that legacy's members.

    Args:
        db: Database session
        user_id: User requesting upload
        data: Upload request data with optional legacy associations

    Returns:
        Upload URL and media metadata

    Raises:
        HTTPException: 403 if user is not a member of every provided legacy
    """
    if data.legacies:
        legacy_ids = {leg.legacy_id for leg in data.legacies}
        missing = legacy_ids - await _member_legacy_ids(db, user_id, legacy_ids)
        if missing:
            logger.warning(
                "media.upload_denied",
                extra={
                    "user_id": str(user_id),
                    "legacy_ids": [str(lid) for lid in sorted(missing, key=str)],
                },
            )
            raise HTTPException(
                status_code=403,
                detail="Must be a member of each legacy to upload media to it",
            )

    # Validate request
    validate_upload_request(data)

    # Generate storage path
    media_id = uuid4()
    ext = get_file_extension(data.filename)
    storage_path = generate_storage_path(user_id, media_id, ext)

    # Create media record (user-owned)
    media = Media(
        id=media_id,
        owner_id=user_id,
        filename=data.filename,
        content_type=data.content_type,
        size_bytes=data.size_bytes,
        storage_path=storage_path,
    )
    db.add(media)
    await db.flush()  # Get media.id without committing

    # Create legacy associations if provided
    if data.legacies:
        for leg_data in data.legacies:
            association = MediaLegacy(
                media_id=media_id,
                legacy_id=leg_data.legacy_id,
                role=leg_data.role,
                position=leg_data.position,
            )
            db.add(association)

    await db.commit()

    # Generate upload URL
    storage = get_storage_adapter()
    upload_url = storage.generate_upload_url(storage_path, data.content_type)

    logger.info(
        "media.upload_url_generated",
        extra={
            "media_id": str(media_id),
            "user_id": str(user_id),
            "media_filename": data.filename,
            "legacy_count": len(data.legacies) if data.legacies else 0,
        },
    )

    return UploadUrlResponse(
        upload_url=upload_url,
        media_id=media_id,
        storage_path=storage_path,
    )


async def confirm_upload(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
) -> MediaConfirmResponse:
    """Confirm upload completed and verify file exists.

    Args:
        db: Database session
        user_id: User confirming upload
        media_id: Media ID to confirm

    Returns:
        Confirmed media metadata

    Raises:
        HTTPException: 404 if not found or not readable, 403 if a reader
            who is not the owner
    """
    media = await require_media_owner(
        db, media_id, user_id, surface="confirm", detail="Not authorized"
    )

    if media.consent is not None or (await db.get(MediaUpload, media.id)) is not None:
        raise HTTPException(400, "Please finish uploading the parts first.")

    # A World upload is private to its origin (story-attachments D5): only its
    # uploader, still an advocate or above in the originating legacy, confirms.
    # No origin (older upload, or the legacy was deleted) keeps the owner path.
    if media.upload_legacy_id is not None and media.upload_legacy_id not in (
        await _member_legacy_ids(
            db, user_id, (media.upload_legacy_id,), WORLD_UPLOAD_ROLES
        )
    ):
        raise HTTPException(status_code=404, detail="Media not found")

    # Verify file exists in storage
    storage = get_storage_adapter()
    if not storage.file_exists(media.storage_path):
        MEDIA_CONFIRM_REJECTED.labels(reason="missing").inc()
        raise HTTPException(
            status_code=400,
            detail="File not found in storage. Upload may have failed.",
        )

    # Verify the actual uploaded object size against the configured maximum and
    # the size declared at presign time. The declared size_bytes on the record
    # was supplied before the file was ever uploaded, so it is a claim to check,
    # not a fact. A rejected object is removed from storage.
    settings = get_settings()
    actual_size = storage.get_file_size(media.storage_path)
    reason: str | None = None
    if actual_size is None:
        reason = "missing"
        detail = "Uploaded file could not be verified in storage."
    elif actual_size > settings.max_upload_size_bytes:
        reason = "oversize"
        max_mb = settings.max_upload_size_bytes / (1024 * 1024)
        detail = f"Uploaded file exceeds maximum of {max_mb:.0f} MB"
    elif actual_size != media.size_bytes:
        reason = "size_mismatch"
        detail = "Uploaded file size does not match the declared size."
    if reason is not None:
        storage.delete_file(media.storage_path)
        MEDIA_CONFIRM_REJECTED.labels(reason=reason).inc()
        logger.warning(
            "media.upload_size_mismatch",
            extra={
                "media_id": str(media_id),
                "reason": reason,
                "declared_size": media.size_bytes,
                "actual_size": actual_size,
            },
        )
        raise HTTPException(status_code=400, detail=detail)
    assert actual_size is not None

    # Persist the storage-verified size rather than the client-declared value.
    media.size_bytes = actual_size
    # Lists and non-owner reads require confirmation (media-upload-integrity).
    # Keep the first confirmation time if the owner confirms again.
    if media.confirmed_at is None:
        now = datetime.now(UTC)
        if is_image(media.content_type):
            # An image stays with its owner until photo.details has read it and
            # removed its location; that job sets prepared_at and notes
            # media.created (photo-intake D4, D5). Clearing prepared_at also
            # holds back an upload requested before the column was backfilled.
            media.confirmed_at = now
            media.prepared_at = None
            await queue_photo_details(db, media)
        else:
            # Nothing to clean: visible to its gallery legacies from now.
            legacy_ids = await _load_world_legacies(db, media.id)
            media.confirmed_at = now
            media.prepared_at = now
            _note_media(db, "media.created", media.id, legacy_ids)
    await db.commit()
    await db.refresh(media)

    logger.info(
        "media.upload_confirmed",
        extra={
            "media_id": str(media_id),
            "user_id": str(user_id),
        },
    )

    return MediaConfirmResponse(
        id=media.id,
        filename=media.filename,
        content_type=media.content_type,
        size_bytes=media.size_bytes,
        created_at=media.created_at,
    )


def _is_preparing_for(media: Media, user_id: UUID) -> bool:
    """True for the owner's own confirmed image still held back (D4).

    Everyone else never sees an unprepared image, so for them it is false.
    """
    return (
        media.owner_id == user_id
        and media.confirmed_at is not None
        and media.prepared_at is None
    )


async def list_user_media(
    db: AsyncSession,
    user_id: UUID,
) -> list[MediaSummary]:
    """List the confirmed media the current user owns, across all legacies.

    An upload the owner never confirmed is not listed (media-upload-integrity).
    """
    result = await db.execute(
        select(Media)
        .options(
            selectinload(Media.owner),
            selectinload(Media.legacy_associations),
        )
        .where(Media.owner_id == user_id, Media.confirmed_at.is_not(None))
        .order_by(Media.created_at.desc())
    )
    media_list = result.scalars().unique().all()

    # Names of the gallery legacies the owner may still know (one query).
    legacy_names = await _known_legacy_names(
        db,
        (a.legacy_id for m in media_list for a in m.legacy_associations),
        user_id,
    )

    storage = get_storage_adapter()

    # Bulk fetch tags and people for all media
    media_ids = [m.id for m in media_list]

    tag_result = (
        await db.execute(
            select(MediaTag.media_id, Tag.id, Tag.name)
            .join(Tag, MediaTag.tag_id == Tag.id)
            .where(MediaTag.media_id.in_(media_ids))
        )
        if media_ids
        else None
    )
    tags_by_media: dict[UUID, list[TagResponse]] = {}
    if tag_result:
        for row in tag_result.all():
            tags_by_media.setdefault(row[0], []).append(
                TagResponse(id=row[1], name=row[2])
            )

    people_result = (
        await db.execute(
            select(
                MediaPerson.media_id,
                MediaPerson.person_id,
                Person.canonical_name,
                MediaPerson.role,
            )
            .join(Person, MediaPerson.person_id == Person.id)
            .where(MediaPerson.media_id.in_(media_ids))
        )
        if media_ids
        else None
    )
    people_by_media: dict[UUID, list[MediaPersonResponse]] = {}
    if people_result:
        for p_media_id, p_person_id, p_name, p_role in people_result.all():
            people_by_media.setdefault(p_media_id, []).append(
                MediaPersonResponse(
                    person_id=p_person_id, person_name=p_name, role=p_role
                )
            )

    return [
        MediaSummary(
            id=m.id,
            filename=m.filename,
            content_type=m.content_type,
            size_bytes=m.size_bytes,
            download_url=storage.generate_download_url(m.storage_path),
            uploaded_by=m.owner_id,
            uploader_name=m.owner.name,
            uploader_username=m.owner.username,
            uploader_avatar_url=m.owner.avatar_url,
            legacies=_legacy_entries(m, legacy_names),
            created_at=m.created_at,
            favorite_count=m.favorite_count or 0,
            caption=m.caption,
            date_taken=m.date_taken,
            location=m.location,
            era=m.era,
            tags=tags_by_media.get(m.id, []),
            people=people_by_media.get(m.id, []),
            preparing=_is_preparing_for(m, user_id),
        )
        for m in media_list
    ]


async def list_legacy_media(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
) -> list[MediaSummary]:
    """List the confirmed media in a legacy's gallery.

    The caller must be a non-pending member of the legacy. Every item in the
    gallery is then readable by the gallery rule in ``media_access``, so the
    list and the detail route agree. Unconfirmed uploads are not listed, nor
    another member's image that is not yet prepared (photo-intake D4).

    Args:
        db: Database session
        user_id: User requesting media list
        legacy_id: Legacy ID to filter by

    Returns:
        List of media in the legacy's gallery

    Raises:
        HTTPException: 403 if the caller is not a member of the legacy
    """
    if legacy_id not in await _member_legacy_ids(db, user_id, (legacy_id,)):
        raise HTTPException(
            status_code=403,
            detail="Must be a member of the legacy to view media",
        )

    result = await db.execute(
        select(Media)
        .options(
            selectinload(Media.owner),
            selectinload(Media.legacy_associations),
        )
        .join(MediaLegacy, Media.id == MediaLegacy.media_id)
        .where(
            MediaLegacy.legacy_id == legacy_id,
            Media.confirmed_at.is_not(None),
            prepared_or_owned_by(user_id),
        )
        .order_by(Media.created_at.desc())
    )
    media_list = result.scalars().unique().all()

    # Names of the gallery legacies the viewer may know (one query). The
    # listed legacy is always among them: the caller is its member.
    legacy_names = await _known_legacy_names(
        db,
        (a.legacy_id for m in media_list for a in m.legacy_associations),
        user_id,
    )

    storage = get_storage_adapter()

    # Bulk fetch tags and people for all media
    media_ids = [m.id for m in media_list]

    tag_result = await db.execute(
        select(MediaTag.media_id, Tag.id, Tag.name)
        .join(Tag, MediaTag.tag_id == Tag.id)
        .where(MediaTag.media_id.in_(media_ids))
    )
    tags_by_media: dict[UUID, list[TagResponse]] = {}
    for row in tag_result.all():
        tags_by_media.setdefault(row[0], []).append(TagResponse(id=row[1], name=row[2]))

    people_result = await db.execute(
        select(
            MediaPerson.media_id,
            MediaPerson.person_id,
            Person.canonical_name,
            MediaPerson.role,
        )
        .join(Person, MediaPerson.person_id == Person.id)
        .where(MediaPerson.media_id.in_(media_ids))
    )
    people_by_media: dict[UUID, list[MediaPersonResponse]] = {}
    for p_media_id, p_person_id, p_name, p_role in people_result.all():
        people_by_media.setdefault(p_media_id, []).append(
            MediaPersonResponse(person_id=p_person_id, person_name=p_name, role=p_role)
        )

    return [
        MediaSummary(
            id=m.id,
            filename=m.filename,
            content_type=m.content_type,
            size_bytes=m.size_bytes,
            download_url=storage.generate_download_url(m.storage_path),
            uploaded_by=m.owner_id,
            uploader_name=m.owner.name,
            uploader_username=m.owner.username,
            uploader_avatar_url=m.owner.avatar_url,
            legacies=_legacy_entries(m, legacy_names),
            created_at=m.created_at,
            favorite_count=m.favorite_count or 0,
            caption=m.caption,
            date_taken=m.date_taken,
            location=m.location,
            era=m.era,
            tags=tags_by_media.get(m.id, []),
            people=people_by_media.get(m.id, []),
            preparing=_is_preparing_for(m, user_id),
        )
        for m in media_list
    ]


async def get_media_detail(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
) -> MediaDetail:
    """Get single media item with download URL.

    Access follows ``media_access.require_media_read``.

    Args:
        db: Database session
        user_id: User requesting media
        media_id: Media ID

    Returns:
        Media details with download URL

    Raises:
        HTTPException: 404 if missing or not readable by the user
    """
    media = await require_media_read(db, media_id, user_id, surface="detail")
    return await _build_media_detail(db, media, user_id)


async def get_media_content_url(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
) -> str:
    """Return a fresh signed URL for a media item's file.

    Raises:
        HTTPException: 404 if missing or not readable by the user
    """
    media = await require_media_read(db, media_id, user_id, surface="content")
    return get_storage_adapter().generate_download_url(media.storage_path)


async def delete_media(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
) -> dict[str, str]:
    """Delete media file and record.

    Only the owner can delete their media.

    Args:
        db: Database session
        user_id: User requesting deletion
        media_id: Media ID to delete

    Returns:
        Dict with filename of the deleted media

    Raises:
        HTTPException: 404 if not found or not readable, 403 if a reader who
            is not the owner
    """
    media = await require_media_owner(
        db,
        media_id,
        user_id,
        surface="delete",
        detail="Only the owner can delete media",
    )

    media_filename = media.filename
    storage_path = media.storage_path

    # Resolve the legacies and tagged people before the rows go: the cascade
    # removes them.
    legacy_ids = await _visible_world_legacies(db, media)
    tagged_person_ids = (
        (
            await db.execute(
                select(MediaPerson.person_id).where(MediaPerson.media_id == media_id)
            )
        )
        .scalars()
        .all()
    )

    # Delete record (cascade will handle associations). The file's cleanup is
    # recorded in the same transaction and attempted after commit, so a storage
    # failure leaves it pending for retry instead of failing the delete (D8).
    await enqueue_storage_cleanup(db, [storage_path])
    # Its derived text leaves with it, and any capture loses the page
    # (page-to-story D5, D7). Explicit, so SQLite matches PostgreSQL's cascade.
    await db.execute(delete(DerivedText).where(DerivedText.media_id == media_id))
    await db.execute(delete(CaptureMedia).where(CaptureMedia.media_id == media_id))
    await db.delete(media)
    _note_media(db, "media.removed", media_id, legacy_ids)
    # Each tag may have been its person's last use (design D6).
    for person_id in sorted(set(tagged_person_ids), key=str):
        await remove_unused_person(db, person_id)
    await db.commit()

    logger.info(
        "media.deleted",
        extra={
            "media_id": str(media_id),
            "user_id": str(user_id),
        },
    )

    await attempt_storage_cleanup(db, get_storage_adapter, [storage_path])

    return {"filename": media_filename}


async def _require_legacy_admin(
    db: AsyncSession, user_id: UUID, legacy_id: UUID, action: str
) -> None:
    """Require the user to be creator or admin of the legacy (artwork, D3)."""
    if legacy_id not in await _member_legacy_ids(
        db, user_id, (legacy_id,), LEGACY_ADMIN_ROLES
    ):
        raise HTTPException(
            status_code=403,
            detail=f"Must be creator or admin to {action}",
        )


async def _require_in_gallery(
    db: AsyncSession, media_id: UUID, legacy_id: UUID
) -> None:
    """Require a confirmed media item to be in the legacy's gallery.

    Legacy artwork must come from that legacy's gallery (design D3). This is a
    property of the legacy, not a read decision: the caller has already been
    checked as the legacy's creator or admin, and every gallery member may read
    a gallery item.
    """
    in_gallery = (
        await db.execute(
            select(
                exists().where(
                    MediaLegacy.media_id == media_id,
                    MediaLegacy.legacy_id == legacy_id,
                    Media.id == MediaLegacy.media_id,
                    Media.confirmed_at.is_not(None),
                )
            )
        )
    ).scalar()
    if not in_gallery:
        raise HTTPException(
            status_code=404,
            detail="Media not found in this legacy",
        )


async def _load_legacy(db: AsyncSession, legacy_id: UUID) -> Legacy:
    legacy = (
        await db.execute(select(Legacy).where(Legacy.id == legacy_id))
    ).scalar_one_or_none()
    if legacy is None:
        raise HTTPException(status_code=404, detail="Legacy not found")
    return legacy


async def set_profile_image(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
    media_id: UUID,
) -> None:
    """Set legacy profile image from existing media.

    The user must be creator or admin of the legacy, and the media must be a
    confirmed item in its gallery.

    Raises:
        HTTPException: 403 if not creator or admin, 404 if the media is not
            in this legacy's gallery, 422 if it is a capture source (artwork
            on a public legacy is served to anyone)
    """
    await _require_legacy_admin(db, user_id, legacy_id, "set profile image")
    await _require_in_gallery(db, media_id, legacy_id)
    await ensure_artwork_allowed(db, media_id)

    legacy = await _load_legacy(db, legacy_id)
    legacy.profile_image_id = media_id

    await db.commit()

    logger.info(
        "legacy.profile_image_set",
        extra={
            "legacy_id": str(legacy_id),
            "media_id": str(media_id),
            "user_id": str(user_id),
        },
    )


async def set_background_image(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
    media_id: UUID,
) -> None:
    """Set legacy background image from existing media.

    The user must be creator or admin of the legacy, and the media must be a
    confirmed item in its gallery.

    Raises:
        HTTPException: 403 if not creator or admin, 404 if the media is not
            in this legacy's gallery, 422 if it is a capture source (artwork
            on a public legacy is served to anyone)
    """
    await _require_legacy_admin(db, user_id, legacy_id, "set background image")
    await _require_in_gallery(db, media_id, legacy_id)
    await ensure_artwork_allowed(db, media_id)

    legacy = await _load_legacy(db, legacy_id)
    legacy.background_image_id = media_id

    await db.commit()

    logger.info(
        "legacy.background_image_set",
        extra={
            "legacy_id": str(legacy_id),
            "media_id": str(media_id),
            "user_id": str(user_id),
        },
    )


async def clear_profile_image(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
) -> None:
    """Clear the legacy profile image."""
    await _require_legacy_admin(db, user_id, legacy_id, "clear profile image")

    legacy = await _load_legacy(db, legacy_id)
    legacy.profile_image_id = None
    await db.commit()

    logger.info(
        "legacy.profile_image_cleared",
        extra={
            "legacy_id": str(legacy_id),
            "user_id": str(user_id),
        },
    )


async def clear_background_image(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
) -> None:
    """Clear the legacy background image."""
    await _require_legacy_admin(db, user_id, legacy_id, "clear background image")

    legacy = await _load_legacy(db, legacy_id)
    legacy.background_image_id = None
    await db.commit()

    logger.info(
        "legacy.background_image_cleared",
        extra={
            "legacy_id": str(legacy_id),
            "user_id": str(user_id),
        },
    )


async def add_media_legacy_association(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
    data: AddMediaLegacyAssociationRequest,
) -> MediaDetail:
    """Add an item the user owns to a legacy's gallery.

    Owner only, and the owner must be a non-pending member of the legacy.

    Raises:
        HTTPException: 404 if not readable, 403 if not the owner or not a
            member of the legacy, 422 if it is a capture source (a gallery
            shares it outside the capture's named-legacy sharing flow)
    """
    media = await require_media_owner(
        db,
        media_id,
        user_id,
        surface="legacy_association",
        detail="Only the owner can associate media with a legacy",
    )

    if data.legacy_id not in await _member_legacy_ids(db, user_id, (data.legacy_id,)):
        raise HTTPException(
            status_code=403,
            detail="Must be a legacy member to associate media",
        )
    await ensure_gallery_allowed(db, media_id)

    existing_assoc = next(
        (
            assoc
            for assoc in media.legacy_associations
            if assoc.legacy_id == data.legacy_id
        ),
        None,
    )
    # A pending upload shares nothing yet; its confirmation notes the item.
    visible = media.confirmed_at is not None
    if existing_assoc:
        existing_assoc.role = data.role
        existing_assoc.position = data.position
        if visible:
            _note_media(db, "media.updated", media_id, [data.legacy_id])
    else:
        db.add(
            MediaLegacy(
                media_id=media_id,
                legacy_id=data.legacy_id,
                role=data.role,
                position=data.position,
            )
        )
        # The item appears in this legacy's view.
        if visible:
            _note_media(db, "media.created", media_id, [data.legacy_id])

    await db.commit()

    logger.info(
        "media.legacy_association_added",
        extra={
            "media_id": str(media_id),
            "legacy_id": str(data.legacy_id),
            "user_id": str(user_id),
        },
    )

    await db.refresh(media, attribute_names=["legacy_associations"])
    await db.refresh(media, attribute_names=["owner"])
    return await _build_media_detail(db, media, user_id)


async def _require_legacy_membership(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
) -> None:
    """Require a non-pending membership of the legacy, for its legacy-scoped tags."""
    if legacy_id not in await _member_legacy_ids(db, user_id, (legacy_id,)):
        raise HTTPException(
            status_code=403,
            detail="Must be a member of the legacy to manage tags",
        )


async def _build_media_detail(
    db: AsyncSession,
    media: Media,
    viewer_id: UUID,
) -> MediaDetail:
    """Build a full MediaDetail response from a loaded Media ORM object.

    Args:
        db: Database session
        media: Media ORM object (legacy_associations must already be loaded)
        viewer_id: The reader; only gallery legacies they may know are listed

    Returns:
        MediaDetail with tags, people, and download URL populated
    """
    legacy_names = await _known_legacy_names(
        db, (assoc.legacy_id for assoc in media.legacy_associations), viewer_id
    )

    # Bulk fetch tags for this media
    tag_result = await db.execute(
        select(MediaTag.media_id, Tag.id, Tag.name)
        .join(Tag, MediaTag.tag_id == Tag.id)
        .where(MediaTag.media_id == media.id)
    )
    tags = [TagResponse(id=row[1], name=row[2]) for row in tag_result.all()]

    # Bulk fetch people for this media
    people_result = await db.execute(
        select(
            MediaPerson.media_id,
            MediaPerson.person_id,
            Person.canonical_name,
            MediaPerson.role,
        )
        .join(Person, MediaPerson.person_id == Person.id)
        .where(MediaPerson.media_id == media.id)
    )
    people = [
        MediaPersonResponse(person_id=row[1], person_name=row[2], role=row[3])
        for row in people_result.all()
    ]

    storage = get_storage_adapter()

    return MediaDetail(
        id=media.id,
        filename=media.filename,
        content_type=media.content_type,
        size_bytes=media.size_bytes,
        storage_path=media.storage_path,
        download_url=storage.generate_download_url(media.storage_path),
        uploaded_by=media.owner_id,
        uploader_name=media.owner.name,
        uploader_username=media.owner.username,
        uploader_avatar_url=media.owner.avatar_url,
        legacies=_legacy_entries(media, legacy_names),
        created_at=media.created_at,
        favorite_count=media.favorite_count or 0,
        caption=media.caption,
        date_taken=media.date_taken,
        location=media.location,
        era=media.era,
        tags=tags,
        people=people,
    )


async def update_media(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
    data: MediaUpdate,
) -> MediaDetail:
    """Update media metadata fields.

    Access follows ``media_access.require_media_manage``: the owner or a
    non-pending gallery member. A reader through a story may not change it.

    Args:
        db: Database session
        user_id: User requesting update
        media_id: Media ID to update
        data: Fields to update (only set fields are applied)

    Returns:
        Updated MediaDetail

    Raises:
        HTTPException: 404 if not readable, 403 if readable but not changeable
    """
    media = await require_media_manage(db, media_id, user_id, surface="update")
    legacy_ids = await _visible_world_legacies(db, media)

    # Apply only the fields that were explicitly set
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(media, field, value)
    _note_media(db, "media.updated", media_id, legacy_ids)

    await db.commit()
    await db.refresh(media)
    # Relationships are expired by the commit; reload them for the response.
    await db.refresh(media, attribute_names=["owner", "legacy_associations"])

    logger.info(
        "media.updated",
        extra={
            "media_id": str(media_id),
            "user_id": str(user_id),
        },
    )

    return await _build_media_detail(db, media, user_id)


async def list_media_people(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
) -> list[MediaPersonResponse]:
    """List all people tagged in a media item.

    Args:
        db: Database session
        user_id: User requesting people list
        media_id: Media ID

    Returns:
        List of people tagged in the media

    Raises:
        HTTPException: 404 if missing or not readable by the user
    """
    await require_media_read(db, media_id, user_id, surface="people")

    result = await db.execute(
        select(MediaPerson.person_id, Person.canonical_name, MediaPerson.role)
        .join(Person, MediaPerson.person_id == Person.id)
        .where(MediaPerson.media_id == media_id)
    )
    return [
        MediaPersonResponse(person_id=row[0], person_name=row[1], role=row[2])
        for row in result.all()
    ]


async def _can_see_person(
    db: AsyncSession, user_id: UUID, media_id: UUID, person_id: UUID
) -> bool:
    """Whether ``user_id`` may name ``person_id`` when tagging ``media_id``.

    True for anyone ``teller.visible_people`` shows the caller in one of the
    item's legacies (its galleries and the legacies of stories it is attached
    to), and for records the caller created, so an item in no legacy can
    still be tagged with them.
    """
    created = (
        await db.execute(
            select(Person.id).where(
                Person.id == person_id, Person.created_by_user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if created is not None:
        return True
    legacy_ids = (await world_legacies_by_media(db, [media_id])).get(media_id, set())
    for legacy_id in sorted(legacy_ids, key=str):
        if any(
            p.person_id == person_id
            for p in await visible_people(db, user_id, legacy_id)
        ):
            return True
    return False


async def tag_person(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
    data: MediaPersonCreate,
) -> MediaPersonResponse:
    """Tag a person in a media item.

    Either an existing person_id or a name for a new person must be provided.

    Args:
        db: Database session
        user_id: User requesting the tag
        media_id: Media ID
        data: Person tag request (person_id or name, plus role)

    Returns:
        Created person tag

    Raises:
        HTTPException: 400 if neither person_id nor name given, 404 if not
            readable or the person is unknown or not visible to the caller
            (alike), 403 if not changeable, 409 if already tagged
    """
    media = await require_media_manage(db, media_id, user_id, surface="people")

    if data.person_id is None and not data.name:
        raise HTTPException(
            status_code=400,
            detail="Either person_id or name must be provided",
        )

    person_id: UUID
    person_name: str

    if data.person_id is not None:
        # Only a person the caller can see may be tagged by id; anyone else
        # answers exactly like an unknown id (person-records: no read returns a
        # hidden person by identifier).
        person = None
        if await _can_see_person(db, user_id, media_id, data.person_id):
            person = await db.get(Person, data.person_id)
        if not person:
            raise HTTPException(status_code=404, detail="Person not found")
        person_id = person.id
        person_name = person.canonical_name
    else:
        # Create a new Person record
        person = Person(canonical_name=data.name, created_by_user_id=user_id)
        db.add(person)
        await db.flush()
        person_id = person.id
        person_name = person.canonical_name

    # Check for duplicate association
    existing_result = await db.execute(
        select(MediaPerson).where(
            MediaPerson.media_id == media_id,
            MediaPerson.person_id == person_id,
        )
    )
    if existing_result.scalar_one_or_none():
        raise HTTPException(
            status_code=409,
            detail="Person is already tagged in this media",
        )

    association = MediaPerson(
        media_id=media_id,
        person_id=person_id,
        role=data.role,
    )
    db.add(association)
    _note_media(db, "media.updated", media_id, await _visible_world_legacies(db, media))
    await db.commit()

    logger.info(
        "media.person_tagged",
        extra={
            "media_id": str(media_id),
            "person_id": str(person_id),
            "user_id": str(user_id),
        },
    )

    return MediaPersonResponse(
        person_id=person_id,
        person_name=person_name,
        role=data.role,
    )


async def untag_person(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
    person_id: UUID,
) -> None:
    """Remove a person tag from a media item.

    Args:
        db: Database session
        user_id: User requesting removal
        media_id: Media ID
        person_id: Person ID to remove

    Raises:
        HTTPException: 404 if not readable or no such tag, 403 if not changeable
    """
    media = await require_media_manage(db, media_id, user_id, surface="people")

    result = await db.execute(
        select(MediaPerson).where(
            MediaPerson.media_id == media_id,
            MediaPerson.person_id == person_id,
        )
    )
    association = result.scalar_one_or_none()

    if not association:
        raise HTTPException(
            status_code=404,
            detail="Person tag not found on this media",
        )

    await db.delete(association)
    _note_media(db, "media.updated", media_id, await _visible_world_legacies(db, media))
    # The tag may have been the person's last use (design D6).
    await remove_unused_person(db, person_id)
    await db.commit()

    logger.info(
        "media.person_untagged",
        extra={
            "media_id": str(media_id),
            "person_id": str(person_id),
            "user_id": str(user_id),
        },
    )


async def list_media_tags(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
) -> list[TagResponse]:
    """List all tags on a media item.

    Args:
        db: Database session
        user_id: User requesting tag list
        media_id: Media ID

    Returns:
        List of tags on the media

    Raises:
        HTTPException: 404 if missing or not readable by the user
    """
    await require_media_read(db, media_id, user_id, surface="tags")

    result = await db.execute(
        select(Tag.id, Tag.name)
        .join(MediaTag, MediaTag.tag_id == Tag.id)
        .where(MediaTag.media_id == media_id)
    )
    return [TagResponse(id=row[0], name=row[1]) for row in result.all()]


async def add_media_tag(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
    legacy_id: UUID,
    tag_name: str,
) -> TagResponse:
    """Add a tag to a media item.

    The tag is scoped to the given legacy. If a tag with that name already
    exists for the legacy it will be reused; otherwise a new tag is created.

    Args:
        db: Database session
        user_id: User requesting the tag
        media_id: Media ID
        legacy_id: Legacy the tag belongs to
        tag_name: Name of the tag

    Returns:
        The applied tag

    Raises:
        HTTPException: 404 if not readable, 403 if not changeable, 409 if
            the tag is already on the media
    """
    media = await require_media_manage(db, media_id, user_id, surface="tags")
    await _require_legacy_membership(db, user_id, legacy_id)

    if all(assoc.legacy_id != legacy_id for assoc in media.legacy_associations):
        raise HTTPException(
            status_code=400,
            detail="legacy_id must be associated with this media",
        )

    # Find or create the Tag for this legacy
    tag_result = await db.execute(
        select(Tag).where(Tag.legacy_id == legacy_id, Tag.name == tag_name)
    )
    tag = tag_result.scalar_one_or_none()

    if tag is None:
        tag = Tag(name=tag_name, legacy_id=legacy_id, created_by=user_id)
        db.add(tag)
        await db.flush()

    # Check for duplicate media-tag association
    existing_result = await db.execute(
        select(MediaTag).where(
            MediaTag.media_id == media_id,
            MediaTag.tag_id == tag.id,
        )
    )
    if existing_result.scalar_one_or_none():
        raise HTTPException(
            status_code=409,
            detail="Tag is already applied to this media",
        )

    association = MediaTag(media_id=media_id, tag_id=tag.id)
    db.add(association)
    _note_media(db, "media.updated", media_id, await _visible_world_legacies(db, media))
    await db.commit()

    logger.info(
        "media.tag_added",
        extra={
            "media_id": str(media_id),
            "tag_id": str(tag.id),
            "tag_name": tag_name,
            "user_id": str(user_id),
        },
    )

    return TagResponse(id=tag.id, name=tag.name)


async def remove_media_tag(
    db: AsyncSession,
    user_id: UUID,
    media_id: UUID,
    tag_id: UUID,
) -> None:
    """Remove a tag from a media item.

    Args:
        db: Database session
        user_id: User requesting removal
        media_id: Media ID
        tag_id: Tag ID to remove

    Raises:
        HTTPException: 404 if not readable or no such tag, 403 if not changeable
    """
    media = await require_media_manage(db, media_id, user_id, surface="tags")

    result = await db.execute(
        select(MediaTag).where(
            MediaTag.media_id == media_id,
            MediaTag.tag_id == tag_id,
        )
    )
    association = result.scalar_one_or_none()

    if not association:
        raise HTTPException(
            status_code=404,
            detail="Tag not found on this media",
        )

    await db.delete(association)
    _note_media(db, "media.updated", media_id, await _visible_world_legacies(db, media))
    await db.commit()

    logger.info(
        "media.tag_removed",
        extra={
            "media_id": str(media_id),
            "tag_id": str(tag_id),
            "user_id": str(user_id),
        },
    )


async def list_legacy_tags(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
) -> list[TagResponse]:
    """List all tags defined for a legacy.

    User must be a non-pending member of the legacy.

    Args:
        db: Database session
        user_id: User requesting tag list
        legacy_id: Legacy ID

    Returns:
        Tags for the legacy ordered by name

    Raises:
        HTTPException: 403 if not a member
    """
    await _require_legacy_membership(db, user_id, legacy_id)

    result = await db.execute(
        select(Tag).where(Tag.legacy_id == legacy_id).order_by(Tag.name)
    )
    tags = result.scalars().all()
    return [TagResponse(id=t.id, name=t.name) for t in tags]


async def confirm_multipart(
    db: AsyncSession, media: Media, upload: MediaUpload
) -> None:
    """Publish a verified upload and remove its pending state atomically."""
    legacy_ids = await _load_world_legacies(db, media.id)
    now = datetime.now(UTC)
    media.confirmed_at = now
    # Multipart serves recordings: nothing to clean, so they are ready now.
    media.prepared_at = now
    _note_media(db, "media.created", media.id, legacy_ids)
    await db.delete(upload)
    await db.commit()
    await db.refresh(media)
