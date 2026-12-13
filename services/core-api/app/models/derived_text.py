"""Text a machine made from a source (a page's reading, an audio transcript).

Kept beside the source media, one current row per kind. Nothing in ingestion,
retrieval or AI context reads this table: derived text reaches knowledge only
through a story a member writes or keeps from it. See the ``page-to-story``
OpenSpec change (design D5).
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
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base

# JSONB on PostgreSQL, plain JSON elsewhere (the unit-test database is SQLite).
_Json = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")

KIND_TRANSCRIPTION = "transcription"
KIND_TRANSCRIPT = "transcript"
KIND_DESCRIPTION = "description"
DERIVED_TEXT_KINDS = (KIND_TRANSCRIPTION, KIND_TRANSCRIPT, KIND_DESCRIPTION)


class DerivedText(Base):
    """One derived text of one kind for one media item."""

    __tablename__ = "derived_texts"
    __table_args__ = (
        CheckConstraint(
            "kind IN (" + ", ".join(f"'{k}'" for k in DERIVED_TEXT_KINDS) + ")",
            name="ck_derived_texts_kind",
        ),
        # A re-read replaces the row. This also serves lookups by media.
        UniqueConstraint("media_id", "kind", name="uq_derived_texts_media_kind"),
        # Serves the SET NULL when a requesting member is deleted.
        Index("ix_derived_texts_requested_by_user_id", "requested_by_user_id"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    media_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    language: Mapped[str | None] = mapped_column(String(35), nullable=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    # The resolved model id.
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    # The member whose action produced it. Kept, and cleared, when they go.
    requested_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # Timed audio segments: [{start_ms, end_ms, speaker, text}]. Reserved for
    # the recording-to-story change; nothing writes it yet.
    segments: Mapped[list[dict[str, Any]] | None] = mapped_column(_Json, nullable=True)
    # The job that produced it, for diagnosis only (no foreign key).
    job_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return (
            f"<DerivedText(id={self.id}, media_id={self.media_id}, kind={self.kind})>"
        )
