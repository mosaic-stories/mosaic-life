"""Experimental World API media and story attachments.

Operations under ``/api/world/v1/legacies/{legacy_id}`` (``story-attachments``
design D5, ``photo-intake`` D11): ``createMediaUpload``, ``confirmMediaUpload``,
``getMediaContent``, ``listStoryAttachments``, ``getStoryAudience``,
``attachMedia``, ``detachMedia``, ``getMedia``, ``updateMediaDetails``,
``retryMediaPreparation``, ``requestMediaDescription`` and
``removeMediaDescription``. Uploads and attachments need role
``advocate`` or above. The media read decision is ``media_access``'s; nothing
here decides access on its own.
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import RedirectResponse
from opentelemetry import trace
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.storage import get_storage_adapter
from ..database import get_db
from ..models.media import Media
from ..models.story_attachment import StoryAttachment
from ..schemas.multipart import MultipartUpload, RecordingOptions
from ..schemas.world import (
    AttachmentWrite,
    StoryVisibility,
    WorldAttachment,
    WorldAttachmentList,
    WorldMedia,
    WorldMediaDescriptionState,
    WorldMediaDetail,
    WorldMediaDetailsUpdate,
    WorldMediaUpload,
    WorldMediaUploadRequest,
    WorldStoryAudience,
    world_attachment,
    world_media,
)
from ..services import attachments as attachments_service
from ..services import media as media_service
from ..services import story_audience as story_audience_service
from ..services import world_media as world_media_service
from ..services.ai_rate_limit import AIRateLimitError
from ..services.knowledge_read import KnowledgeAccess
from ..services.media_access import require_media_owner, require_media_read
from ..services.story_access import require_story_read_access
from .no_store import PRIVATE_NO_STORE, private_no_store
from .world_deps import WORLD_ACCESS_RESPONSES, world_access

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}",
    tags=["world-media", "experimental"],
    responses=WORLD_ACCESS_RESPONSES,
)

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.world")

CONTRIBUTE_FORBIDDEN = "Your role does not allow adding media"
MEDIA_NOT_FOUND = world_media_service.MEDIA_NOT_FOUND
NOT_YOUR_MEDIA = attachments_service.MEDIA_NOT_ATTACHABLE

_EXPERIMENTAL = {"x-experimental": True}
_WRITE_RESPONSES: dict[int | str, dict[str, str]] = {
    403: {"description": "Not a member, or a role below `advocate`"},
}


def _require_contributor(access: KnowledgeAccess) -> None:
    """403 for members below ``advocate``, before anything is looked up."""
    if not access.can_review:
        raise HTTPException(status_code=403, detail=CONTRIBUTE_FORBIDDEN)


@router.post(
    "/media/uploads",
    operation_id="createMediaUpload",
    response_model=WorldMediaUpload | MultipartUpload,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(private_no_store)],
    summary="Start a media upload (experimental)",
    description=(
        "**Experimental.** Creates a pending media item owned by the caller and "
        "returns part instructions for audio and large files. Audio requires current consent. Otherwise it returns an address to PUT the file to. PUT the file with exactly "
        "`upload_headers`, then call `confirmMediaUpload`. The item is outside "
        "every gallery unless `gallery` is true, and nobody but the caller can "
        "see it until it is confirmed. The legacy is recorded as the upload's "
        "origin, and only this legacy can confirm it. Type and size are checked "
        "as `/api/media` checks them (400). Fields not listed in the request are "
        "ignored. Requires role `advocate` or above (403)."
    ),
    responses={
        **_WRITE_RESPONSES,
        400: {"description": "The type or size is not allowed"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def create_media_upload(
    data: WorldMediaUploadRequest,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldMediaUpload | MultipartUpload:
    _require_contributor(access)
    with tracer.start_as_current_span("world.media.upload") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("content_type", data.content_type)
        span.set_attribute("gallery", data.gallery)
        return await world_media_service.create_world_upload(db, access, data)


@router.post(
    "/media/{media_id}/confirm",
    operation_id="confirmMediaUpload",
    response_model=WorldMedia,
    summary="Confirm an uploaded file (experimental)",
    description=(
        "**Experimental.** Checks that the file was stored with the size "
        "declared at `createMediaUpload` and within the maximum, then marks the "
        "item confirmed. A file that fails the check is removed and the request "
        "answers 400. Only the uploader may confirm, and only through the legacy "
        "the upload was started for: any other legacy, and any item not started "
        "through the World API, answers 404. Requires role `advocate` or above "
        "(403)."
    ),
    responses={
        **_WRITE_RESPONSES,
        400: {"description": "The stored file is missing, oversize or the wrong size"},
        404: {"description": "No such upload for this member in this legacy"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def confirm_media_upload(
    media_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldMedia:
    _require_contributor(access)
    with tracer.start_as_current_span("world.media.confirm") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("media_id", str(media_id))
        try:
            media = await require_media_owner(
                db,
                media_id,
                access.user_id,
                surface="world_confirm",
                detail="Only the uploader can confirm",
            )
            # The origin check comes before any storage work. An item with no
            # recorded origin was not started here, so it is not confirmable here.
            if media.upload_legacy_id != access.legacy_id:
                raise HTTPException(status_code=404, detail=MEDIA_NOT_FOUND)
            await media_service.confirm_upload(db, access.user_id, media_id)
        except HTTPException as exc:
            span.set_attribute("outcome", f"rejected_{exc.status_code}")
            raise
        span.set_attribute("outcome", "confirmed")
        in_gallery = await world_media_service.in_legacy_gallery(
            db, media.id, access.legacy_id
        )
        return world_media(
            media, access.legacy_id, in_gallery=in_gallery, viewer_id=access.user_id
        )


@router.get(
    "/media/{media_id}/content",
    operation_id="getMediaContent",
    response_model=None,
    summary="Open a media item's file (experimental)",
    description=(
        "**Experimental.** Redirects (307) to a fresh signed address for the "
        "file, valid for at most five minutes. Follow it at once and do not keep "
        "it. The caller's right to read the item is checked on every request, "
        "including each range request. 404 for an item the caller may not read, "
        "and for one that is neither in this legacy's gallery nor attached to a "
        "story of this legacy that the caller can read. The response is "
        "`Cache-Control: private, no-store`."
    ),
    responses={
        307: {
            "description": "Redirect to the signed address.",
            "headers": {
                "Location": {
                    "description": "The signed address.",
                    "schema": {"type": "string"},
                },
                "Cache-Control": {
                    "description": "Always `private, no-store`.",
                    "schema": {"type": "string"},
                },
            },
        },
        404: {"description": "No such media in this legacy, or not readable"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def get_media_content(
    media_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    media = await require_media_read(
        db, media_id, access.user_id, surface="world_content"
    )
    if not await world_media_service.in_legacy_scope(db, access, media):
        raise HTTPException(status_code=404, detail=MEDIA_NOT_FOUND)
    response = RedirectResponse(
        url=get_storage_adapter().generate_download_url(media.storage_path),
        status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    )
    response.headers["Cache-Control"] = PRIVATE_NO_STORE
    return response


@router.get(
    "/media/{media_id}",
    operation_id="getMedia",
    response_model=WorldMediaDetail,
    response_model_exclude_unset=True,
    dependencies=[Depends(private_no_store)],
    summary="Read one media item (experimental)",
    description=(
        "**Experimental.** One media item as the caller may see it in this "
        "legacy. For the uploader only, it also says whether a new image is "
        "still being prepared (`preparing`), whether preparing it failed "
        "(`preparation_failed`) and the `suggestions` read from the file (a "
        "date and a town-level place); other callers get neither, and no "
        "suggestion field at all. Every caller gets `description_status` and, "
        "for themselves, `can_describe` and `can_remove_description`. 404 for "
        "an item the caller may not read, "
        "including another member's image that is not yet prepared, and for "
        "one that is neither in this legacy's gallery nor attached to a story "
        "of this legacy that the caller can read (the uploader may always read "
        "an item started through this legacy)."
    ),
    responses={404: {"description": "No such media in this legacy, or not readable"}},
    openapi_extra=_EXPERIMENTAL,
)
async def get_media(
    media_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldMediaDetail:
    with tracer.start_as_current_span("world.media.get") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("media_id", str(media_id))
        return await world_media_service.get_media_detail(db, access, media_id)


@router.patch(
    "/media/{media_id}/details",
    operation_id="updateMediaDetails",
    response_model=WorldMediaDetail,
    response_model_exclude_unset=True,
    dependencies=[Depends(private_no_store)],
    summary="Change a photo's caption, date or place (experimental)",
    description=(
        "**Experimental.** Changes the fields sent: `caption`, `date_taken` and "
        "`location` (`null` clears one). Allowed for the uploader and for "
        "non-pending members of a legacy whose gallery holds the item. "
        "`dismiss` removes a suggestion (`taken_on` or `place`) for good and is "
        "for the uploader only (403). To use a suggestion, send its value as "
        "`date_taken` or `location` and name it in `dismiss`, in one call. "
        "Notes `media.updated`. 404 for an item the caller may not read in "
        "this legacy; 403 for a reader who may not change it."
    ),
    responses={
        403: {"description": "May read but not change the item, or not the uploader"},
        404: {"description": "No such media in this legacy, or not readable"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def update_media_details(
    media_id: UUID,
    data: WorldMediaDetailsUpdate,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldMediaDetail:
    with tracer.start_as_current_span("world.media.details") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("media_id", str(media_id))
        span.set_attribute("dismissed", len(data.dismiss))
        return await world_media_service.update_media_details(
            db, access, media_id, data
        )


@router.post(
    "/media/{media_id}/preparation",
    operation_id="retryMediaPreparation",
    response_model=WorldMediaDetail,
    response_model_exclude_unset=True,
    dependencies=[Depends(private_no_store)],
    summary="Try preparing a photo again (experimental)",
    description=(
        "**Experimental.** For the uploader of a photo whose preparation "
        "failed (`preparation_failed` from `getMedia`): runs preparation again. "
        "The photo is released to others if it succeeds. 409 when the photo is "
        "not in that state (already prepared, still being prepared, or not yet "
        "confirmed). 403 for a reader who is not the uploader; 404 for an item "
        "the caller may not read in this legacy."
    ),
    responses={
        403: {"description": "Not the uploader"},
        404: {"description": "No such media in this legacy, or not readable"},
        409: {"description": "Preparation has not failed"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def retry_media_preparation(
    media_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldMediaDetail:
    with tracer.start_as_current_span("world.media.retry_preparation") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("media_id", str(media_id))
        return await world_media_service.retry_preparation(db, access, media_id)


@router.post(
    "/media/{media_id}/description",
    operation_id="requestMediaDescription",
    response_model=WorldMediaDescriptionState,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(private_no_store)],
    summary="Ask for a photo's description (experimental)",
    description=(
        "**Experimental.** Asks for a short description of what a photo shows, "
        "written from the image alone and labelled as written by a machine. "
        "Allowed for the photo's owner and for members who are `advocate` or "
        "above in this legacy or in a legacy whose gallery holds the photo "
        "(403 for an `admirer`). Answers 202 with `description_status`: "
        "`queued` when a request was made now, or the current state when a "
        "description already exists (`ready`) or is on its way (`queued`, "
        "`waiting`); nothing is queued twice and nothing counts against the "
        "limit then. `waiting` means no image-capable provider is available "
        "yet; the photo is unaffected. A `failed` request is asked again. Read "
        "a `ready` description with `listDerivedTexts`. 409 for an item that "
        "is not a prepared photo (still being prepared, a recording, a "
        "captured page). 429 with `Retry-After` when the caller is over the "
        "hourly limit. 404 for an item the caller may not read in this legacy."
    ),
    responses={
        403: {"description": "Not the owner and below `advocate`"},
        404: {"description": "No such media in this legacy, or not readable"},
        409: {"description": "Not a prepared photo"},
        429: {"description": "Over the description limit; see `Retry-After`"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def request_media_description(
    media_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldMediaDescriptionState:
    with tracer.start_as_current_span("world.media.describe") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("media_id", str(media_id))
        try:
            result = await world_media_service.request_media_description(
                db, access, media_id
            )
        except AIRateLimitError as exc:
            span.set_attribute("outcome", "rate_limited")
            raise HTTPException(
                status_code=429,
                detail=str(exc),
                headers={"Retry-After": str(exc.retry_after_seconds)},
            ) from exc
        span.set_attribute("outcome", result.description_status)
        return result


@router.delete(
    "/media/{media_id}/description",
    operation_id="removeMediaDescription",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(private_no_store)],
    summary="Remove a photo's description (experimental)",
    description=(
        "**Experimental.** Removes the photo's description, after which a "
        "contributor may ask for a new one. Allowed for the member who asked "
        "for it and for the photo's owner; any other reader gets 403. 404 for "
        "an item the caller may not read in this legacy, and for a photo with "
        "no description."
    ),
    responses={
        403: {"description": "Neither the member who asked nor the owner"},
        404: {"description": "No such media in this legacy, or no description"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def remove_media_description(
    media_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> Response:
    with tracer.start_as_current_span("world.media.describe_remove") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("media_id", str(media_id))
        await world_media_service.remove_media_description(db, access, media_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _story_in_legacy(
    db: AsyncSession, access: KnowledgeAccess, story_id: UUID
) -> None:
    await world_media_service.require_story_in_legacy(db, access.legacy_id, story_id)


@router.get(
    "/stories/{story_id}/attachments",
    operation_id="listStoryAttachments",
    response_model=WorldAttachmentList,
    summary="List a story's attached media (experimental)",
    description=(
        "**Experimental.** The media attached to one story, in position order, "
        "each with its role and range. An attachment whose media the caller may "
        "not read is left out, with no trace. `content_path` on each item is the "
        "stable address to fetch with `getMediaContent`. 404 when the story is "
        "not in this legacy or the caller may not read it (another author's "
        "draft)."
    ),
    responses={404: {"description": "No such story in this legacy"}},
    openapi_extra=_EXPERIMENTAL,
)
async def list_story_attachments(
    story_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldAttachmentList:
    with tracer.start_as_current_span("world.attachments.list") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("story_id", str(story_id))
        await _story_in_legacy(db, access, story_id)
        story = await require_story_read_access(
            db, story_id, access.user_id, load_legacy_associations=False
        )
        result = await world_media_service.list_readable_attachments(db, access, story)
        span.set_attribute("count", len(result.attachments))
        return result


@router.get(
    "/stories/{story_id}/audience",
    operation_id="getStoryAudience",
    response_model=WorldStoryAudience,
    dependencies=[Depends(private_no_store)],
    summary="Preview who could read a story and its files (experimental)",
    description=(
        "**Experimental.** For the story's author: every legacy whose members "
        "could read the story, including legacies an active link grants it, the "
        "whole files it opens, and the legacies whose gallery already holds each "
        "file. Read from the same current grants as story and media reads. "
        "Without parameters it describes the story as it stands; `visibility` "
        "and `legacy_ids` preview a change before it is made (`legacy_ids` must "
        "be legacies the caller belongs to, else 422). Send `audience_version` "
        "back as `confirmed_audience` when sharing a captured story: if the "
        "audience changed meanwhile, that write answers 409 with a fresh "
        "preview. 403 for anyone but the author; 404 for a story not in this "
        "legacy or another author's draft."
    ),
    responses={
        403: {"description": "Not the story's author, or not a member"},
        404: {"description": "No such story in this legacy"},
        422: {"description": "A legacy to preview is not one of the caller's"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def get_story_audience(
    story_id: UUID,
    visibility: StoryVisibility | None = Query(
        default=None, description="Visibility to preview. Omit for the current one."
    ),
    legacy_ids: list[UUID] | None = Query(
        default=None,
        description="Legacies to preview sharing with, replacing the story's. "
        "Omit for the current ones.",
    ),
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldStoryAudience:
    with tracer.start_as_current_span("world.story.audience") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("story_id", str(story_id))
        story = await attachments_service.load_story_in_legacy(
            db,
            access.legacy_id,
            story_id,
            access.user_id,
            action="preview the audience of",
        )
        if legacy_ids is not None:
            await story_audience_service.require_member_legacies(
                db, access.user_id, legacy_ids
            )
        result = await story_audience_service.compute_story_audience(
            db, story, visibility=visibility, legacy_ids=legacy_ids
        )
        span.set_attribute("audience_count", len(result.audiences))
        span.set_attribute("file_count", len(result.files))
        return result


@router.put(
    "/stories/{story_id}/attachments/{media_id}",
    operation_id="attachMedia",
    response_model=WorldAttachment,
    summary="Attach media to a story (experimental)",
    description=(
        "**Experimental.** Attaches one of the caller's own confirmed media items "
        "to the caller's story in this legacy, or updates the existing "
        "attachment. The caller may also attach, as an `illustration` only, a "
        "prepared photo another member placed in the gallery of one of the "
        "story's legacies that the caller can see; that attachment grants no "
        "one access to the photo. Omit `position` to append. Attaching never "
        "adds the item to a gallery. Requires role `advocate` or above (403). "
        "403 for a story written by someone else; 404 for a story not in this "
        "legacy or another author's draft. 422 for a malformed range, a story "
        "already holding 50 attachments, an unconfirmed item, another member's "
        "photo in another role, a recording or captured page that is not the "
        "caller's, and for an item that does not exist, that the caller cannot "
        "see, or that is in none of the story's galleries, with the same answer "
        "for all three. 422 also for a `source` on a public story or a `source` "
        "that is legacy artwork: a capture is never placed publicly."
    ),
    responses={
        **_WRITE_RESPONSES,
        404: {"description": "No such story in this legacy"},
        422: {"description": "The attachment or the media is not acceptable"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def attach_media(
    story_id: UUID,
    media_id: UUID,
    data: AttachmentWrite,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldAttachment:
    _require_contributor(access)
    with tracer.start_as_current_span("world.attachments.write") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("story_id", str(story_id))
        span.set_attribute("action", "attach")
        span.set_attribute("role", data.role)
        story = await attachments_service.load_story_in_legacy(
            db, access.legacy_id, story_id, access.user_id
        )
        media = (
            await db.execute(select(Media).where(Media.id == media_id))
        ).scalar_one_or_none()
        # A missing item answers like one the caller may not read or attach
        # (422, the same detail from attach()), so the route does not reveal
        # which media ids exist.
        if media is None:
            raise HTTPException(status_code=422, detail=NOT_YOUR_MEDIA)
        row = await attachments_service.attach(
            db, story, media, data.role, data.position, data.range, access.user_id
        )
        result = world_attachment(row)
        await db.commit()
        return result


@router.delete(
    "/stories/{story_id}/attachments/{media_id}",
    operation_id="detachMedia",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Detach media from a story (experimental)",
    description=(
        "**Experimental.** Removes one attachment. The media item is not deleted "
        "and stays where it was, in any gallery and with its owner. The story's "
        "author may detach any item; the item's owner may detach it from any "
        "story they can read. Requires role `advocate` or above (403). 403 for a "
        "story written by someone else when the caller does not own the item; "
        "404 for a story not in this legacy, another author's draft, or an item "
        "that is not attached."
    ),
    responses={
        **_WRITE_RESPONSES,
        404: {"description": "No such story in this legacy, or no such attachment"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def detach_media(
    story_id: UUID,
    media_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _require_contributor(access)
    with tracer.start_as_current_span("world.attachments.write") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("story_id", str(story_id))
        span.set_attribute("action", "detach")
        story = await attachments_service.load_story_in_legacy(
            db,
            access.legacy_id,
            story_id,
            access.user_id,
            action="detach media from",
            detach_media_id=media_id,
        )
        media = (
            await db.execute(select(Media).where(Media.id == media_id))
        ).scalar_one_or_none()
        if media is None:
            raise HTTPException(status_code=404, detail="Attachment not found")
        existing = await db.get(StoryAttachment, (story.id, media.id))
        if existing is not None:
            span.set_attribute("role", existing.role)
        await attachments_service.detach(db, story, media, access.user_id)
        await db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/recording-consent",
    operation_id="getRecordingConsent",
    summary="Read recording consent and limits",
    openapi_extra=_EXPERIMENTAL,
)
async def get_recording_consent(
    access: KnowledgeAccess = Depends(world_access),
) -> RecordingOptions:
    """Return the current wording and limits before recording."""
    _require_contributor(access)
    return world_media_service.recording_options()
