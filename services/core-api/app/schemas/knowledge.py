"""Schemas for the experimental World API knowledge endpoints.

``/api/world/v1/legacies/{legacy_id}/nodes`` returns entities (people, places,
events, objects) gathered from a legacy's stories, each with the claims made
about it. See the ``knowledge-layer-postgres`` OpenSpec change (design D5).

Everything here is already filtered for the caller: claims and evidence the
caller may not read are never present, and nothing reveals them (no counts).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

NodeType = Literal["person", "place", "event", "object"]
ClaimStatus = Literal["proposed", "confirmed", "disputed"]
ClaimSourceKind = Literal["extraction", "member", "app"]
EvidenceRole = Literal["about", "mentions", "set_at", "references"]
# A member's own review mark on a claim.
MarkValue = Literal["confirm", "dispute"]


class MemberRef(BaseModel):
    """A member, by display name."""

    user_id: UUID
    name: str


class EvidenceStory(BaseModel):
    """A story the caller can read that supports a claim."""

    story_id: UUID
    title: str
    role: EvidenceRole


class ClaimSource(BaseModel):
    """What asserted a claim, and when."""

    kind: ClaimSourceKind = Field(
        description="`extraction` (suggested from stories), `member` or `app`."
    )
    model_id: str | None = Field(
        default=None, description="Model that extracted the claim, if any."
    )
    confidence: float | None = Field(
        default=None, description="Extraction confidence from 0 to 1, where one exists."
    )
    asserted_at: datetime
    asserted_by: MemberRef | None = Field(
        default=None, description="The member who asserted it, for `member` claims."
    )


class ObjectNodeRef(BaseModel):
    """The entity a claim points at (for example the legacy's subject)."""

    id: UUID
    type: NodeType
    name: str


class ClaimResponse(BaseModel):
    """One fact about an entity, with provenance, status and readable evidence."""

    id: UUID
    predicate: str = Field(
        description="`is_a` (the entity exists), `family_of`, `worked_with`, "
        "`friends_with` or `knew`."
    )
    qualifier: str | None = Field(
        default=None, description="Context text, e.g. `mother's brother`."
    )
    object_node: ObjectNodeRef | None = None
    object_value: str | None = None
    status: ClaimStatus
    source: ClaimSource
    evidence: list[EvidenceStory] = Field(
        description="Only stories the caller can read; never empty in a response."
    )
    confirmed_by: list[MemberRef] = Field(
        default_factory=list,
        description="Members whose confirm marks stand; empty unless `confirmed`.",
    )
    my_mark: MarkValue | None = Field(
        default=None, description="The caller's own mark on this claim, if any."
    )


class NodeResponse(BaseModel):
    """An entity with the claims the caller may see."""

    id: UUID
    legacy_id: UUID
    type: NodeType
    name: str
    claims: list[ClaimResponse]
    can_review: bool = Field(
        description="Whether the caller may confirm or dispute claims (advocate+)."
    )


class NodeListResponse(BaseModel):
    """A page of entities."""

    items: list[NodeResponse]
    next_cursor: str | None = Field(
        default=None, description="Pass as `cursor` to fetch the next page."
    )
    has_more: bool
    can_review: bool
