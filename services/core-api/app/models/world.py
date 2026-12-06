"""World change log: per-legacy head counter and the changes noted under it.

A change row says what kind of thing changed and which one. It holds no
content and no actor. See the ``world-api-foundation`` OpenSpec change (D1).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base

REF_TYPES = (
    "node",
    "claim",
    "story",
    "user",
    "legacy",
    "member",
    "state",
    "media",
    "person",
)

# SQLite only autoincrements INTEGER primary keys, PostgreSQL wants BIGINT.
_BigId = BigInteger().with_variant(Integer(), "sqlite")


class WorldHead(Base):
    """A legacy's change counter. ``version`` is the last version committed."""

    __tablename__ = "world_heads"

    legacy_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("legacies.id", ondelete="CASCADE"),
        primary_key=True,
    )
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)


class WorldChange(Base):
    """One noted change, written in the commit that made it."""

    __tablename__ = "world_changes"

    id: Mapped[int] = mapped_column(_BigId, primary_key=True, autoincrement=True)
    legacy_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("legacies.id", ondelete="CASCADE"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(String(60), nullable=False)
    ref_type: Mapped[str] = mapped_column(String(20), nullable=False)
    ref_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    # Natural key for references without an id (an app-state document's key).
    ref_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Set only for changes one member alone may see.
    audience_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "ref_type IN (" + ", ".join(f"'{v}'" for v in REF_TYPES) + ")",
            name="ck_world_changes_ref_type",
        ),
        Index("ix_world_changes_legacy_version", "legacy_id", "version"),
    )
