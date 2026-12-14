"""A media item attached to a story, with a role, a position and an optional range.

Each media item is attached to a story at most once. Attaching never adds the
item to a legacy's gallery. Only the author attaches: their own confirmed media,
or another member's gallery photo as an illustration (``photo-intake`` D7).
``added_by`` is the attaching user, and the media read rule counts only
attachments whose ``added_by`` is the media's owner. See the
``story-attachments`` OpenSpec change (D1, D2).
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base

# JSONB on PostgreSQL, plain JSON elsewhere (the unit-test database is SQLite).
# none_as_null stores Python None as SQL NULL, not the JSON value ``null``, which
# the range object check would reject.
_Json = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")

ROLE_SOURCE = "source"
ROLE_ILLUSTRATION = "illustration"
ATTACHMENT_ROLES = (ROLE_SOURCE, ROLE_ILLUSTRATION)


class StoryAttachment(Base):
    """One media item on one story."""

    __tablename__ = "story_attachments"
    __table_args__ = (
        CheckConstraint(
            "role IN (" + ", ".join(f"'{r}'" for r in ATTACHMENT_ROLES) + ")",
            name="ck_story_attachments_role",
        ),
        # The range's shape ({start_ms, end_ms} or {page}) is validated by the
        # API schema. The database only insists on an object. jsonb_typeof is
        # PostgreSQL-only, so create_all databases (SQLite tests) skip it.
        CheckConstraint(
            "range IS NULL OR jsonb_typeof(range) = 'object'",
            name="ck_story_attachments_range_object",
        ).ddl_if(dialect="postgresql"),
        # The primary key serves lookups by story. This serves the media read
        # rule's attachment lookup and the cascade when media is deleted.
        Index("ix_story_attachments_media_id", "media_id"),
    )

    story_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    media_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("media.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    # 0-based. Appending takes the story's max + 1.
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    range: Mapped[dict[str, Any] | None] = mapped_column(_Json, nullable=True)
    added_by: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False
    )

    def __repr__(self) -> str:
        return (
            f"<StoryAttachment(story_id={self.story_id}, media_id={self.media_id}, "
            f"role={self.role})>"
        )
