"""Knowledge layer models: entities, claims, evidence and review votes.

A claim is the single reviewable unit. Every entity is introduced by an
identity claim (predicate ``is_a``); stories support claims through evidence
rows; members review claims through votes. See the ``knowledge-layer-postgres``
OpenSpec change (design D1, D4).
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from ..database import Base

NODE_TYPES = ("person", "place", "event", "object")
CLAIM_STATUSES = ("proposed", "confirmed", "disputed")
CLAIM_SOURCE_KINDS = ("extraction", "member", "app")
EVIDENCE_ROLES = ("about", "mentions", "set_at", "references")
VOTE_VALUES = ("confirm", "dispute")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


# JSONB on PostgreSQL, plain JSON elsewhere (the unit-test database is SQLite).
_Json = JSON().with_variant(JSONB(), "postgresql")


class KgNode(Base):
    """An entity (person, place, event or object) within one legacy."""

    __tablename__ = "kg_nodes"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    legacy_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("legacies.id", ondelete="CASCADE"),
        nullable=False,
    )
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    # Normalized name used to resolve repeated mentions to one entity.
    name_key: Mapped[str] = mapped_column(String(300), nullable=False)
    attrs: Mapped[dict[str, Any]] = mapped_column(
        _Json, nullable=False, default=dict, server_default=text("'{}'")
    )
    # Set for the legacy's subject entity.
    person_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("persons.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Redirect left behind by a merge; merged nodes drop out of the name index.
    merged_into_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("kg_nodes.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(_in_list("type", NODE_TYPES), name="ck_kg_nodes_type"),
        Index("ix_kg_nodes_legacy_id", "legacy_id"),
        Index(
            "uq_kg_nodes_legacy_type_name_key",
            "legacy_id",
            "type",
            "name_key",
            unique=True,
            postgresql_where=text("merged_into_id IS NULL"),
            sqlite_where=text("merged_into_id IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<KgNode(id={self.id}, type={self.type}, name={self.name})>"


class KgClaim(Base):
    """A fact about one or two entities, with provenance and review status."""

    __tablename__ = "kg_claims"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    legacy_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("legacies.id", ondelete="CASCADE"),
        nullable=False,
    )
    subject_node_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("kg_nodes.id", ondelete="CASCADE"),
        nullable=False,
    )
    predicate: Mapped[str] = mapped_column(String(50), nullable=False)
    object_node_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("kg_nodes.id", ondelete="CASCADE"),
        nullable=True,
    )
    object_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Extracted context text, e.g. "mother's brother".
    qualifier: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # Cleared (not cascaded) when the asserting account is deleted.
    asserted_by_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="proposed", server_default="proposed"
    )
    # Deterministic hash of subject, predicate and object.
    claim_key: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "legacy_id", "claim_key", name="uq_kg_claims_legacy_claim_key"
        ),
        CheckConstraint(_in_list("status", CLAIM_STATUSES), name="ck_kg_claims_status"),
        CheckConstraint(
            _in_list("source_kind", CLAIM_SOURCE_KINDS),
            name="ck_kg_claims_source_kind",
        ),
        CheckConstraint(
            "object_node_id IS NULL OR object_value IS NULL",
            name="ck_kg_claims_single_object",
        ),
        Index("ix_kg_claims_legacy_id", "legacy_id"),
        Index("ix_kg_claims_subject_node_id", "subject_node_id"),
        Index("ix_kg_claims_object_node_id", "object_node_id"),
    )

    def __repr__(self) -> str:
        return (
            f"<KgClaim(id={self.id}, predicate={self.predicate}, status={self.status})>"
        )


class KgClaimEvidence(Base):
    """A story that supports a claim."""

    __tablename__ = "kg_claim_evidence"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    claim_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("kg_claims.id", ondelete="CASCADE"),
        nullable=False,
    )
    story_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "claim_id", "story_id", name="uq_kg_claim_evidence_claim_story"
        ),
        CheckConstraint(
            _in_list("role", EVIDENCE_ROLES), name="ck_kg_claim_evidence_role"
        ),
        Index("ix_kg_claim_evidence_story_id", "story_id"),
    )

    def __repr__(self) -> str:
        return f"<KgClaimEvidence(claim_id={self.claim_id}, story_id={self.story_id})>"


class KgClaimVote(Base):
    """A member's review mark on a claim (one per member per claim)."""

    __tablename__ = "kg_claim_votes"

    claim_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("kg_claims.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    vote: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(_in_list("vote", VOTE_VALUES), name="ck_kg_claim_votes_vote"),
    )

    def __repr__(self) -> str:
        return f"<KgClaimVote(claim_id={self.claim_id}, user_id={self.user_id}, vote={self.vote})>"
