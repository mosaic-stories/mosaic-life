"""Queue photo.details for existing images (photo-intake D4, task 3.3).

One ``photo.details`` job per confirmed image whose file has not been read
(``details_read_at`` null), so the worker strips location from photos uploaded
before the job existed. The row mirrors what ``app.jobs.enqueue`` writes for
``queue_photo_details``: the kind's priority (50) and ``max_attempts`` (5), the
payload ``{"media_id": ...}``, the media owner as ``user_id``, no legacy, and
the dedupe key ``photo.details:{media_id}``. ``ON CONFLICT DO NOTHING`` against
the partial unique index skips images that already have a job, so the insert
can run any number of times.

Only confirmed uploads are queued: a job finished on a pending upload would
hold the dedupe key, and the later confirm would then queue nothing. "Image"
is the test in ``app.services.photos.queue.is_image`` (an ``image/*`` content
type), so recordings are left out. ``prepared_at`` is not touched: existing
rows were backfilled to ``created_at`` by ``d4a7b2c9e105`` and stay visible to
members while their job waits.

The SQL is kept in module constants so a PostgreSQL test can run it directly.
"""

from alembic import op

revision = "e5b8c3d0f216"
down_revision = "d4a7b2c9e105"
branch_labels = None
depends_on = None

QUEUE_EXISTING_IMAGES_SQL = """
    INSERT INTO jobs (
        id, kind, status, priority, payload, attempts, max_attempts,
        reschedules, run_after, user_id, legacy_id, dedupe_key,
        created_at, updated_at
    )
    SELECT
        gen_random_uuid(),
        'photo.details',
        'queued',
        50,
        jsonb_build_object('media_id', m.id::text),
        0,
        5,
        0,
        now(),
        m.owner_id,
        NULL,
        'photo.details:' || m.id::text,
        now(),
        now()
    FROM media m
    WHERE m.confirmed_at IS NOT NULL
      AND m.details_read_at IS NULL
      AND lower(m.content_type) LIKE 'image/%'
    ORDER BY m.created_at
    ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING
"""

# Only jobs still queued, and only for images already visible to members: a
# held-back image (prepared_at null) was queued by its confirm, and deleting
# that job would leave it hidden for good.
REMOVE_QUEUED_JOBS_SQL = """
    DELETE FROM jobs j
    USING media m
    WHERE j.kind = 'photo.details'
      AND j.status = 'queued'
      AND j.dedupe_key = 'photo.details:' || m.id::text
      AND m.prepared_at IS NOT NULL
"""


def upgrade() -> None:
    op.execute(QUEUE_EXISTING_IMAGES_SQL)


def downgrade() -> None:
    op.execute(REMOVE_QUEUED_JOBS_SQL)
