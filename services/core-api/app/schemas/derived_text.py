"""World API shape of derived text (``page-to-story`` design D5 and Contract)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

DerivedTextKind = Literal["transcription", "transcript", "description"]


class WorldDerivedText(BaseModel):
    """One machine-made text of a media item the caller can read."""

    id: UUID
    kind: DerivedTextKind = Field(
        description="`transcription` (a written page), `transcript` (audio) or "
        "`description` (a photo)."
    )
    language: str | None = Field(
        default=None, description="Language of the text, when known."
    )
    text: str
    segments: list[dict[str, Any]] | None = Field(
        default=None,
        description="Timed segments (`[{start_ms, end_ms, speaker, text}]`) for "
        "audio transcripts; null otherwise.",
    )
    model: str = Field(description="The model that produced the text.")
    requested_by_user_id: UUID | None = Field(
        default=None,
        description="The member whose action produced the text; resolves in "
        "`users`. Null when there was none or their account was deleted.",
    )
    created_at: datetime
