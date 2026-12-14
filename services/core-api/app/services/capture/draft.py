"""The draft step: turn a capture's derived text into an author-only draft.

``make_draft`` is shared by every capture kind (``page-to-story`` design D7):

1. **Load.** A capture that already has a draft returns it (idempotent).
   Otherwise its derived texts are loaded in page or part order, and the read
   transaction is committed, so no transaction is held across the strategy.
2. **Tidy.** ``await tidy(texts)`` gives the body and any model usage.
3. **Write, in one transaction.** The capture row is locked and re-read. The
   member's contributor access is checked again. The story is created as a
   ``private`` draft in the capture's legacy (with the question quote when
   one is given) and marked ``from_capture`` with its pages (capture
   provenance, design D9), the pages are attached as ``source`` in order,
   the teller choice is applied (a refusal leaves no teller), the strategy's
   usage is written, the question is recorded ``answered`` when still open, and the
   capture becomes ``ready`` with its ``story_id``. ``before_commit`` runs
   last, so a job handler can assert its lease inside the transaction.
4. **Index.** After commit, the story is indexed as the create route does.

``draft_by_hand`` is "write it myself": from ``waiting`` or ``failed`` only, it
cancels the capture's job and makes the draft with ``empty_tidy`` in the same
write transaction, setting ``drafted_by_hand``.

Errors are typed so callers can map them: ``CaptureNotAllowedError`` (the
member can no longer contribute; a job fails the capture as ``not_allowed``),
``CaptureWithdrawnError`` (the capture or one of its pages is gone; nothing is
written) and ``CaptureStateError`` (the capture is not in a state the action
allows; a route answers 409).

Page text, derived text and the question text are never logged.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from uuid import UUID

from fastapi import HTTPException
from opentelemetry import trace
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ...database import get_db_for_background
from ...models.capture import (
    KIND_PAGE,
    STATUS_FAILED,
    STATUS_READY,
    STATUS_WAITING,
    Capture,
    CaptureMedia,
)
from ...models.derived_text import KIND_TRANSCRIPTION, DerivedText
from ...models.job import (
    STATUS_CANCELLED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_WAITING as JOB_STATUS_WAITING,
    Job,
)
from ...models.media import Media
from ...models.story import Story
from ...models.story_attachment import ROLE_ILLUSTRATION, ROLE_SOURCE
from ...schemas.associations import LegacyAssociationCreate
from ...schemas.story import StoryCreate
from ...schemas.teller import MemberTellerChoice, TellerChoice
from ..ai_usage import record_usage
from ..attachments import attach
from ..capture_rules import mark_capture_sources
from ..ingestion import index_story_chunks
from ..knowledge_read import KnowledgeAccess, require_knowledge_access
from ..questions.read import find_open_question
from ..questions.responses import upsert_response
from ..story import add_story
from ..teller import member_person, resolve_teller, visible_people
from .metrics import OUTCOME_DRAFTED_BY_HAND, OUTCOME_READY, CAPTURES_TOTAL
from .tidy import TidyStrategy, empty_tidy

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.capture")

# The derived text each capture kind drafts from.
DRAFT_TEXT_KIND: dict[str, str] = {
    KIND_PAGE: KIND_TRANSCRIPTION,
    "recording": "transcript",
}

# "Write it myself" is offered only while reading is held up or has failed.
HAND_DRAFT_STATUSES = (STATUS_WAITING, STATUS_FAILED)

# A job still able to run (or be re-queued) is cancelled by "write it myself".
_LIVE_JOB_STATUSES = (STATUS_QUEUED, STATUS_RUNNING, JOB_STATUS_WAITING)

_TELLER_CHOICE: TypeAdapter[TellerChoice] = TypeAdapter(TellerChoice)

BeforeCommit = Callable[[AsyncSession], Awaitable[None]]


class CaptureDraftError(Exception):
    """The draft cannot be made; nothing was written."""

    reason = "draft_refused"


class CaptureNotAllowedError(CaptureDraftError):
    """The member may no longer add stories to the capture's legacy."""

    reason = "not_allowed"


class CaptureWithdrawnError(CaptureDraftError):
    """The capture, or one of its pages, no longer exists."""

    reason = "withdrawn"


class CaptureStateError(CaptureDraftError):
    """The capture is not in a state that allows the action (409)."""

    reason = "conflict"


def question_quote(text: str) -> str:
    """The question as a Markdown quote and a blank line, as "Write about it"
    seeds the edit page (``> {text}\\n\\n``). Each line is quoted, so a
    multi-line question stays inside the quote.
    """
    lines = text.strip().splitlines() or [""]
    return "\n".join(f"> {line}".rstrip() for line in lines) + "\n\n"


