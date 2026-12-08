"""Story model for legacy stories."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    false,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from ..database import Base

if TYPE_CHECKING:
    from .associations import StoryLegacy
    from .story_version import StoryVersion
    from .user import User


class Story(Base):
    """Story model for user-written stories about legacies."""

    __tablename__ = "stories"
    __table_args__ = (
        CheckConstraint(
            "teller_confirmation IN ('knows', 'deceased')",
            name="ck_stories_teller_confirmation",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    author_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    # Visibility: 'public', 'private', 'personal'
    visibility: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="private",
        index=True,
    )

    # Status: 'draft', 'published'
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="published",
        index=True,
    )

    favorite_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        index=False,
    )

    response_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        index=False,
    )

    reaction_heart_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        index=False,
    )

    reaction_candle_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        index=False,
    )

    reaction_smile_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        index=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
        index=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )

    # Edit-session state: NULL means every saved edit is already captured in a
    # story version (no session open). Non-NULL means uncaptured edits exist,
    # and the value marks when the current editing session began.
    pending_edit_since: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Set whenever knowledge extraction completes for this story (including
    # when it finds nothing); NULL means "not yet processed".
    knowledge_extracted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    active_version_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("story_versions.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )

    source_conversation_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ai_conversations.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
    )

    source_story_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Who told the story, when it was not the author. Null means the author
    # told it. See the story-told-by OpenSpec change (D1, D4).
    teller_person_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("persons.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Required when the teller has no account: 'knows' or 'deceased'. Cleared
    # whenever the teller changes.
    teller_confirmation: Mapped[str | None] = mapped_column(String(16), nullable=True)
    teller_confirmed_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    teller_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Capture provenance: set in the transaction that drafts the story from a
    # capture (page-to-story D9). Never cleared, and not versioned, so neither
    # detaching the sources, deleting the capture nor restoring an old version
    # lifts the capture sharing policy (``services/capture_rules.py``).
    from_capture: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    # Relationships
    author: Mapped["User"] = relationship("User", foreign_keys=[author_id])
    source_story: Mapped["Story | None"] = relationship(
        "Story", remote_side=[id], foreign_keys=[source_story_id]
    )
    legacy_associations: Mapped[list["StoryLegacy"]] = relationship(
        "StoryLegacy",
        cascade="all, delete-orphan",
        order_by="StoryLegacy.position",
    )
    versions: Mapped[list["StoryVersion"]] = relationship(
        "StoryVersion",
        foreign_keys="StoryVersion.story_id",
        back_populates="story",
        cascade="all, delete-orphan",
        order_by="StoryVersion.version_number.desc()",
    )

    def __repr__(self) -> str:
        return (
            f"<Story(id={self.id}, title={self.title}, visibility={self.visibility})>"
        )
