# services/core-api/app/routes/media.py
"""API routes for media management."""

import asyncio
import logging
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, Response
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.media import Media, MediaUpload
from ..adapters.storage import LocalStorageAdapter, verify_local_download_url
from ..auth.middleware import require_auth
from ..config import get_settings
from ..database import get_db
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
from ..schemas.tag import TagCreate, TagResponse
from ..services import activity as activity_service
from ..services import media as media_service
from .no_store import PRIVATE_NO_STORE, private_no_store

# Detail and list responses carry signed download URLs: private, never stored.
router = APIRouter(
    prefix="/api/media",
    tags=["media"],
    dependencies=[Depends(private_no_store)],
)
logger = logging.getLogger(__name__)


@router.post(
    "/upload-url",
    response_model=UploadUrlResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Request upload URL",
)
async def request_upload_url(
    data: UploadUrlRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> UploadUrlResponse:
    """Request a presigned URL for uploading media.

    Media is user-owned and can optionally be associated with legacies
    via the 'legacies' field in the request body.
    """
    session = require_auth(request)
    return await media_service.request_upload_url(
        db=db,
        user_id=session.user_id,
        data=data,
    )


@router.post(
    "/{media_id}/confirm",
    response_model=MediaConfirmResponse,
    summary="Confirm upload",
)
async def confirm_upload(
    media_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> MediaConfirmResponse:
    """Confirm that file upload completed successfully."""
    session = require_auth(request)
    result = await media_service.confirm_upload(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
    )
    await activity_service.record_activity(
        db=db,
        user_id=session.user_id,
        action="created",
        entity_type="media",
        entity_id=media_id,
        metadata={"filename": result.filename, "content_type": result.content_type},
    )
    return result


@router.get(
    "/",
    response_model=list[MediaSummary],
    summary="List media",
)
async def list_media(
    request: Request,
    legacy_id: UUID | None = Query(None, description="Filter by legacy"),
    db: AsyncSession = Depends(get_db),
) -> list[MediaSummary]:
    """List media.

    If legacy_id is provided, returns media associated with that legacy.
    User must be a member of the legacy to view its media.
    """
    session = require_auth(request)
    if legacy_id is not None:
        return await media_service.list_legacy_media(
            db=db,
            user_id=session.user_id,
            legacy_id=legacy_id,
        )
    return await media_service.list_user_media(
        db=db,
        user_id=session.user_id,
    )


@router.get(
    "/{media_id}",
    response_model=MediaDetail,
    summary="Get media details",
)
async def get_media(
    media_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> MediaDetail:
    """Get single media item with download URL.

    Readable by its owner, members of a legacy whose gallery holds it, and
    readers of a story its owner attached it to. Others get 404.
    """
    session = require_auth(request)
    result = await media_service.get_media_detail(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
    )
    await activity_service.record_activity(
        db=db,
        user_id=session.user_id,
        action="viewed",
        entity_type="media",
        entity_id=media_id,
        metadata={"filename": result.filename},
        deduplicate_minutes=5,
    )
    return result


@router.get(
    "/{media_id}/content",
    summary="Get media content",
)
async def get_media_content(
    media_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Resolve media content URL and redirect to fresh signed object URL.

    This endpoint is stable and can be safely embedded in story markdown.
    Every request, including one that resumes playback or fetches a range,
    checks current grants: it answers 404 for media the caller may not read
    and issues no URL. The signed URL expires within 300 seconds.
    """
    session = require_auth(request)
    download_url = await media_service.get_media_content_url(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
    )
    response = RedirectResponse(
        url=download_url,
        status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    )
    response.headers["Cache-Control"] = PRIVATE_NO_STORE
    return response


@router.delete(
    "/{media_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete media",
)
async def delete_media(
    media_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete media file and record.

    Only the owner can delete their media.
    """
    session = require_auth(request)
    result = await media_service.delete_media(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
    )
    await activity_service.record_activity(
        db=db,
        user_id=session.user_id,
        action="deleted",
        entity_type="media",
        entity_id=media_id,
        metadata={"filename": result["filename"] if result else None},
    )


@router.put(
    "/{media_id}",
    response_model=MediaDetail,
    summary="Update media metadata",
)
async def update_media(
    media_id: UUID,
    data: MediaUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> MediaDetail:
    """Update media metadata (caption, date_taken, location, era)."""
    session = require_auth(request)
    result = await media_service.update_media(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
        data=data,
    )
    await activity_service.record_activity(
        db=db,
        user_id=session.user_id,
        action="updated",
        entity_type="media",
        entity_id=media_id,
        metadata={"fields": list(data.model_dump(exclude_unset=True).keys())},
    )
    return result


@router.post(
    "/{media_id}/legacy-associations",
    response_model=MediaDetail,
    summary="Associate media with a legacy",
)
async def add_media_legacy_association(
    media_id: UUID,
    data: AddMediaLegacyAssociationRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> MediaDetail:
    """Associate an existing user-owned media item with a legacy."""
    session = require_auth(request)
    return await media_service.add_media_legacy_association(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
        data=data,
    )


@router.get(
    "/{media_id}/people",
    response_model=list[MediaPersonResponse],
    summary="List people tagged in media",
)
async def list_media_people(
    media_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> list[MediaPersonResponse]:
    """List all people tagged in a media item."""
    session = require_auth(request)
    return await media_service.list_media_people(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
    )


@router.post(
    "/{media_id}/people",
    response_model=MediaPersonResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tag a person in media",
)
async def tag_person(
    media_id: UUID,
    data: MediaPersonCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> MediaPersonResponse:
    """Tag a person in a media item."""
    session = require_auth(request)
    return await media_service.tag_person(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
        data=data,
    )


@router.delete(
    "/{media_id}/people/{person_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a person tag from media",
)
async def untag_person(
    media_id: UUID,
    person_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Remove a person tag from a media item."""
    session = require_auth(request)
    await media_service.untag_person(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
        person_id=person_id,
    )


@router.get(
    "/{media_id}/tags",
    response_model=list[TagResponse],
    summary="List tags on media",
)
async def list_media_tags(
    media_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> list[TagResponse]:
    """List all tags on a media item."""
    session = require_auth(request)
    return await media_service.list_media_tags(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
    )


@router.post(
    "/{media_id}/tags",
    response_model=TagResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a tag to media",
)
async def add_media_tag(
    media_id: UUID,
    data: TagCreate,
    request: Request,
    legacy_id: UUID = Query(..., description="Legacy the tag belongs to"),
    db: AsyncSession = Depends(get_db),
) -> TagResponse:
    """Add a tag to a media item."""
    session = require_auth(request)
    return await media_service.add_media_tag(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
        legacy_id=legacy_id,
        tag_name=data.name,
    )


@router.delete(
    "/{media_id}/tags/{tag_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a tag from media",
)
async def remove_media_tag(
    media_id: UUID,
    tag_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> None:
    """Remove a tag from a media item."""
    session = require_auth(request)
    await media_service.remove_media_tag(
        db=db,
        user_id=session.user_id,
        media_id=media_id,
        tag_id=tag_id,
    )


# Local storage routes (development only)
local_router = APIRouter(prefix="/media", tags=["media-local"])


@local_router.put("/{path:path}")
async def upload_local_file(
    path: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Accept file upload to local storage (dev only)."""
    try:
        session = require_auth(request)
    except HTTPException:
        logger.warning("media.local_upload_denied", extra={"path": path})
        raise

    settings = get_settings()
    if settings.storage_backend != "local":
        raise HTTPException(status_code=404, detail="Not found")

    # Validate path doesn't escape the local media root. A plain string-prefix
    # comparison would let a sibling directory sharing a prefix (e.g.
    # "media-evil" vs "media") slip through, so use is_relative_to instead.
    base_path = Path(settings.local_media_path)
    full_path = (base_path / path).resolve()
    if not full_path.resolve().is_relative_to(base_path.resolve()):
        raise HTTPException(status_code=400, detail="Invalid path")

    relative = full_path.relative_to(base_path.resolve())
    if str(relative) != path or ".." in relative.parts:
        raise HTTPException(400, "Invalid path")
    if relative.parts[:1] == (".uploads",):
        try:
            _, upload_id, part = relative.parts
            media_id = UUID(upload_id)
            number = int(part)
            expires = int(request.query_params.get("expires", "0"))
        except ValueError:
            raise HTTPException(404, "Not found") from None
        if not verify_local_download_url(
            settings.session_secret_key,
            f"PUT:{path}",
            expires,
            request.query_params.get("signature"),
        ):
            raise HTTPException(404, "Not found")
        upload = await db.get(MediaUpload, media_id, with_for_update=True)
        media = await db.get(Media, media_id)
        if (
            not upload
            or not media
            or media.owner_id != session.user_id
            or not 1 <= number <= upload.part_count
        ):
            raise HTTPException(404, "Not found")
        expected = min(
            upload.part_size, upload.declared_size - (number - 1) * upload.part_size
        )
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > expected:
                raise HTTPException(413, "Part exceeds expected size")
            body.extend(chunk)
        if len(body) != expected:
            raise HTTPException(400, "Incomplete part")
        storage = LocalStorageAdapter(settings.local_media_path, settings.api_url)
        etag = await asyncio.to_thread(
            storage.write_part, upload_id, number, bytes(body)
        )
        return Response(headers={"ETag": etag})
    if relative.parts[:1] == ("users",):
        try:
            item = await db.get(Media, UUID(relative.stem))
        except ValueError:
            raise HTTPException(404, "Not found") from None
        if (
            not item
            or item.owner_id != session.user_id
            or item.storage_path != path
            or item.confirmed_at
            or (await db.get(MediaUpload, item.id)) is not None
        ):
            raise HTTPException(404, "Not found")

    # Create parent directories
    full_path.parent.mkdir(parents=True, exist_ok=True)

    # Write file
    image_body = await request.body()
    full_path.write_bytes(image_body)

    logger.info("local.file_uploaded", extra={"path": path})
    return Response(status_code=200)


@local_router.get("/{path:path}")
async def serve_local_file(
    path: str,
    request: Request,
    expires: int | None = Query(None),
    signature: str | None = Query(None),
) -> FileResponse:
    """Serve file from local storage (dev only).

    Behaves as a presigned S3 URL: only a link issued by
    ``LocalStorageAdapter.generate_download_url`` (after the issuing request
    passed the media read rule) and not yet expired is served. Anything else
    answers 404.
    """
    try:
        require_auth(request)
    except HTTPException:
        logger.warning("media.local_serve_denied", extra={"path": path})
        raise

    settings = get_settings()
    if settings.storage_backend != "local":
        raise HTTPException(status_code=404, detail="Not found")

    # Validate path doesn't escape the local media root. A plain string-prefix
    # comparison would let a sibling directory sharing a prefix (e.g.
    # "media-evil" vs "media") slip through, so use is_relative_to instead.
    base_path = Path(settings.local_media_path)
    full_path = (base_path / path).resolve()
    if not full_path.resolve().is_relative_to(base_path.resolve()):
        raise HTTPException(status_code=400, detail="Invalid path")

    if not verify_local_download_url(
        settings.session_secret_key, path, expires, signature
    ):
        logger.warning("media.local_serve_link_invalid", extra={"path": path})
        raise HTTPException(status_code=404, detail="File not found")

    if not full_path.exists():
        raise HTTPException(status_code=404, detail="File not found")

    return FileResponse(full_path, headers={"Cache-Control": PRIVATE_NO_STORE})
