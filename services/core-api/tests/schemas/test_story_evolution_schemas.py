"""Tests for retained story evolution Pydantic schemas."""

import uuid
from datetime import datetime, timezone

import pytest

from app.schemas.story_evolution import (
    EvolutionSessionCreate,
    EvolutionSessionResponse,
)


class TestEvolutionSessionCreate:
    def test_valid_create(self) -> None:
        data = EvolutionSessionCreate(persona_id="biographer")
        assert data.persona_id == "biographer"

    def test_persona_id_required(self) -> None:
        with pytest.raises(Exception):
            EvolutionSessionCreate()  # type: ignore[call-arg]


class TestEvolutionSessionResponse:
    def test_from_model(self) -> None:
        now = datetime.now(tz=timezone.utc)
        resp = EvolutionSessionResponse(
            id=uuid.uuid4(),
            story_id=uuid.uuid4(),
            base_version_number=1,
            conversation_id=uuid.uuid4(),
            persona_id="biographer",
            draft_version_id=None,
            phase="elicitation",
            created_by=uuid.uuid4(),
            created_at=now,
            updated_at=now,
        )
        assert resp.phase == "elicitation"
        assert resp.draft_version_id is None

    def test_normalizes_legacy_review_phase(self) -> None:
        now = datetime.now(tz=timezone.utc)
        resp = EvolutionSessionResponse(
            id=uuid.uuid4(),
            story_id=uuid.uuid4(),
            base_version_number=1,
            conversation_id=uuid.uuid4(),
            persona_id="biographer",
            draft_version_id=None,
            phase="review",  # type: ignore[arg-type]
            created_by=uuid.uuid4(),
            created_at=now,
            updated_at=now,
        )
        assert resp.phase == "elicitation"
