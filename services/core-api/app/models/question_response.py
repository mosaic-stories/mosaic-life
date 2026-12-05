"""A member's reply to a question the engine asked about a legacy.

One row per member, legacy and question key; the latest reply wins. The
question text is never stored: the key identifies a question the engine can
derive again. This is the engine's own record, not knowledge and not app
state, so writing it notes no world change. See the ``question-engine``
OpenSpec change (D7).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base

RESPONSE_ANSWERED = "answered"
RESPONSE_PUT_AWAY = "put_away"
RESPONSES = (RESPONSE_ANSWERED, RESPONSE_PUT_AWAY)


class QuestionResponse(Base):
    """A member's ``answered`` or ``put_away`` reply to one question."""

    __tablename__ = "question_responses"
    __table_args__ = (
        CheckConstraint(
            "response IN ('answered', 'put_away')",
            name="ck_question_responses_response",
        ),
        # The primary key serves reads by member and legacy. These serve the
        # cascade and SET NULL actions when a legacy, story or conversation goes.
        Index("ix_question_responses_legacy_id", "legacy_id"),
        Index("ix_question_responses_story_id", "story_id"),
        Index("ix_question_responses_conversation_id", "conversation_id"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    legacy_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("legacies.id", ondelete="CASCADE"),
        primary_key=True,
    )
    question_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    response: Mapped[str] = mapped_column(String(20), nullable=False)
    story_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="SET NULL"),
        nullable=True,
    )
    conversation_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ai_conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False
    )
