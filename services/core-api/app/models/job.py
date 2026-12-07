"""Background jobs: durable work queued in PostgreSQL and run by the worker.

A job is added to the session of the change that asks for it, so it exists only
if that change commits. Workers claim queued jobs with ``FOR UPDATE SKIP
LOCKED`` and hold them by a lease (``locked_by``/``locked_at``), not by an open
transaction. Captures and derived text keep a job's id for diagnosis only;
nothing references this table by foreign key. See the ``page-to-story``
OpenSpec change (design D1).
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base

# JSONB on PostgreSQL, plain JSON elsewhere (the unit-test database is SQLite).
_Json = JSON().with_variant(JSONB(), "postgresql")

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_WAITING = "waiting"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
JOB_STATUSES = (
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_WAITING,
    STATUS_SUCCEEDED,
    STATUS_FAILED,
    STATUS_CANCELLED,
)

WAIT_NO_PROVIDER = "no_provider"
# Reserved for the ``ai-usage-allowance`` change.
WAIT_ALLOWANCE = "allowance"
WAIT_REASONS = (WAIT_NO_PROVIDER, WAIT_ALLOWANCE)

KIND_MAX_LENGTH = 64
DEDUPE_KEY_MAX_LENGTH = 200
LOCKED_BY_MAX_LENGTH = 200
LAST_ERROR_MAX_LENGTH = 1000


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class Job(Base):
    """One unit of background work of a registered kind."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(_in("status", JOB_STATUSES), name="ck_jobs_status"),
        CheckConstraint(
            "wait_reason IS NULL OR " + _in("wait_reason", WAIT_REASONS),
            name="ck_jobs_wait_reason",
        ),
        # The claim: next queued job by priority, then due time, then age.
        Index(
            "ix_jobs_queued",
            "priority",
            "run_after",
            "created_at",
            postgresql_where=text("status = 'queued'"),
            sqlite_where=text("status = 'queued'"),
        ),
        # Per-kind concurrency counts at claim time.
        Index(
            "ix_jobs_running_kind",
            "kind",
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
        # The sweeper's expired-lease scan.
        Index(
            "ix_jobs_running_locked_at",
            "locked_at",
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
        # Enqueue returns the existing job for a key already used.
        Index(
            "uq_jobs_dedupe_key",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL"),
            sqlite_where=text("dedupe_key IS NOT NULL"),
        ),
        # Serve the cascades when a user or legacy is deleted.
        Index("ix_jobs_user_id", "user_id"),
        Index("ix_jobs_legacy_id", "legacy_id"),
    )
    # Fetch server defaults (run_after, created_at, ...) on insert, so reading
    # them after a flush needs no lazy load (which an AsyncSession refuses).
    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    kind: Mapped[str] = mapped_column(String(KIND_MAX_LENGTH), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=STATUS_QUEUED,
        server_default=STATUS_QUEUED,
    )
    # Lower runs first. Set per kind at registration; enqueue may override it.
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # Validated by the kind's payload model on enqueue and on run.
    payload: Mapped[dict[str, Any]] = mapped_column(_Json, nullable=False)
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    # Counts "run again later" results, which return their attempt.
    reschedules: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    # When a queued job may next run. Defaults to the database's now().
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Worker id ``{hostname}:{pid}:{uuid4[:8]}`` and its last heartbeat.
    locked_by: Mapped[str | None] = mapped_column(
        String(LOCKED_BY_MAX_LENGTH), nullable=True
    )
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    wait_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Short error kind and message. Never page content or derived text.
    last_error: Mapped[str | None] = mapped_column(
        String(LAST_ERROR_MAX_LENGTH), nullable=True
    )
    # Who the work is for. Null for periodic jobs.
    user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    legacy_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("legacies.id", ondelete="CASCADE"),
        nullable=True,
    )
    dedupe_key: Mapped[str | None] = mapped_column(
        String(DEDUPE_KEY_MAX_LENGTH), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def __repr__(self) -> str:
        return f"<Job(id={self.id}, kind={self.kind}, status={self.status})>"
