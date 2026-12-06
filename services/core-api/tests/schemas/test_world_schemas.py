"""Unit tests for the World snapshot schemas."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.world import (
    WorldClaim,
    WorldClaimSource,
    WorldEvidence,
    WorldLegacy,
    WorldSnapshot,
    WorldView,
    WorldViewer,
)


def _claim(**overrides: object) -> WorldClaim:
    data: dict[str, object] = {
        "id": uuid4(),
        "subject_node_id": uuid4(),
        "predicate": "family_of",
        "status": "proposed",
        "source": WorldClaimSource(
            kind="extraction", asserted_at=datetime.now(timezone.utc)
        ),
        "evidence": [WorldEvidence(story_id=uuid4(), role="about")],
    }
    data.update(overrides)
    return WorldClaim(**data)  # type: ignore[arg-type]


def _view() -> WorldView:
    return WorldView(
        legacy=WorldLegacy(id=uuid4(), name="Ada"),
        viewer=WorldViewer(role="advocate", can_review=True),
        nodes=[],
        claims=[],
        stories=[],
        media=[],
        people=[],
        users=[],
    )


def test_claim_defaults_carry_no_marks_or_object() -> None:
    claim = _claim()
    assert claim.object_node_id is None
    assert claim.object_value is None
    assert claim.confirmed_by == []
    assert claim.my_mark is None
    assert claim.source.asserted_by is None


def test_claim_rejects_unknown_status_and_mark() -> None:
    with pytest.raises(ValidationError):
        _claim(status="maybe")
    with pytest.raises(ValidationError):
        _claim(my_mark="shrug")


def test_legacy_subject_is_null_by_default() -> None:
    assert _view().legacy.subject_node_id is None


def test_snapshot_mode_is_full_or_delta() -> None:
    for mode in ("full", "delta"):
        assert WorldSnapshot(mode=mode, cursor="c", **dict(_view())).mode == mode  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        WorldSnapshot(mode="not_modified", cursor="c", **dict(_view()))  # type: ignore[arg-type]


def test_present_is_absent_unless_delta_sets_it() -> None:
    snapshot = WorldSnapshot(mode="full", cursor="c", **dict(_view()))
    assert snapshot.present is None


def test_viewer_role_must_be_a_member_role() -> None:
    with pytest.raises(ValidationError):
        WorldViewer(role="pending", can_review=False)  # type: ignore[arg-type]


def test_view_serializes_without_request_bookkeeping() -> None:
    dumped = _view().model_dump()
    assert set(dumped) == {
        "legacy",
        "viewer",
        "nodes",
        "claims",
        "stories",
        "media",
        "people",
        "users",
    }
