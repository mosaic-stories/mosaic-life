"""Experimental World API captures (``page-to-story`` design D7 and Contract).

Five operations under ``/api/world/v1/legacies/{legacy_id}``: ``createCapture``,
``getCapture``, ``listCaptures``, ``draftCapture`` and ``retryCapture``. A capture
is private to the member who made it: anyone else's is answered 404 exactly as
a capture that does not exist. Writes need role ``advocate`` or above. Capture
writes note no World change, because a capture is in no member's view. The
rules live in ``services/capture/create.py``.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_db
from ..schemas.world import (
    RecordingCaptureCreate,
    WorldCapture,
    WorldCaptureCreate,
    WorldCaptureList,
)
from ..services.capture import create as capture_service
from ..services.knowledge_read import KnowledgeAccess
from .no_store import private_no_store
from .world_deps import WORLD_ACCESS_RESPONSES, world_access

router = APIRouter(
    prefix="/api/world/v1/legacies/{legacy_id}",
    tags=["world-captures", "experimental"],
    responses=WORLD_ACCESS_RESPONSES,
    dependencies=[Depends(private_no_store)],
)

_EXPERIMENTAL = {"x-experimental": True}
_WRITE_RESPONSES: dict[int | str, dict[str, str]] = {
    403: {"description": "Not a member, or a role below `advocate`"},
}
_NOT_FOUND: dict[int | str, dict[str, str]] = {
    404: {"description": "No such capture of the caller's in this legacy"},
}
_RATE_LIMITED: dict[int | str, dict[str, object]] = {
    429: {
        "description": "Over the `capture` limit (20 an hour, 60 a day). Nothing is "
        "created.",
        "headers": {
            "Retry-After": {
                "description": "Seconds until the limit's window has passed.",
                "schema": {"type": "string"},
            }
        },
    },
}


@router.post(
    "/captures",
    operation_id="createCapture",
    response_model=WorldCapture,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Capture pages or a recording as a story (experimental)",
    description=(
        "**Experimental.** A `recording` uses one confirmed audio `media_id` and its consent. Create a capture of kind `page` from one to ten page "
        "images, in the order given, and queues their reading. Answers 202 with the "
        "capture, which starts `pending`; poll `getCapture` until it is `ready` "
        "and read `story_id`. Each page must be a confirmed JPEG, PNG or WebP "
        "image the caller uploaded through `createMediaUpload` for this legacy and "
        "has not shared with anyone (not in a gallery, not in another's story): "
        "otherwise 422 and nothing is created. `question_id` must be one of the "
        "caller's open questions in this legacy (422 otherwise); the draft then "
        "begins with it as a quote. `teller` takes the choice a story takes and "
        "is checked here; when the draft is made a choice the rules refuse leaves "
        "the draft without a teller. Requires role `advocate` or above (403). "
        "Limited to 20 captures an hour and 60 a day per member (429 with "
        "`Retry-After`); the limit is checked before anything is written."
    ),
    responses={
        **_WRITE_RESPONSES,
        **_RATE_LIMITED,
        422: {
            "description": "A page is not the caller's confirmed, private image "
            "uploaded to this legacy, is already shared, there are not one to ten "
            "distinct pages, or the question is not open."
        },
    },
    openapi_extra=_EXPERIMENTAL,
)
async def create_capture(
    data: WorldCaptureCreate | RecordingCaptureCreate,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldCapture:
    return await capture_service.create_capture(db, access, data)


@router.get(
    "/captures",
    operation_id="listCaptures",
    response_model=WorldCaptureList,
    summary="List the caller's captures (experimental)",
    description=(
        "**Experimental.** The caller's own captures in this legacy, newest first, "
        "at most 20. With `open=true`, only those that have not become a draft "
        "(every status but `ready`). With `story_id`, only the capture that made "
        "that story: a story comes from one capture, so at most one is returned, "
        "and none when the story did not come from the caller's own capture. "
        "`story_id` may be combined with `open=true` (a story's capture is "
        "`ready`, so the result is then empty). Other members' captures are "
        "never listed."
    ),
    openapi_extra=_EXPERIMENTAL,
)
async def list_captures(
    open_only: bool = Query(
        False,
        alias="open",
        description="Only captures that are not `ready`.",
    ),
    story_id: UUID | None = Query(
        None,
        description="Only the capture that made this story.",
    ),
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldCaptureList:
    captures = await capture_service.list_own_captures(
        db, access, open_only=open_only, story_id=story_id
    )
    return WorldCaptureList(captures=await capture_service.capture_views(db, captures))


@router.get(
    "/captures/{capture_id}",
    operation_id="getCapture",
    response_model=WorldCapture,
    summary="Read one capture (experimental)",
    description=(
        "**Experimental.** The caller's own capture and where it has got to. "
        "Another member's capture, and one that does not exist, both answer 404. "
        "It carries no error text: `failed` is the whole story, and "
        "`can_write_myself` and `can_retry` say what the member may do next."
    ),
    responses=_NOT_FOUND,
    openapi_extra=_EXPERIMENTAL,
)
async def get_capture(
    capture_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldCapture:
    capture = await capture_service.get_own_capture(db, access, capture_id)
    return (await capture_service.capture_views(db, [capture]))[0]


@router.post(
    "/captures/{capture_id}/draft",
    operation_id="draftCapture",
    response_model=WorldCapture,
    summary="Write it myself: make a draft from the pages (experimental)",
    description=(
        "**Experimental.** Turns a `waiting` or `failed` capture into an "
        "author-only draft with the pages attached as its source and an empty "
        "body (or only the question quote), and stops the reading. Returns the "
        "capture, now `ready`, with `story_id`. Any other state answers 409 and "
        "changes nothing. Requires role `advocate` or above (403). 404 for a "
        "capture that is not the caller's."
    ),
    responses={
        **_WRITE_RESPONSES,
        **_NOT_FOUND,
        409: {"description": "The capture is not `waiting` or `failed`"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def draft_capture(
    capture_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldCapture:
    return await capture_service.draft_own_capture(db, access, capture_id)


@router.post(
    "/captures/{capture_id}/retry",
    operation_id="retryCapture",
    response_model=WorldCapture,
    summary="Try reading a failed capture again (experimental)",
    description=(
        "**Experimental.** Starts a fresh reading of a `failed` capture with its "
        "own attempts; text already read is kept, so only the unread pages are "
        "read again. Returns the capture, now `pending`. Counts against the "
        "capture limit (429 with `Retry-After`). Any state but `failed` answers "
        "409 and changes nothing. Requires role `advocate` or above (403). 404 for "
        "a capture that is not the caller's."
    ),
    responses={
        **_WRITE_RESPONSES,
        **_NOT_FOUND,
        **_RATE_LIMITED,
        409: {"description": "The capture is not `failed`"},
    },
    openapi_extra=_EXPERIMENTAL,
)
async def retry_capture(
    capture_id: UUID,
    access: KnowledgeAccess = Depends(world_access),
    db: AsyncSession = Depends(get_db),
) -> WorldCapture:
    return await capture_service.retry_capture(db, access, capture_id)
