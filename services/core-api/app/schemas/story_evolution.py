"""Pydantic schemas for story evolution endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


EvolutionPhase = Literal[
    "elicitation",
    "completed",
    "discarded",
]


EnsureSessionTrigger = Literal["chat", "context", "rewrite", "manual_save"]


class EvolutionSessionCreate(BaseModel):
    """Request to start a new evolution session."""

    persona_id: str
    trigger: EnsureSessionTrigger | None = Field(
        default=None,
        description="Which first AI action created this session (for observability)",
    )


class SaveDraftRequest(BaseModel):
    """Request to save a manual edit as a draft version."""

    title: str
    content: str

    @field_validator("content")
    @classmethod
    def content_not_empty(cls, v: str) -> str:
        if not v.strip():
            msg = "Draft content cannot be empty"
            raise ValueError(msg)
        return v


class AcceptEvolutionRequest(BaseModel):
    """Request to accept the draft and complete the evolution session."""

    visibility: Literal["public", "private", "personal"] | None = None
    confirmed_audience: str | None = Field(
        None,
        max_length=128,
        description="The `audience_version` the author confirmed. For a "
        "captured story, publishing answers 409 with a fresh preview when the "
        "audience has changed since. Omit to skip the check.",
    )


class EvolutionSessionResponse(BaseModel):
    """Response containing full session state."""

    id: uuid.UUID
    story_id: uuid.UUID
    base_version_number: int
    conversation_id: uuid.UUID
    persona_id: str
    draft_version_id: uuid.UUID | None
    phase: EvolutionPhase
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("phase", mode="before")
    @classmethod
    def normalize_legacy_phase(cls, value: object) -> object:
        """Map phases from the removed workflow to the retained elicitation phase."""
        if value in {"summary", "style_selection", "drafting", "review"}:
            return "elicitation"
        return value


class DiscardSessionResponse(EvolutionSessionResponse):
    """Response for discard operations, including whether the story was deleted."""

    story_deleted: bool = False


class EvolutionSSEChunkEvent(BaseModel):
    """SSE chunk event for draft streaming."""

    type: Literal["chunk"] = "chunk"
    text: str


class EvolutionSSEDoneEvent(BaseModel):
    """SSE done event when draft generation completes."""

    type: Literal["done"] = "done"
    version_id: uuid.UUID
    version_number: int
