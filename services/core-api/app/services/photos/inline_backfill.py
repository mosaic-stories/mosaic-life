"""The one-shot ``story.inline_backfill`` job (photo-intake D10, task 7.3).

Stories saved before inline images became attachments still show photos that
have no attachment. This job walks every story by id, 200 at a time, and runs
the on-save rule on each: :func:`~app.services.photos.inline.sync_inline_attachments`,
which attaches through :func:`~app.services.attachments.attach` the inline
images the story's author could attach by hand, and notes ``story.updated`` in
the story's legacies. It only adds; it never detaches.

- **Cursor.** The payload's ``after_id`` is the last story id of the last
  committed batch (absent at the start). Each batch is one transaction: its
  attachments, their change notes and the payload's new cursor commit
  together, after the job's row is locked under this worker's lease
  (``_assert_lease``). A run that loses its lease mid-batch commits nothing,
  and the next owner redoes the same batch from the same cursor.
- **Idempotent.** An image already attached is neither attached nor counted,
  so a re-run, or a second run of a whole new job, adds nothing.
- **Pacing.** After a full batch the job reschedules itself at once
  (``ctx.reschedule(0)``), so other kinds can be claimed between batches. A
  short batch is the last one and the job succeeds. ``max_concurrent=1``, low
  priority, no provider, and no model call.

The single job row is inserted by the data migration ``a7e3c5f9b1d4`` with the
dedupe key :data:`INLINE_BACKFILL_DEDUPE_KEY`. Logs carry counts only.
"""

from __future__ import annotations

import logging
from uuid import UUID

from opentelemetry import trace
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from ...jobs import JobContext, job_kind
from ...models.job import Job
from ...models.story import Story
from ..capture.page_read import _assert_lease
from .inline import sync_inline_attachments

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.photos.inline")

INLINE_BACKFILL_KIND = "story.inline_backfill"
INLINE_BACKFILL_DEDUPE_KEY = f"{INLINE_BACKFILL_KIND}:v1"
INLINE_BACKFILL_PRIORITY = 70
BATCH_SIZE = 200
# Renew the lease this often within a batch (stories), besides the worker's
# own heartbeat.
HEARTBEAT_EVERY = 50


class InlineBackfillPayload(BaseModel):
    """Where the walk stands: stories with ids above ``after_id`` remain."""

    model_config = ConfigDict(extra="forbid")

    after_id: UUID | None = None


async def _run_batch(
    ctx: JobContext, after_id: UUID | None
) -> tuple[int, int, int, UUID | None]:
    """Sync one batch and move the cursor, in one transaction.

    Returns the number of stories walked, images attached and skipped, and the
    last story id (None when no story was left).
    """
    async with ctx.session_factory() as db:
        try:
            query = (
                select(Story)
                .options(selectinload(Story.legacy_associations))
                .order_by(Story.id)
                .limit(BATCH_SIZE)
            )
            if after_id is not None:
                query = query.where(Story.id > after_id)
            stories = list((await db.execute(query)).scalars())
            attached = skipped = 0
            for index, story in enumerate(stories, start=1):
                result = await sync_inline_attachments(db, story)
                attached += result.attached
                skipped += result.skipped
                if index % HEARTBEAT_EVERY == 0:
                    await ctx.heartbeat()
            last_id = stories[-1].id if stories else None
            # Lock the job's row last, so heartbeats (which update it from
            # another session) never wait on this transaction.
            await _assert_lease(db, ctx)
            if last_id is not None:
                await db.execute(
                    update(Job)
                    .where(Job.id == ctx.job_id)
                    .values(
                        payload=InlineBackfillPayload(after_id=last_id).model_dump(
                            mode="json"
                        )
                    )
                )
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return len(stories), attached, skipped, last_id


@job_kind(
    INLINE_BACKFILL_KIND,
    payload_model=InlineBackfillPayload,
    priority=INLINE_BACKFILL_PRIORITY,
    max_concurrent=1,
    # One reschedule per batch: room for twenty million stories.
    max_reschedules=100_000,
)
async def backfill_inline_attachments(
    ctx: JobContext, payload: InlineBackfillPayload
) -> None:
    """Attach the inline images of the next batch of stories, then reschedule."""
    with tracer.start_as_current_span("story.inline_backfill") as span:
        stories, attached, skipped, _last = await _run_batch(ctx, payload.after_id)
        span.set_attribute("stories", stories)
        span.set_attribute("attached", attached)
        span.set_attribute("skipped", skipped)
    logger.info(
        "story.inline_backfill.batch",
        extra={"stories": stories, "attached": attached, "skipped": skipped},
    )
    if stories == BATCH_SIZE:
        ctx.reschedule(0)
