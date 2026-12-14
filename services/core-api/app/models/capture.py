"""A capture: a member's pages (or, later, recordings) on their way to a story.

``status`` follows the capture's job. The draft it makes is a normal story;
``story_id`` is set to ``ready`` in the transaction that creates it. Media is
held in ``capture_media`` in page or part order. See the ``page-to-story``
OpenSpec change (design D7).
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base

# JSONB on PostgreSQL, plain JSON elsewhere (the unit-test database is SQLite).
_Json = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")

KIND_PAGE = "page"
KIND_RECORDING = "recording"
CAPTURE_KINDS = (KIND_PAGE, KIND_RECORDING)

STATUS_PENDING = "pending"
STATUS_WORKING = "working"
STATUS_WAITING = "waiting"
STATUS_READY = "ready"
STATUS_FAILED = "failed"
CAPTURE_STATUSES = (
    STATUS_PENDING,
    STATUS_WORKING,
    STATUS_WAITING,
    STATUS_READY,
    STATUS_FAILED,
)

QUESTION_ID_MAX_LENGTH = 32


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class Capture(Base):
    """One capture of a kind, by one member, into one legacy."""

    __tablename__ = "captures"
    __table_args__ = (
        CheckConstraint(_in("kind", CAPTURE_KINDS), name="ck_captures_kind"),
        CheckConstraint(_in("status", CAPTURE_STATUSES), name="ck_captures_status"),
        # Serve the cascades and SET NULL when a legacy, member or story goes,
        # and the member's list of captures.
        Index("ix_captures_user_id", "user_id"),
        Index("ix_captures_legacy_id", "legacy_id"),
        Index("ix_captures_story_id", "story_id"),
    )
    # Fetch server defaults (created_at, ...) on insert, so reading them after a
    # flush needs no lazy load (which an AsyncSession refuses).
    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    legacy_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("legacies.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    transcript_status: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=STATUS_PENDING,
        server_default=STATUS_PENDING,
    )
    # The draft this capture made. The story outlives the capture record.
    story_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="SET NULL"),
        nullable=True,
    )
    # The story-told-by teller choice, stored only once that change has shipped.
    teller_choice: Mapped[dict[str, Any] | None] = mapped_column(_Json, nullable=True)
    # The question this capture answers, with its text as shown when it was made.
    question_id: Mapped[str | None] = mapped_column(
        String(QUESTION_ID_MAX_LENGTH), nullable=True
    )
    question_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Photos a recording capture names, as a JSON list of media ids in order
    # (photo-intake D9). Attached as illustrations when the draft is made.
    illustration_media_ids: Mapped[list[str] | None] = mapped_column(
        _Json, nullable=True
    )
    # The current job, for diagnosis and status (no foreign key).
    job_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    drafted_by_hand: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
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

    def __repr__(self) -> str:
        return f"<Capture(id={self.id}, kind={self.kind}, status={self.status})>"


class CaptureMedia(Base):
    """One media item of a capture, in page or part order."""

    __tablename__ = "capture_media"
    __table_args__ = (
        # The primary key serves lookups by capture. This serves the cascade
        # when media is deleted.
        Index("ix_capture_media_media_id", "media_id"),
    )

    capture_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("captures.id", ondelete="CASCADE"),
        primary_key=True,
    )
    media_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("media.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # 0-based reading order.
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    def __repr__(self) -> str:
        return (
            f"<CaptureMedia(capture_id={self.capture_id}, media_id={self.media_id}, "
            f"position={self.position})>"
        )
