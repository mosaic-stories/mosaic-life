"""World change log tripwire for legacy membership and name changes.

``legacy_tripwire`` is imported into the member and legacy service test
modules, where it is switched on for every test. It watches the changes that
reach a world snapshot: a legacy's name and a member being added, removed or
given another role. Legacies created or deleted in the same flush are skipped
(a new legacy has no snapshot yet; a deleted one cannot take a log row), as are
edits to other legacy fields and to a member's other columns.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import object_session

from app.models.legacy import Legacy, LegacyMember
from tests.world_tripwire import WorldTripwire


def _legacy_ids(session: Any, model: type) -> set[UUID]:
    return {i.id for i in [*session.new, *session.deleted] if isinstance(i, model)}


def legacy_name_resolver(legacy: Legacy) -> Iterable[UUID | None]:
    """The legacy's id when its name is edited; None for new or deleted ones."""
    state = inspect(legacy)
    if state.transient or state.pending or state.deleted:
        return [None]
    session = object_session(legacy)
    if session is not None and legacy in session.deleted:
        return [None]
    return [legacy.id] if state.attrs.name.history.has_changes() else [None]


def member_resolver(member: LegacyMember) -> Iterable[UUID | None]:
    """The member's legacy id unless that legacy is created or deleted too."""
    session = object_session(member)
    if session is not None and member.legacy_id in _legacy_ids(session, Legacy):
        return [None]
    state = inspect(member)
    added_or_removed = state.pending or (
        session is not None and member in session.deleted
    )
    if not added_or_removed and not state.attrs.role.history.has_changes():
        return [None]
    return [member.legacy_id]


@pytest.fixture(autouse=True)
def legacy_tripwire(request: pytest.FixtureRequest) -> WorldTripwire:
    """Fail a test whose commit changes a legacy or its members without a note.

    Installed after the test's other fixtures, so seeding them is not watched.
    """
    for name in request.fixturenames:
        if name not in ("legacy_tripwire", "world_tripwire", "request"):
            request.getfixturevalue(name)
    tripwire: WorldTripwire = request.getfixturevalue("world_tripwire")
    tripwire.track(Legacy, legacy_name_resolver)
    tripwire.track(LegacyMember, member_resolver)
    return tripwire
