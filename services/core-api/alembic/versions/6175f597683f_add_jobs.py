"""add the jobs table for background work

Durable background jobs claimed by the in-process worker. Partial indexes
serve the claim (queued by priority, due time and age), per-kind concurrency
counts and the expired-lease scan (running), and a partial unique index makes
``dedupe_key`` unique where set. See the page-to-story OpenSpec change (D1).

Downgrade drops the table; queued and finished jobs are lost.

Revision ID: 6175f597683f
Revises: d7a3f1c85e62
Create Date: 2026-12-06 12:00:00.000000

"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "6175f597683f"
down_revision = "d7a3f1c85e62"
branch_labels = None
depends_on = None

STATUSES = ("queued", "running", "waiting", "succeeded", "failed", "cancelled")
WAIT_REASONS = ("no_provider", "allowance")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), server_default="queued", nullable=False),
        sa.Column("priority", sa.SmallInteger(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("reschedules", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "run_after",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_by", sa.String(200), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("wait_reason", sa.String(32), nullable=True),
        sa.Column("last_error", sa.String(1000), nullable=True),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("legacy_id", sa.UUID(), nullable=True),
        sa.Column("dedupe_key", sa.String(200), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(_in("status", STATUSES), name="ck_jobs_status"),
        sa.CheckConstraint(
            "wait_reason IS NULL OR " + _in("wait_reason", WAIT_REASONS),
            name="ck_jobs_wait_reason",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["legacy_id"], ["legacies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_jobs_queued",
        "jobs",
        ["priority", "run_after", "created_at"],
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(
        "ix_jobs_running_kind",
        "jobs",
        ["kind"],
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "ix_jobs_running_locked_at",
        "jobs",
        ["locked_at"],
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "uq_jobs_dedupe_key",
        "jobs",
        ["dedupe_key"],
        unique=True,
        postgresql_where=sa.text("dedupe_key IS NOT NULL"),
    )
    op.create_index("ix_jobs_user_id", "jobs", ["user_id"])
    op.create_index("ix_jobs_legacy_id", "jobs", ["legacy_id"])


def downgrade() -> None:
    op.drop_table("jobs")
