# services/core-api/app/schemas/story.py
"""Pydantic schemas for Story API."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from .associations import LegacyAssociationCreate, LegacyAssociationResponse
from .story_reaction import ReactionType
from .teller import TellerChoice, TellerResponse


class StoryCreate(BaseModel):
    """Schema for creating a new story."""

    title: str | None = Field(
        None,
        max_length=500,
        description="Story title (derived from content if omitted)",
    )
    content: str = Field(
        default="", max_length=50000, description="Story content in Markdown"
    )
    visibility: Literal["public", "private", "personal"] = Field(
        default="private",
        description="Visibility level: public, private (legacy members), or personal (author only)",
    )
    status: Literal["draft", "published"] = Field(
        default="published",
        description="Story status: draft (work in progress) or published",
    )
    legacies: list[LegacyAssociationCreate] = Field(
        ...,
        min_length=1,
        description="Legacies this story is about (at least one required)",
    )
    source_response_id: UUID | None = Field(
        default=None,
        description="The response this story is converted from, if any. Must "
        "be authored by the requesting user; the source response is replaced "
        "in place with a note linking back to the new story.",
    )
    teller: TellerChoice | None = Field(
        default=None,
        description="Whose telling this is, when it is not the author's: the "
        "subject of one of the story's legacies, a member, a person the author "
        "can see, or a new person (with a confirmation). Omit or null for the "
        "author.",
    )

    @field_validator("legacies")
    @classmethod
    def validate_has_primary(
        cls, v: list[LegacyAssociationCreate]
    ) -> list[LegacyAssociationCreate]:
        """Ensure at least one legacy has primary role."""
        if not any(leg.role == "primary" for leg in v):
            # Auto-promote first to primary
            if v:
                v[0].role = "primary"
        return v

    @model_validator(mode="after")
    def validate_content_for_published(self) -> "StoryCreate":
        """Published stories must have non-empty content."""
        if self.status == "published" and not self.content.strip():
            raise ValueError("Published stories must have content")
        return self


class StoryUpdate(BaseModel):
    """Schema for updating an existing story."""

    title: str | None = Field(
        None, max_length=500, description="Story title (derived from content if blank)"
    )
    content: str | None = Field(
        None, max_length=50000, description="Story content in Markdown"
    )
    visibility: Literal["public", "private", "personal"] | None = Field(
        None,
        description="Visibility level",
    )
    legacies: list[LegacyAssociationCreate] | None = Field(
        None,
        min_length=1,
        description="Updated legacy associations",
    )
    confirmed_audience: str | None = Field(
        None,
        max_length=128,
        description="The `audience_version` of the audience preview the author "
        "confirmed. For a captured story, a visibility or legacy change answers "
        "409 with a fresh preview when the audience has changed since. Omit to "
        "skip the check.",
    )
    teller: TellerChoice | None = Field(
        default=None,
        description="Set the story's teller. Omit to leave it unchanged; send "
        "null to clear it (the author told it). Author only.",
    )


class StoryAuthorInfo(BaseModel):
    """Schema for story author information."""

    id: UUID
    name: str
    username: str
    email: str
    avatar_url: str | None = None

    model_config = {"from_attributes": True}


class StorySummary(BaseModel):
    """Schema for story summary in lists."""

    id: UUID
    title: str
    content_preview: str = Field(description="Truncated preview of story content")
    author_id: UUID
    author_name: str
    author_username: str
    author_avatar_url: str | None = None
    visibility: str
    status: str
    legacies: list[LegacyAssociationResponse]
    teller: TellerResponse | None = Field(
        default=None,
        description="Whose telling this is, when not the author's. The "
        "confirmation fields are returned only to the author.",
    )
    shared_from: str | None = Field(
        default=None,
        description="Name of the linked legacy this story was shared from, if applicable",
    )
    favorite_count: int = Field(
        default=0, description="Number of times this story has been favorited"
    )
    response_count: int = Field(
        default=0, description="Number of responses on this story"
    )
    reaction_heart_count: int = Field(
        default=0, description="Number of 'heart' (Love this) reactions"
    )
    reaction_candle_count: int = Field(
        default=0, description="Number of 'candle' (Lighting a candle) reactions"
    )
    reaction_smile_count: int = Field(
        default=0, description="Number of 'smile' (This made me smile) reactions"
    )
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class StoryStatsResponse(BaseModel):
    """Story-specific stats for the authenticated user."""

    my_stories_count: int
    favorites_given_count: int
    stories_evolved_count: int
    legacies_written_for_count: int


class TopLegacyResponse(BaseModel):
    """A legacy ranked by story count for the user."""

    legacy_id: UUID
    legacy_name: str
    profile_image_url: str | None
    story_count: int


class StoryScopeCounts(BaseModel):
    """Filter counts for stories hub."""

    all: int
    mine: int
    shared: int


class StoryScopedResponse(BaseModel):
    """Stories list with scope filter counts."""

    items: list[StorySummary]
    counts: StoryScopeCounts


class StoryBacklinkSummary(BaseModel):
    """Summary of a related story used for source/grown-from backlinks."""

    id: UUID
    title: str
    legacy_id: UUID | None = None

    model_config = {"from_attributes": True}


class StoryDetail(BaseModel):
    """Schema for full story details."""

    id: UUID
    author_id: UUID
    author_name: str
    author_username: str
    author_avatar_url: str | None = None
    author_email: str
    title: str
    content: str
    visibility: str
    status: str
    legacies: list[LegacyAssociationResponse]
    teller: TellerResponse | None = Field(
        default=None,
        description="Whose telling this is, when not the author's. The "
        "confirmation fields are returned only to the author.",
    )
    version_count: int | None = None
    has_draft: bool | None = None
    source_conversation_id: UUID | None = None
    source_story: StoryBacklinkSummary | None = Field(
        default=None,
        description="This story's backlink to the story it grew out of, when "
        "it was created from a response on another story",
    )
    grown_from_responses: list[StoryBacklinkSummary] = Field(
        default_factory=list,
        description="Other stories whose source_story_id points at this "
        "story (i.e. stories that grew out of a response left here), "
        "filtered to those the requesting viewer can read",
    )
    favorite_count: int = Field(
        default=0, description="Number of times this story has been favorited"
    )
    response_count: int = Field(
        default=0, description="Number of responses on this story"
    )
    reaction_heart_count: int = Field(
        default=0, description="Number of 'heart' (Love this) reactions"
    )
    reaction_candle_count: int = Field(
        default=0, description="Number of 'candle' (Lighting a candle) reactions"
    )
    reaction_smile_count: int = Field(
        default=0, description="Number of 'smile' (This made me smile) reactions"
    )
    my_reactions: list[ReactionType] = Field(
        default_factory=list,
        description=(
            "Reaction types the requesting user has already made on this story "
            "(subset of heart/candle/smile), used to render toggled-on state "
            "without waiting for an in-session toggle response."
        ),
    )
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class StoryResponse(BaseModel):
    """Schema for story creation/update response."""

    id: UUID
    title: str
    version_number: int | None = None
    visibility: str
    status: str
    legacies: list[LegacyAssociationResponse]
    teller: TellerResponse | None = Field(
        default=None,
        description="Whose telling this is, when not the author's. The "
        "confirmation fields are returned only to the author.",
    )
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
