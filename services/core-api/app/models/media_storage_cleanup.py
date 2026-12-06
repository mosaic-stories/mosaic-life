"""Durable cleanup work for a media file in storage.

A row is written in the same transaction that deletes media records (account
deletion or an individual withdrawal), so the work survives a crash between
the commit and the storage call. The row is removed once the object is
deleted or confirmed absent; a failed attempt leaves it for retry.

The table has no foreign keys on purpose: it must outlive both the media row
and its owner. ``storage_path`` is unique, so enqueueing the same key again is
a no-op. See the ``story-attachments`` OpenSpec change (D8).
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base


class MediaStorageCleanup(Base):
    """One storage object still to be removed."""

    __tablename__ = "media_storage_cleanup"
    __table_args__ = (
        UniqueConstraint("storage_path", name="uq_media_storage_cleanup_storage_path"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    # Same width as media.storage_path. A copy, not a reference.
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<MediaStorageCleanup(id={self.id}, attempts={self.attempts})>"
