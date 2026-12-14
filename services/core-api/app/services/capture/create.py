"""Create, read, list, draft and retry a member's captures.

The service layer behind the World capture operations (``page-to-story`` design
D7 and Contract). Routes call these; nothing here decides access to a legacy.

* **Create.** The caller is checked as a contributor, the request is validated
  with reads only (a refusal writes nothing, not even a rate-limit event), the
  ``capture`` rate limit is enforced, and then one transaction inserts the
  capture and its pages in order, marks the pages as capture sources, queues the
  ``page.read`` job and points the capture at it. A failure rolls all of it back.
* **Retry.** Only a ``failed`` capture. It counts against the same rate limit,
  queues a new job with fresh attempts and keeps the derived text already
  written, so only unread pages are read again.
* **Privacy.** A capture is answered to its member only. Anyone else, and a
  capture that does not exist, get the same 404.

Page text, derived text and question text are never logged. Capture writes note
no World change: a capture is in no member's view (design Contract).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from uuid import UUID, uuid4

from fastapi import HTTPException
from opentelemetry import trace
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config.ai_rate_limits import CAPTURE_THRESHOLDS
from ...models.associations import MediaLegacy
from ...models.capture import (
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_READY,
    STATUS_WAITING,
    Capture,
    CaptureMedia,
)
from ...models.job import WAIT_NO_PROVIDER, Job
from ...models.media import Media
from ...models.story import Story
from ...models.story_attachment import ROLE_ILLUSTRATION, StoryAttachment
from ...schemas.world import (
    RecordingCaptureCreate,
    TranscriptState,
    WorldCapture,
    WorldCaptureCreate,
    WorldCapturePage,
)
from ..ai_rate_limit import AIRateLimitError, enforce_ai_rate_limit
from ..attachments import MEDIA_NOT_ATTACHABLE, media_attach_refusal
from ..capture_rules import is_capture_source, mark_capture_sources
from ..knowledge_read import KnowledgeAccess
from ..questions.read import find_open_question
from ...jobs import enqueue
from .draft import (
    CaptureDraftError,
    CaptureNotAllowedError,
    CaptureStateError,
    CaptureWithdrawnError,
    draft_by_hand,
)
from .metrics import CAPTURES_TOTAL, OUTCOME_CREATED, OUTCOME_RETRIED
from .page_read import KIND as PAGE_READ_KIND

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.capture")

RATE_LIMIT_BUCKET = "capture"
MAX_LISTED = 20

# Only these are read (design: images). A page of any other type is refused.
PAGE_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})

CONTRIBUTE_FORBIDDEN = "Your role does not allow adding stories"
CAPTURE_NOT_FOUND = "Capture not found"
PAGE_NOT_AVAILABLE = "A page is not available to capture"
PAGE_NOT_CONFIRMED = "A page has not finished uploading"
PAGE_NOT_IMAGE = "A page is not an image that can be read"
PAGE_WRONG_ORIGIN = "A page was not uploaded to this legacy"
PAGE_ALREADY_SHARED = "A page is already shared with others"
QUESTION_NOT_OPEN = "The question is not one of your open questions"
CAPTURE_NOT_DRAFTABLE = "A draft can only be made while a capture waits or has failed"
DRAFT_REFUSED = "The pages could not be turned into a draft"
CAPTURE_NOT_FAILED = "Only a capture that could not be read can be tried again"


def require_contributor(access: KnowledgeAccess) -> None:
    """403 for members below ``advocate``, before anything is looked up."""
    if not access.can_review:
        raise HTTPException(status_code=403, detail=CONTRIBUTE_FORBIDDEN)


async def enforce_capture_limit(
    db: AsyncSession, user_id: UUID, *, commit: bool = True
) -> None:
    """Count one capture request against the ``capture`` bucket, or answer 429.

    By default ``enforce_ai_rate_limit`` commits the session, so call it before
    any write the request makes. With ``commit=False`` the count is committed
    with the caller's own transaction, or dropped if that is rolled back.
    """
    try:
        await enforce_ai_rate_limit(
            db,
            user_id,
            bucket=RATE_LIMIT_BUCKET,
            thresholds=CAPTURE_THRESHOLDS,
            commit=commit,
        )
    except AIRateLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------


async def _shared_media_ids(db: AsyncSession, media_ids: Sequence[UUID]) -> set[UUID]:
    """The media already shared with someone besides its uploader.

    A page is shared when it sits in any legacy's gallery, or is attached to a
    story that is published and not ``personal``, or that is public. A private
    page the uploader only attached to their own draft is not shared.
    """
    in_gallery = (
        (
            await db.execute(
                select(MediaLegacy.media_id).where(MediaLegacy.media_id.in_(media_ids))
            )
        )
        .scalars()
        .all()
    )
    in_story = (
        (
            await db.execute(
                select(StoryAttachment.media_id)
                .join(Story, Story.id == StoryAttachment.story_id)
                .where(
                    StoryAttachment.media_id.in_(media_ids),
                    or_(
                        Story.visibility == "public",
                        (Story.status == "published")
                        & (Story.visibility != "personal"),
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    return {*in_gallery, *in_story}


async def _validate_pages(
    db: AsyncSession, access: KnowledgeAccess, media_ids: list[UUID]
) -> None:
    """422 unless every page is the caller's own confirmed, private page image
    whose upload origin is this legacy. Reads only."""
    rows = (
        (await db.execute(select(Media).where(Media.id.in_(media_ids)))).scalars().all()
    )
    by_id = {media.id: media for media in rows}
    for media_id in media_ids:
        media = by_id.get(media_id)
        # Someone else's media and media that does not exist read the same.
        if media is None or media.owner_id != access.user_id:
            raise HTTPException(status_code=422, detail=PAGE_NOT_AVAILABLE)
        if media.confirmed_at is None:
            raise HTTPException(status_code=422, detail=PAGE_NOT_CONFIRMED)
        if media.content_type not in PAGE_IMAGE_TYPES:
            raise HTTPException(status_code=422, detail=PAGE_NOT_IMAGE)
        # A missing origin (not started through the World API) fails too.
        if media.upload_legacy_id != access.legacy_id:
            raise HTTPException(status_code=422, detail=PAGE_WRONG_ORIGIN)
    if await _shared_media_ids(db, media_ids):
        raise HTTPException(status_code=422, detail=PAGE_ALREADY_SHARED)


async def _validate_illustrations(
    db: AsyncSession, access: KnowledgeAccess, media_ids: Sequence[UUID]
) -> None:
    """422 unless the member may attach each photo to a story in this legacy.

    The attach rule for a story that does not exist yet
    (``media_attach_refusal``, photo-intake D7), as an ``illustration``. A
    missing id and a photo the member may not read get the same answer, and
    capture material is never an illustration. Reads only, so a refusal writes
    nothing.
    """
    for media_id in media_ids:
        media = await db.get(Media, media_id)
        refusal = (
            MEDIA_NOT_ATTACHABLE
            if media is None
            else await media_attach_refusal(
                db, media, access.user_id, [access.legacy_id], role=ROLE_ILLUSTRATION
            )
        )
        if (
            refusal is None
            and media is not None
            and await is_capture_source(db, media.id)
        ):
            refusal = MEDIA_NOT_ATTACHABLE
        if refusal is not None:
            raise HTTPException(status_code=422, detail=refusal)


async def create_capture(
    db: AsyncSession,
    access: KnowledgeAccess,
    data: WorldCaptureCreate | RecordingCaptureCreate,
) -> WorldCapture:
    """Create a capture and queue its reading in one transaction.

    Raises 403 below ``advocate``, 422 for a refused page or question and 429
    over the rate limit; none of them writes anything.
    """
    require_contributor(access)
    user_id = access.user_id
    legacy_id = access.legacy_id
    recording = isinstance(data, RecordingCaptureCreate)
    media_ids = (
        [data.media_id]
        if isinstance(data, RecordingCaptureCreate)
        else list(data.media_ids)
    )

    with tracer.start_as_current_span("capture.create") as span:
        span.set_attribute("capture.kind", data.kind)
        span.set_attribute("page_count", len(media_ids))
        span.set_attribute("legacy_id", str(legacy_id))

        consent = None
        if recording:
            item = await db.get(Media, media_ids[0], with_for_update=True)
            if (
                not item
                or item.owner_id != user_id
                or item.upload_legacy_id != legacy_id
                or not item.confirmed_at
                or not item.content_type.startswith("audio/")
                or not item.duration_ms
                or item.from_capture
                or await _shared_media_ids(db, media_ids)
            ):
                raise HTTPException(422, "This recording is not available.")
            consent = item.consent
            if (
                not consent
                or consent.get("basis") not in ("knows", "deceased")
                or consent.get("confirmed_by") != str(user_id)
                or not consent.get("confirmed_at")
            ):
                raise HTTPException(422, "Please confirm the recording first.")
        else:
            await _validate_pages(db, access, media_ids)

        illustration_ids: list[str] = []
        if isinstance(data, RecordingCaptureCreate):
            await _validate_illustrations(db, access, data.illustrations)
            illustration_ids = [str(media_id) for media_id in data.illustrations]

        question_text: str | None = None
        if data.question_id is not None:
            question = await find_open_question(db, access, data.question_id)
            if question is None:
                raise HTTPException(status_code=422, detail=QUESTION_NOT_OPEN)
            question_text = question.text
        # Held as plain values: the rate limit commits the session.
        teller_choice = (
            data.teller.model_dump(mode="json") if data.teller is not None else None
        )

        if consent and teller_choice and teller_choice["kind"] != "member":
            teller_choice["confirmation"] = consent["basis"]
        await enforce_capture_limit(db, user_id, commit=not recording)

        capture_id = uuid4()
        try:
            capture = Capture(
                id=capture_id,
                legacy_id=legacy_id,
                user_id=user_id,
                kind=data.kind,
                transcript_status="pending" if recording else None,
                status=STATUS_PENDING,
                teller_choice=teller_choice,
                illustration_media_ids=illustration_ids or None,
                question_id=data.question_id,
                question_text=question_text,
            )
            db.add(capture)
            await db.flush()
            db.add_all(
                CaptureMedia(capture_id=capture_id, media_id=media_id, position=index)
                for index, media_id in enumerate(media_ids)
            )
            await mark_capture_sources(db, media_ids)
            job = await enqueue(
                db,
                "audio.transcribe" if capture.kind == "recording" else PAGE_READ_KIND,
                {"capture_id": capture_id},
                user_id=user_id,
                legacy_id=legacy_id,
                dedupe_key=f"capture:{capture_id}:create",
            )
            capture.job_id = job.id
            await db.commit()
        except BaseException:
            await db.rollback()
            raise

        span.set_attribute("capture.id", str(capture_id))
        span.set_attribute("job.id", str(job.id))
    CAPTURES_TOTAL.labels(kind=data.kind, outcome=OUTCOME_CREATED).inc()
    logger.info(
        "capture.created",
        extra={
            "capture_id": str(capture_id),
            "legacy_id": str(legacy_id),
            "user_id": str(user_id),
            "job_id": str(job.id),
            "kind": data.kind,
            "page_count": len(media_ids),
            "question_id": data.question_id,
        },
    )
    return (await capture_views(db, [capture]))[0]


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------


async def get_own_capture(
    db: AsyncSession, access: KnowledgeAccess, capture_id: UUID
) -> Capture:
    """The caller's own capture in this legacy, or 404 (the same for anyone
    else's and for one that does not exist)."""
    capture = (
        await db.execute(
            select(Capture)
            .where(
                Capture.id == capture_id,
                Capture.user_id == access.user_id,
                Capture.legacy_id == access.legacy_id,
            )
            # Never a stale copy: status decides what the member may do next.
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if capture is None:
        raise HTTPException(status_code=404, detail=CAPTURE_NOT_FOUND)
    return capture


async def list_own_captures(
    db: AsyncSession,
    access: KnowledgeAccess,
    *,
    open_only: bool,
    story_id: UUID | None = None,
) -> list[Capture]:
    """The caller's captures in the legacy, newest first, at most 20.

    ``open_only`` leaves out captures that have become a draft (``ready``).
    ``story_id`` narrows the list to the capture that made that story: at most
    one, and never another member's, since the caller's own filter still applies.
    """
    stmt = select(Capture).where(
        Capture.user_id == access.user_id, Capture.legacy_id == access.legacy_id
    )
    if open_only:
        stmt = stmt.where(Capture.status != STATUS_READY)
    if story_id is not None:
        stmt = stmt.where(Capture.story_id == story_id)
    stmt = stmt.order_by(Capture.created_at.desc(), Capture.id.desc()).limit(MAX_LISTED)
    return list((await db.execute(stmt)).scalars().all())


async def capture_views(
    db: AsyncSession, captures: Sequence[Capture]
) -> list[WorldCapture]:
    """The response for each capture, in the given order, with two queries."""
    if not captures:
        return []
    ids = [capture.id for capture in captures]
    page_rows = (
        await db.execute(
            select(CaptureMedia)
            .where(CaptureMedia.capture_id.in_(ids))
            .order_by(CaptureMedia.capture_id, CaptureMedia.position)
        )
    ).scalars()
    pages: dict[UUID, list[WorldCapturePage]] = {capture_id: [] for capture_id in ids}
    for row in page_rows:
        pages[row.capture_id].append(
            WorldCapturePage(media_id=row.media_id, position=row.position)
        )

    # Only a waiting capture shows a reason, from its current job.
    waiting_jobs = [
        capture.job_id
        for capture in captures
        if capture.status == STATUS_WAITING and capture.job_id is not None
    ]
    reasons: dict[UUID, str | None] = {}
    if waiting_jobs:
        rows = await db.execute(
            select(Job.id, Job.wait_reason).where(Job.id.in_(waiting_jobs))
        )
        reasons = {job_id: reason for job_id, reason in rows.all()}

    views: list[WorldCapture] = []
    for capture in captures:
        reason = reasons.get(capture.job_id) if capture.job_id else None
        views.append(
            WorldCapture(
                id=capture.id,
                kind=capture.kind,  # type: ignore[arg-type]
                status=capture.status,  # type: ignore[arg-type]
                pages=pages[capture.id],
                transcript=TranscriptState.model_validate(
                    {
                        "status": capture.transcript_status,
                        "reason": {
                            "failed": "We couldn’t write down the recording. You can try again.",
                            "unavailable": "Transcription is not available here.",
                        }.get(capture.transcript_status),
                    }
                )
                if capture.transcript_status
                else None,
                story_id=capture.story_id,
                question_id=capture.question_id,
                waiting_reason=(
                    "no_provider"
                    if capture.status == STATUS_WAITING and reason == WAIT_NO_PROVIDER
                    else None
                ),
                can_write_myself=capture.kind == "page"
                and capture.status in (STATUS_WAITING, STATUS_FAILED),
                can_retry=_retryable(capture),
                created_at=capture.created_at,
                updated_at=capture.updated_at,
            )
        )
    return views


# ---------------------------------------------------------------------------
# Retry
# ---------------------------------------------------------------------------


def _retryable(capture: Capture) -> bool:
    return capture.status == STATUS_FAILED or (
        capture.status == STATUS_READY
        and capture.transcript_status == "failed"
        and capture.story_id is not None
    )


async def _locked_failed_capture(db: AsyncSession, capture_id: UUID) -> Capture:
    """The capture's current row, locked, or 409 unless it is ``failed``."""
    capture = (
        await db.execute(
            select(Capture)
            .where(Capture.id == capture_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if capture is None:
        raise HTTPException(status_code=404, detail=CAPTURE_NOT_FOUND)
    if not _retryable(capture):
        raise HTTPException(status_code=409, detail=CAPTURE_NOT_FAILED)
    return capture


async def retry_capture(
    db: AsyncSession, access: KnowledgeAccess, capture_id: UUID
) -> WorldCapture:
    """Start a fresh reading of a failed capture.

    409 unless the capture is ``failed`` (nothing is counted or changed then).
    Otherwise the retry counts against the ``capture`` limit (429), a new
    ``page.read`` job is queued with fresh attempts and a key counting the
    earlier retries, the capture points at it and becomes ``pending``. Derived
    text already written stays, so only unread pages are read again.
    """
    require_contributor(access)
    with tracer.start_as_current_span("capture.retry") as span:
        capture = await get_own_capture(db, access, capture_id)
        span.set_attribute("capture.id", str(capture.id))
        span.set_attribute("capture.kind", capture.kind)
        if not _retryable(capture):
            raise HTTPException(status_code=409, detail=CAPTURE_NOT_FAILED)
        kind = capture.kind
        user_id = access.user_id
        legacy_id = access.legacy_id

        try:
            # Locked and re-checked: the state may have moved since the read.
            # The limit is counted after that check and committed with the
            # retry, so a retry refused as 409 never uses up quota.
            capture = await _locked_failed_capture(db, capture_id)
            await enforce_capture_limit(db, user_id, commit=False)
            earlier = await db.scalar(
                select(func.count(Job.id)).where(
                    Job.dedupe_key.like(f"capture:{capture_id}:retry:%")
                )
            )
            attempt = int(earlier or 0) + 1
            job = await enqueue(
                db,
                "audio.transcribe" if capture.kind == "recording" else PAGE_READ_KIND,
                {"capture_id": capture_id},
                user_id=user_id,
                legacy_id=legacy_id,
                dedupe_key=f"capture:{capture_id}:retry:{attempt}",
            )
            capture.job_id = job.id
            capture.status = STATUS_PENDING
            if capture.kind == "recording":
                capture.transcript_status = "pending"
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
        span.set_attribute("job.id", str(job.id))
        span.set_attribute("retry", attempt)
    CAPTURES_TOTAL.labels(kind=kind, outcome=OUTCOME_RETRIED).inc()
    logger.info(
        "capture.retried",
        extra={
            "capture_id": str(capture_id),
            "legacy_id": str(legacy_id),
            "user_id": str(user_id),
            "job_id": str(job.id),
            "retry": attempt,
        },
    )
    return (await capture_views(db, [capture]))[0]


# ---------------------------------------------------------------------------
# Draft by hand
# ---------------------------------------------------------------------------


async def draft_own_capture(
    db: AsyncSession, access: KnowledgeAccess, capture_id: UUID
) -> WorldCapture:
    """ "Write it myself": turn a ``waiting`` or ``failed`` capture into a draft.

    The reading is cancelled and the draft carries the pages as sources with an
    empty body (or only the question quote). Any other state answers 409; a
    member who can no longer contribute, 403.
    """
    require_contributor(access)
    capture = await get_own_capture(db, access, capture_id)
    try:
        await draft_by_hand(db, capture)
    except CaptureStateError as exc:
        raise HTTPException(status_code=409, detail=CAPTURE_NOT_DRAFTABLE) from exc
    except CaptureNotAllowedError as exc:
        raise HTTPException(status_code=403, detail=CONTRIBUTE_FORBIDDEN) from exc
    except CaptureWithdrawnError as exc:
        raise HTTPException(status_code=404, detail=CAPTURE_NOT_FOUND) from exc
    except CaptureDraftError as exc:
        raise HTTPException(status_code=422, detail=DRAFT_REFUSED) from exc
    current = await db.get(Capture, capture_id, populate_existing=True)
    if current is None:  # pragma: no cover - deleted right after its draft
        raise HTTPException(status_code=404, detail=CAPTURE_NOT_FOUND)
    return (await capture_views(db, [current]))[0]
