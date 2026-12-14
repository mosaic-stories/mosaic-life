"""Queue the one-shot story.inline_backfill job (photo-intake D10, task 7.3).

One ``story.inline_backfill`` job, which walks every story and attaches the
inline images its author could attach by hand (see
``app.services.photos.inline_backfill``). The row mirrors what
``app.jobs.enqueue`` would write for the kind: its priority (70) and
``max_attempts`` (5), an empty payload (the walk starts at the first story),
no user or legacy, and the dedupe key ``story.inline_backfill:v1``.
``ON CONFLICT DO NOTHING`` against the partial unique index makes the insert
safe to run again: the row stays once the job has run, so it is never queued
twice.

The downgrade deletes only that job, and only while it is still queued. A job
that has run or is running is left alone, and the attachments it made stay
(they can be detached like any other).

The SQL is kept in module constants so a PostgreSQL test can run it directly.
"""

from alembic import op

revision = "a7e3c5f9b1d4"
down_revision = "f6c9d4e1a327"
branch_labels = None
depends_on = None

QUEUE_INLINE_BACKFILL_SQL = """
    INSERT INTO jobs (
        id, kind, status, priority, payload, attempts, max_attempts,
        reschedules, run_after, user_id, legacy_id, dedupe_key,
        created_at, updated_at
    )
    VALUES (
        gen_random_uuid(),
        'story.inline_backfill',
        'queued',
        70,
        '{}'::jsonb,
        0,
        5,
        0,
        now(),
        NULL,
        NULL,
        'story.inline_backfill:v1',
        now(),
        now()
    )
    ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING
"""

REMOVE_QUEUED_JOB_SQL = """
    DELETE FROM jobs
    WHERE kind = 'story.inline_backfill'
      AND dedupe_key = 'story.inline_backfill:v1'
      AND status = 'queued'
"""


def upgrade() -> None:
    op.execute(QUEUE_INLINE_BACKFILL_SQL)


def downgrade() -> None:
    op.execute(REMOVE_QUEUED_JOB_SQL)
