"""App state: a registry of apps and the JSON documents they keep per legacy.

A document is shared by a legacy's members (``user_id`` null) or private to one
member. The server never interprets ``value``. No foreign key runs to or from
the ``kg_*`` tables. See the ``world-api-foundation`` OpenSpec change (D7).
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base

# JSONB on PostgreSQL, plain JSON elsewhere (the unit-test database is SQLite).
_Json = JSON().with_variant(JSONB(), "postgresql")

# Registered by the Alembic revision and, for create_all databases, below.
SEEDED_APPS = (("web", "Mosaic Life web app"),)


class AppRegistration(Base):
    """An app allowed to keep state. ``id`` is a slug."""

    __tablename__ = "app_registrations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)


class AppState(Base):
    """One document: app, legacy, owner (null when shared) and key."""

    __tablename__ = "app_state"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    app_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("app_registrations.id"), nullable=False
    )
    legacy_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("legacies.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    key: Mapped[str] = mapped_column(String(200), nullable=False)
    value: Mapped[Any] = mapped_column(_Json, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index(
            "uq_app_state_shared",
            "app_id",
            "legacy_id",
            "key",
            unique=True,
            postgresql_where=text("user_id IS NULL"),
            sqlite_where=text("user_id IS NULL"),
        ),
        Index(
            "uq_app_state_private",
            "app_id",
            "legacy_id",
            "user_id",
            "key",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
            sqlite_where=text("user_id IS NOT NULL"),
        ),
        Index("ix_app_state_user_id", "user_id"),
    )


@event.listens_for(AppRegistration.__table__, "after_create")
def _seed_registry(target: Any, connection: Any, **_: Any) -> None:
    """Seed registrations for databases built with ``create_all`` (tests)."""
    for app_id, name in SEEDED_APPS:
        connection.execute(
            text(
                "INSERT INTO app_registrations (id, name) VALUES (:id, :name) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"id": app_id, "name": name},
        )
