"""The AI usage ledger: one row per model call or derivation.

The ledger is written, never enforced: recording usage must not block or fail
the work it records. Units a provider does not report stay null. See the
``page-to-story`` OpenSpec change (design D8).
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base

KEY_SOURCE_INSTANCE = "instance"
# ``member`` is reserved for the member-ai-keys change.
KEY_SOURCES = (KEY_SOURCE_INSTANCE,)

OPERATION_MAX_LENGTH = 64


class AIUsageEvent(Base):
    """What one model call or derivation used, and whose key paid."""

    __tablename__ = "ai_usage_events"
    __table_args__ = (
        CheckConstraint(
            "key_source IN (" + ", ".join(f"'{k}'" for k in KEY_SOURCES) + ")",
            name="ck_ai_usage_events_key_source",
        ),
        # A member's usage over time (export, allowance); also serves the
        # cascade when the member is deleted.
        Index("ix_ai_usage_events_user_id_created_at", "user_id", "created_at"),
        # Serves the SET NULL when a legacy is deleted.
        Index("ix_ai_usage_events_legacy_id", "legacy_id"),
    )
    __mapper_args__ = {"eager_defaults": True}

    # BIGINT identity on PostgreSQL; SQLite (unit tests) autoincrements only an
    # INTEGER primary key.
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer(), "sqlite"),
        Identity(),
        primary_key=True,
    )
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Kept, without the reference, when the legacy is deleted.
    legacy_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("legacies.id", ondelete="SET NULL"),
        nullable=True,
    )
    operation: Mapped[str] = mapped_column(String(OPERATION_MAX_LENGTH), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    audio_seconds: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    images: Mapped[int | None] = mapped_column(Integer, nullable=True)
    key_source: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=KEY_SOURCE_INSTANCE,
        server_default=KEY_SOURCE_INSTANCE,
    )
    # The job that made the call, for diagnosis only (no foreign key).
    job_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return (
            f"<AIUsageEvent(id={self.id}, user_id={self.user_id}, "
            f"operation={self.operation})>"
        )
