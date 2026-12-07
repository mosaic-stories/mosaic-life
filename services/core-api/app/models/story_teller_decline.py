"""A member's removal of their own name from a story's teller.

One row says this member has declined to be named teller of this story, so the
author cannot name them again there. See the ``story-told-by`` OpenSpec change
(D3).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base


class StoryTellerDecline(Base):
    """A member who removed their name from one story."""

    __tablename__ = "story_teller_declines"

    story_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<StoryTellerDecline(story_id={self.story_id}, user_id={self.user_id})>"
