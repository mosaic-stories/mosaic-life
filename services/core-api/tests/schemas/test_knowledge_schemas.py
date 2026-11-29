"""Unit tests for the World API knowledge schemas."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.knowledge import (
    ClaimResponse,
    ClaimSource,
    EvidenceStory,
    MemberRef,
    NodeListResponse,
    NodeResponse,
)


def _claim(**overrides: object) -> ClaimResponse:
    data: dict[str, object] = {
        "id": uuid4(),
        "predicate": "family_of",
        "status": "proposed",
        "source": ClaimSource(
            kind="extraction",
            model_id="m",
            confidence=0.9,
            asserted_at=datetime.now(timezone.utc),
        ),
        "evidence": [
            EvidenceStory(story_id=uuid4(), title="A story", role="about"),
        ],
    }
    data.update(overrides)
    return ClaimResponse(**data)  # type: ignore[arg-type]


def test_claim_defaults_carry_no_marks() -> None:
    claim = _claim()
    assert claim.my_mark is None
    assert claim.confirmed_by == []
    assert claim.object_node is None
    assert claim.qualifier is None


def test_claim_serializes_expected_fields() -> None:
    dumped = _claim(
        confirmed_by=[MemberRef(user_id=uuid4(), name="Ada")], my_mark="confirm"
    ).model_dump(mode="json")
    assert set(dumped) == {
        "id",
        "predicate",
        "qualifier",
        "object_node",
        "object_value",
        "status",
        "source",
        "evidence",
        "confirmed_by",
        "my_mark",
    }
    assert set(dumped["source"]) == {
        "kind",
        "model_id",
        "confidence",
        "asserted_at",
        "asserted_by",
    }
    assert set(dumped["evidence"][0]) == {"story_id", "title", "role"}


@pytest.mark.parametrize(
    "field,value",
    [("status", "maybe"), ("my_mark", "withdraw")],
)
def test_claim_rejects_unknown_vocabulary(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        _claim(**{field: value})


def test_node_rejects_unknown_type() -> None:
    with pytest.raises(ValidationError):
        NodeResponse(
            id=uuid4(),
            legacy_id=uuid4(),
            type="vehicle",  # type: ignore[arg-type]
            name="Car",
            claims=[],
            can_review=True,
        )


def test_list_response_shape() -> None:
    page = NodeListResponse(items=[], has_more=False, can_review=False)
    assert page.model_dump() == {
        "items": [],
        "next_cursor": None,
        "has_more": False,
        "can_review": False,
    }