async def _locked_capture(db: AsyncSession, capture_id: UUID) -> Capture | None:
    """The capture's current row, locked for this transaction (PostgreSQL)."""
    return (
        await db.execute(
            select(Capture)
            .where(Capture.id == capture_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _pages(db: AsyncSession, capture_id: UUID) -> list[Media]:
    """The capture's media that still exists, in page or part order."""
    rows = await db.execute(
        select(Media)
        .join(CaptureMedia, CaptureMedia.media_id == Media.id)
        .where(CaptureMedia.capture_id == capture_id)
        .order_by(CaptureMedia.position)
    )
    return list(rows.scalars().all())


async def _texts(db: AsyncSession, kind: str, media_ids: list[UUID]) -> list[str]:
    """Each page's derived text of the capture kind's text kind, in order.

    A page without one adds nothing.
    """
    text_kind = DRAFT_TEXT_KIND.get(kind)
    if text_kind is None:
        raise CaptureDraftError(f"no derived text kind for capture kind {kind!r}")
    rows = await db.execute(
        select(DerivedText.media_id, DerivedText.text).where(
            DerivedText.media_id.in_(media_ids), DerivedText.kind == text_kind
        )
    )
    by_media = {media_id: text for media_id, text in rows.all()}
    return [by_media[media_id] for media_id in media_ids if media_id in by_media]


async def _existing_draft(db: AsyncSession, capture: Capture) -> Story | None:
    if capture.story_id is None:
        return None
    return await db.get(Story, capture.story_id)


async def _contributor_access(db: AsyncSession, capture: Capture) -> KnowledgeAccess:
    """The member's standing in the capture's legacy, or ``CaptureNotAllowed``."""
    try:
        access = await require_knowledge_access(
            db, legacy_id=capture.legacy_id, user_id=capture.user_id
        )
    except HTTPException as exc:
        raise CaptureNotAllowedError("not a member of the legacy") from exc
    if not access.can_review:
        raise CaptureNotAllowedError("role below advocate")
    return access


def _teller_choice(capture: Capture) -> TellerChoice | None:
    """The capture's stored choice, or ``None`` when absent or not valid."""
    if capture.teller_choice is None:
        return None
    try:
        return _TELLER_CHOICE.validate_python(capture.teller_choice)
    except ValidationError:
        return None


async def _link_named_member(db: AsyncSession, capture: Capture) -> None:
    """Create a named member's person record before the story is added.

    ``member_person`` creates the record inside a savepoint, and releasing a
    savepoint appends the transaction's noted World changes early. Linking the
    member first, while nothing is noted yet, keeps ``story.created`` noted
    until the draft commits. Only a member the author could name is linked
    (``resolve_teller`` repeats the check), so a refused choice writes nothing.
    """
    choice = _teller_choice(capture)
    if not isinstance(choice, MemberTellerChoice):
        return
    people = await visible_people(db, capture.user_id, capture.legacy_id)
    if any(
        person.user_id == choice.user_id and person.kind in ("member", "subject")
        for person in people
    ):
        await member_person(db, choice.user_id, capture.user_id)


async def _attach_illustrations(
    db: AsyncSession, story: Story, capture: Capture
) -> int:
    """Attach the photos a recording capture named, in order; returns how many
    were skipped (photo-intake D9).

    Each goes through ``attach()`` as an ``illustration`` after the sources. A
    photo that is gone, or that the member may no longer attach, is skipped and
    counted: a photo never fails the capture. ``attach`` refuses before it
    writes, so a skipped photo leaves nothing behind (no savepoint, which would
    release the transaction's noted World changes early).
    """
    skipped = 0
    for raw in capture.illustration_media_ids or []:
        try:
            media = await db.get(Media, UUID(str(raw)))
        except ValueError:
            media = None
        if media is None:
            skipped += 1
            continue
        try:
            await attach(
                db, story, media, ROLE_ILLUSTRATION, None, None, capture.user_id
            )
        except HTTPException:
            skipped += 1
    return skipped


async def _apply_teller(db: AsyncSession, story: Story, capture: Capture) -> None:
    """Apply the capture's teller choice; a refusal leaves no teller (D9).

    ``teller_choice`` null means the author told it, which is a new story's
    state already. ``resolve_teller`` refuses before it writes anything (its
    contract), so a refusal is caught without a savepoint. A savepoint would
    release the transaction's noted World changes early (``world_changes``
    records them on every commit event).
    """
    if capture.teller_choice is None:
        return
    try:
        choice = _TELLER_CHOICE.validate_python(capture.teller_choice)
    except ValidationError:
        logger.warning(
            "capture.teller_refused",
            extra={
                "capture_id": str(capture.id),
                "story_id": str(story.id),
                "reason": "invalid_choice",
            },
        )
        return
    try:
        await resolve_teller(db, story, capture.user_id, choice)
    except HTTPException as exc:
        logger.info(
            "capture.teller_refused",
            extra={
                "capture_id": str(capture.id),
                "story_id": str(story.id),
                "teller_kind": choice.kind,
                "status": exc.status_code,
            },
        )


async def _cancel_job(db: AsyncSession, job_id: UUID | None) -> None:
    """Cancel the capture's job if it can still run; a no-op otherwise.

    A worker still running it loses its lease: its heartbeat and outcome find
    the job no longer ``running`` and write nothing.
    """
    if job_id is None:
        return
    await db.execute(
        update(Job)
        .where(Job.id == job_id, Job.status.in_(_LIVE_JOB_STATUSES))
        .values(
            status=STATUS_CANCELLED,
            locked_by=None,
            locked_at=None,
            wait_reason=None,
            finished_at=func.now(),
            updated_at=func.now(),
        )
        .execution_options(synchronize_session=False)
    )


async def _index(story: Story, legacy_id: UUID, content: str) -> None:
    """Index the new draft as the story create route does. Never raises."""
    try:
        async for bg_db in get_db_for_background():
            await index_story_chunks(
                db=bg_db,
                story_id=story.id,
                content=content,
                legacy_id=legacy_id,
                visibility=story.visibility,
                author_id=story.author_id,
                user_id=story.author_id,
                story_title=story.title,
            )
    except Exception as exc:
        logger.error(
            "background_indexing_failed",
            extra={"story_id": str(story.id), "error": str(exc)},
            exc_info=True,
        )


async def _draft(
    db: AsyncSession,
    capture: Capture,
    *,
    tidy: TidyStrategy,
    question_id: str | None,
    before_commit: BeforeCommit | None,
    by_hand: bool,
) -> Story:
    capture_id = capture.id
    with tracer.start_as_current_span("capture.draft") as span:
        span.set_attribute("capture.id", str(capture_id))
        span.set_attribute("capture.by_hand", by_hand)

        # 1. Load, then end the read transaction before the strategy runs.
        try:
            current = await _locked_capture(db, capture_id)
            if current is None:
                raise CaptureWithdrawnError("capture no longer exists")
            if by_hand and current.status not in HAND_DRAFT_STATUSES:
                raise CaptureStateError(f"capture is {current.status}")
            existing = await _existing_draft(db, current)
            if existing is not None:
                await db.commit()
                span.set_attribute("capture.existing_draft", True)
                return existing
            if current.status == STATUS_READY:
                # Its draft was deleted: a capture makes at most one draft.
                raise CaptureStateError("capture already made its draft")
            pages = await _pages(db, capture_id)
            if not pages:
                raise CaptureWithdrawnError("capture has no pages")
            page_ids = [media.id for media in pages]
            texts = await _texts(db, current.kind, page_ids)
            await db.commit()
        except BaseException:
            await db.rollback()
            raise

        # 2. Tidy, with no transaction open.
        result = await tidy(texts)

        # 3. Write, in one transaction.
        try:
            current = await _locked_capture(db, capture_id)
            if current is None:
                raise CaptureWithdrawnError("capture no longer exists")
            if by_hand and current.status not in HAND_DRAFT_STATUSES:
                raise CaptureStateError(f"capture is {current.status}")
            existing = await _existing_draft(db, current)
            if existing is not None:
                # Another call made the draft while this one tidied.
                await db.commit()
                span.set_attribute("capture.existing_draft", True)
                return existing
            if current.status == STATUS_READY:
                raise CaptureStateError("capture already made its draft")
            pages = await _pages(db, capture_id)
            if [media.id for media in pages] != page_ids:
                # A page was withdrawn while the text was tidied; its text
                # must not reach a story.
                raise CaptureWithdrawnError("a page of the capture was withdrawn")

            user_id = current.user_id
            legacy_id = current.legacy_id
            access = await _contributor_access(db, current)
            question_open = (
                question_id is not None
                and await find_open_question(db, access, question_id) is not None
            )

            body = result.text
            if question_id is not None and current.question_text:
                body = question_quote(current.question_text) + body

            await _link_named_member(db, current)

            try:
                added = await add_story(
                    db,
                    user_id,
                    StoryCreate(
                        title=None,
                        content=body,
                        visibility="private",
                        status="draft",
                        legacies=[
                            LegacyAssociationCreate(
                                legacy_id=legacy_id, role="primary", position=0
                            )
                        ],
                    ),
                )
                story = added.story
                # Capture provenance (D9), in the draft's transaction and for
                # hand drafts too: never cleared, so the sharing policy holds
                # after the sources are detached or the capture is deleted.
                story.from_capture = True
                await mark_capture_sources(db, page_ids)
                await db.flush()
                for position, media in enumerate(pages):
                    await attach(db, story, media, ROLE_SOURCE, position, None, user_id)
                skipped = await _attach_illustrations(db, story, current)
            except HTTPException as exc:
                if exc.status_code in (403, 404):
                    raise CaptureNotAllowedError(str(exc.detail)) from exc
                raise CaptureDraftError(str(exc.detail)) from exc

            if skipped:
                logger.info(
                    "capture.illustrations_skipped",
                    extra={
                        "capture_id": str(capture_id),
                        "story_id": str(story.id),
                        "skipped": skipped,
                    },
                )
            await _apply_teller(db, story, current)
            if (
                current.kind == "recording"
                and story.teller_confirmation
                and pages[0].consent
            ):
                from datetime import datetime

                story.teller_confirmed_at = datetime.fromisoformat(
                    str(pages[0].consent["confirmed_at"])
                )
                story.teller_confirmed_by = current.user_id

            for record in result.usage:
                record_usage(db, **asdict(record))

            if question_open and question_id is not None:
                await upsert_response(
                    db,
                    user_id=user_id,
                    legacy_id=legacy_id,
                    question_key=question_id,
                    response="answered",
                    story_id=story.id,
                )

            if by_hand:
                await _cancel_job(db, current.job_id)
                current.drafted_by_hand = True
            current.status = STATUS_READY
            current.story_id = story.id

            if before_commit is not None:
                await before_commit(db)
            await db.commit()
        except BaseException:
            await db.rollback()
            raise

        span.set_attribute("story_id", str(story.id))
        span.set_attribute("question_answered", question_open)
        CAPTURES_TOTAL.labels(
            kind=current.kind,
            outcome=OUTCOME_DRAFTED_BY_HAND if by_hand else OUTCOME_READY,
        ).inc()
        logger.info(
            "capture.drafted_by_hand" if by_hand else "capture.ready",
            extra={
                "capture_id": str(capture_id),
                "story_id": str(story.id),
                "legacy_id": str(legacy_id),
                "user_id": str(user_id),
                "job_id": str(current.job_id) if current.job_id else None,
            },
        )

    # 4. Index, after commit, as for a typed draft.
    await _index(story, legacy_id, body)
    return story


async def make_draft(
    db: AsyncSession,
    capture: Capture,
    *,
    tidy: TidyStrategy,
    question_id: str | None = None,
    before_commit: BeforeCommit | None = None,
) -> Story:
    """Make the capture's draft, or return the one it already has.

    Commits twice: once after loading the derived texts (before ``tidy``
    runs) and once after the write transaction. ``before_commit(db)`` is
    awaited inside the write transaction just before its commit; raising
    there rolls the whole draft back (a job handler asserts its lease there).

    Raises:
        CaptureNotAllowedError: the member can no longer contribute.
        CaptureWithdrawnError: the capture or one of its pages is gone.
        CaptureStateError: the capture's draft was made and then deleted.
        CaptureDraftError: another refusal by the story or attach rules.
    """
    return await _draft(
        db,
        capture,
        tidy=tidy,
        question_id=question_id,
        before_commit=before_commit,
        by_hand=False,
    )


async def draft_by_hand(db: AsyncSession, capture: Capture) -> Story:
    """ "Write it myself": cancel the reading and draft with an empty body.

    Allowed only from ``waiting`` or ``failed`` (checked again under the row
    lock in the write transaction). The draft carries the pages as sources and,
    when the capture answers a question, only the question quote. The job is
    cancelled and ``drafted_by_hand`` set in the draft's transaction.

    Raises:
        CaptureStateError: the capture is in any other state (a route's 409).
        CaptureNotAllowedError, CaptureWithdrawnError: as for ``make_draft``.
    """
    return await _draft(
        db,
        capture,
        tidy=empty_tidy,
        question_id=capture.question_id,
        before_commit=None,
        by_hand=True,
    )
