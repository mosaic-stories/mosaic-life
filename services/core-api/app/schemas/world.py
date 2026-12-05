"""Schemas for the World API snapshot (``world-api-foundation`` design D3).

``GET /api/world/v1/legacies/{legacy_id}/world`` returns flat collections that
refer to each other by identifier. An edge is a claim whose object is an entity,
so there is no separate edge list. Everything is already filtered for the caller:
nothing here reveals an item the caller cannot see, and no count of hidden items
is ever included.

``WorldView`` is the part of the response that depends only on what the caller
can see (it is what the entity tag digests); ``WorldSnapshot`` adds the request
bookkeeping (``mode``, ``cursor`` and, for incremental sync, ``present``).
Enumerations and field names are shared with ``app.schemas.knowledge``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from .knowledge import (
    ClaimSourceKind,
    ClaimStatus,
    EvidenceRole,
    MarkValue,
    NodeType,
)

SnapshotMode = Literal["full", "delta"]
StoryVisibility = Literal["public", "private", "personal"]
StoryStatus = Literal["draft", "published"]
# Roles that can be members of a legacy and so appear in ``viewer.role``.
MemberRole = Literal["creator", "admin", "advocate", "admirer"]


class WorldLegacy(BaseModel):
    id: UUID
    name: str
    subject_node_id: UUID | None = Field(
        default=None,
        description="The legacy's own entity. Null until a visible claim refers to it.",
    )


class WorldViewer(BaseModel):
    role: MemberRole
    can_review: bool = Field(
        description="Whether the caller may confirm or dispute claims (advocate+)."
    )


class WorldNode(BaseModel):
    id: UUID
    type: NodeType
    name: str
    created_at: datetime


class WorldClaimSource(BaseModel):
    """What asserted a claim, and when."""

    kind: ClaimSourceKind
    model_id: str | None = None
    confidence: float | None = None
    asserted_at: datetime
    asserted_by: UUID | None = Field(
        default=None, description="Asserting member; resolves in `users`."
    )


class WorldEvidence(BaseModel):
    story_id: UUID = Field(description="A story the caller can read; in `stories`.")
    role: EvidenceRole


class WorldClaim(BaseModel):
    """One fact about an entity. Either an edge (`object_node_id`) or a value."""

    id: UUID
    subject_node_id: UUID
    predicate: str
    object_node_id: UUID | None = None
    object_value: str | None = None
    qualifier: str | None = None
    status: ClaimStatus
    source: WorldClaimSource
    evidence: list[WorldEvidence] = Field(
        description="Only stories the caller can read; never empty."
    )
    confirmed_by: list[UUID] = Field(
        default_factory=list,
        description="Members whose confirm marks stand (confirmed claims only).",
    )
    my_mark: MarkValue | None = None


class WorldStory(BaseModel):
    id: UUID
    title: str
    author_id: UUID
    visibility: StoryVisibility
    status: StoryStatus
    created_at: datetime


class WorldUser(BaseModel):
    id: UUID
    name: str


class WorldView(BaseModel):
    """What the caller can see of one legacy's world, independent of the request.

    Collections are in a fixed order (nodes by name then id, claims and stories
    by creation time then id, users by name then id) so identical views
    serialize to identical bytes.
    """

    legacy: WorldLegacy
    viewer: WorldViewer
    nodes: list[WorldNode]
    claims: list[WorldClaim]
    stories: list[WorldStory]
    users: list[WorldUser] = Field(
        description="Every user any item above refers to, by id and name."
    )


class WorldPresent(BaseModel):
    """Identifiers of everything the caller can currently see (delta only)."""

    nodes: list[UUID]
    claims: list[UUID]
    stories: list[UUID]
    users: list[UUID]


class WorldSnapshot(WorldView):
    """The snapshot response."""

    mode: SnapshotMode = Field(
        description="`full`: replace local state. `delta`: apply changes to it."
    )
    cursor: str = Field(description="The caller's position; opaque, send back as-is.")
    present: WorldPresent | None = Field(
        default=None,
        description="Delta only: identifiers currently visible to the caller. "
        "Null on a full snapshot.",
    )


class WorldWaitingDetail(BaseModel):
    """A gathered detail no member has reviewed yet."""

    id: UUID
    type: NodeType
    name: str


class WorldWaitingDetails(BaseModel):
    count: int = Field(
        description="Details whose identity claim is still `proposed` for the caller."
    )
    newest_at: datetime | None = Field(
        default=None,
        description="When the newest waiting detail was gathered; null when none.",
    )
    sample: list[WorldWaitingDetail] = Field(
        max_length=3,
        description="Up to three waiting details, most recently gathered first, "
        "then by name.",
    )


class WorldWaiting(BaseModel):
    """What waits for the caller in one legacy (experimental)."""

    viewer: WorldViewer
    details: WorldWaitingDetails


class WorldQuestionGap(BaseModel):
    """Why a gap question was asked: the rule, the entity it concerns, a reason."""

    rule: str = Field(
        description="The house-lens rule that found the gap: `no_home`, "
        "`home_thin`, `object_untold` or `no_objects`."
    )
    node_id: UUID | None = Field(
        default=None,
        description="The entity the question concerns, when the rule names one. "
        "Always an entity in the caller's own view.",
    )
    reason: str = Field(
        description="A written sentence saying why the question is asked, for "
        "surfaces to show as provenance."
    )


class WorldQuestion(BaseModel):
    """One open question for the caller (experimental)."""

    id: str = Field(
        description="Stable identifier: the same for every member while the gap or "
        "starter exists, and it does not reveal the entity."
    )
    lens: Literal["house"] | None = Field(
        default=None, description="The question's lens; null for a starter with none."
    )
    kind: Literal["gap", "starter"] = Field(
        description="`gap` when a rule found it in the caller's view, `starter` for "
        "a written question."
    )
    text: str
    gap: WorldQuestionGap | None = Field(
        default=None, description="Present for a gap question only."
    )
    answer_with: list[Literal["story", "conversation"]] = Field(
        description="The ways the question can be answered."
    )


class WorldQuestions(BaseModel):
    """The caller's open questions for one legacy (experimental)."""

    viewer: WorldViewer
    questions: list[WorldQuestion]
    has_more: bool = Field(
        description="Whether more questions exist beyond `limit`. Never a count."
    )


class WorldQuestionResponseWrite(BaseModel):
    """The caller's reply to one question (experimental)."""

    response: Literal["answered", "put_away"] = Field(
        description="`answered` hides the question from the caller for good; "
        "`put_away` hides it for 30 days."
    )
    story_id: UUID | None = Field(
        default=None,
        description="The story the caller wrote for this question. It must be the "
        "caller's own story in this legacy.",
    )


class WorldQuestionResponseRecord(BaseModel):
    """The reply that is now recorded (experimental)."""

    question_id: str
    response: Literal["answered", "put_away"]
    story_id: UUID | None = None
    conversation_id: UUID | None = None
    updated_at: datetime


class WorldQuestionConversation(BaseModel):
    """The biographer conversation started from a question (experimental)."""

    conversation_id: UUID = Field(
        description="A biographer conversation for the legacy whose first message is "
        "the question. Open the AI chat on it with seed mode `question` so the "
        "biographer's opening streams."
    )
