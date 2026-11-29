"""Service tests for app state: scopes, roles, versions and bounds."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Base
from app.models.app_state import AppState
from app.models.legacy import Legacy
from app.models.user import User
from app.observability.metrics import WORLD_STATE_WRITES
from app.services import app_state as svc
from app.services.knowledge_read import KnowledgeAccess

pytestmark = pytest.mark.asyncio


def _access(legacy: Legacy, user: User, role: str) -> KnowledgeAccess:
    return KnowledgeAccess(
        user_id=user.id,
        legacy_id=legacy.id,
        role=role,
        can_review=role in ("creator", "admin", "advocate"),
    )


@pytest.fixture
def creator(test_legacy: Legacy, test_user: User) -> KnowledgeAccess:
    return _access(test_legacy, test_user, "creator")


@pytest.fixture
def admirer(test_legacy: Legacy, test_user_2: User) -> KnowledgeAccess:
    return _access(test_legacy, test_user_2, "admirer")


async def _count(db: AsyncSession) -> int:
    return len((await db.execute(select(AppState))).scalars().all())


async def test_write_creates_then_replaces_and_bumps_version(
    db_session: AsyncSession, creator: KnowledgeAccess
) -> None:
    first = await svc.write_state(db_session, creator, "web", "shared", "k", {"a": 1})
    second = await svc.write_state(db_session, creator, "web", "shared", "k", {"a": 2})
    read = await svc.read_state(db_session, creator, "web", "shared", "k")

    assert (first.version, first.created) == (1, True)
    assert (second.version, second.created) == (2, False)
    assert (read.version, read.value) == (2, {"a": 2})


async def test_two_writers_at_the_same_version_second_conflicts(
    db_session: AsyncSession, creator: KnowledgeAccess
) -> None:
    await svc.write_state(db_session, creator, "web", "shared", "k", "v1")
    await svc.write_state(db_session, creator, "web", "shared", "k", "mine", if_match=1)
    with pytest.raises(svc.VersionConflict) as err:
        await svc.write_state(
            db_session, creator, "web", "shared", "k", "theirs", if_match=1
        )
    assert err.value.current_version == 2
    read = await svc.read_state(db_session, creator, "web", "shared", "k")
    assert read.value == "mine"


async def test_if_match_on_missing_document_conflicts(
    db_session: AsyncSession, creator: KnowledgeAccess
) -> None:
    with pytest.raises(svc.VersionConflict):
        await svc.write_state(db_session, creator, "web", "me", "k", 1, if_match=1)
    assert await _count(db_session) == 0


async def test_create_only_refuses_existing_key(
    db_session: AsyncSession, creator: KnowledgeAccess
) -> None:
    await svc.write_state(db_session, creator, "web", "me", "k", "a", create_only=True)
    with pytest.raises(svc.VersionConflict):
        await svc.write_state(
            db_session, creator, "web", "me", "k", "b", create_only=True
        )
    assert (await svc.read_state(db_session, creator, "web", "me", "k")).value == "a"


async def test_null_value_round_trips(
    db_session: AsyncSession, creator: KnowledgeAccess
) -> None:
    await svc.write_state(db_session, creator, "web", "me", "k", None)
    assert (await svc.read_state(db_session, creator, "web", "me", "k")).value is None


async def test_unknown_app_is_refused_and_nothing_is_stored(
    db_session: AsyncSession, creator: KnowledgeAccess
) -> None:
    with pytest.raises(svc.AppNotRegistered):
        await svc.write_state(db_session, creator, "nope", "shared", "k", 1)
    with pytest.raises(svc.AppNotRegistered):
        await svc.read_state(db_session, creator, "nope", "shared", "k")
    with pytest.raises(svc.AppNotRegistered):
        await svc.list_state(db_session, creator, "nope")
    assert await _count(db_session) == 0


async def test_admirer_cannot_write_or_remove_shared_but_can_write_private(
    db_session: AsyncSession, creator: KnowledgeAccess, admirer: KnowledgeAccess
) -> None:
    await svc.write_state(db_session, creator, "web", "shared", "k", "orig")

    with pytest.raises(svc.SharedWriteForbidden):
        await svc.write_state(db_session, admirer, "web", "shared", "k", "x")
    with pytest.raises(svc.SharedWriteForbidden):
        await svc.remove_state(db_session, admirer, "web", "shared", "k")
    doc = await svc.write_state(db_session, admirer, "web", "me", "k", "mine")

    assert doc.version == 1
    shared = await svc.read_state(db_session, admirer, "web", "shared", "k")
    assert shared.value == "orig"


async def test_advocate_can_write_shared(
    db_session: AsyncSession, test_legacy: Legacy, test_user_3: User
) -> None:
    advocate = _access(test_legacy, test_user_3, "advocate")
    doc = await svc.write_state(db_session, advocate, "web", "shared", "k", 1)
    assert doc.version == 1


async def test_private_documents_are_per_member(
    db_session: AsyncSession, creator: KnowledgeAccess, admirer: KnowledgeAccess
) -> None:
    await svc.write_state(db_session, creator, "web", "me", "k", "creator's")
    await svc.write_state(db_session, admirer, "web", "me", "k", "admirer's")

    with pytest.raises(svc.StateNotFound):
        await svc.read_state(db_session, admirer, "web", "shared", "k")
    assert (await svc.read_state(db_session, creator, "web", "me", "k")).value == (
        "creator's"
    )
    assert (await svc.read_state(db_session, admirer, "web", "me", "k")).value == (
        "admirer's"
    )


async def test_list_has_shared_and_own_private_only(
    db_session: AsyncSession, creator: KnowledgeAccess, admirer: KnowledgeAccess
) -> None:
    await svc.write_state(db_session, creator, "web", "shared", "s", 1)
    await svc.write_state(db_session, creator, "web", "me", "c", 1)
    await svc.write_state(db_session, admirer, "web", "me", "a", 1)

    items = await svc.list_state(db_session, admirer, "web")

    assert sorted((i.scope, i.key) for i in items) == [
        ("me", "a"),
        ("shared", "s"),
    ]


async def test_remove_then_read_reports_missing(
    db_session: AsyncSession, creator: KnowledgeAccess
) -> None:
    await svc.write_state(db_session, creator, "web", "shared", "k", 1)
    await svc.remove_state(db_session, creator, "web", "shared", "k")
    with pytest.raises(svc.StateNotFound):
        await svc.read_state(db_session, creator, "web", "shared", "k")
    with pytest.raises(svc.StateNotFound):
        await svc.remove_state(db_session, creator, "web", "shared", "k")


async def test_oversized_value_is_refused(
    db_session: AsyncSession, creator: KnowledgeAccess
) -> None:
    with pytest.raises(svc.ValueTooLarge):
        await svc.write_state(
            db_session, creator, "web", "me", "k", "x" * svc.MAX_VALUE_BYTES
        )
    assert await _count(db_session) == 0
    await svc.write_state(
        db_session, creator, "web", "me", "k", "x" * (svc.MAX_VALUE_BYTES - 2)
    )


async def test_document_limit_applies_to_new_keys_only(
    db_session: AsyncSession,
    creator: KnowledgeAccess,
    admirer: KnowledgeAccess,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(svc, "MAX_DOCUMENTS", 3)
    for i in range(3):
        await svc.write_state(db_session, creator, "web", "me", f"k{i}", i)

    with pytest.raises(svc.DocumentLimitReached):
        await svc.write_state(db_session, creator, "web", "me", "k3", 3)
    await svc.write_state(db_session, creator, "web", "me", "k0", "replaced")
    # Other owners and scopes are counted separately.
    await svc.write_state(db_session, admirer, "web", "me", "k3", 3)
    await svc.write_state(db_session, creator, "web", "shared", "k3", 3)
    assert await _count(db_session) == 5


async def test_no_foreign_key_to_or_from_knowledge_tables() -> None:
    state_tables = {"app_registrations", "app_state"}
    for table in Base.metadata.tables.values():
        for fk in table.foreign_keys:
            target = fk.column.table.name
            if table.name in state_tables:
                assert not target.startswith("kg_"), (table.name, target)
            if target in state_tables:
                assert not table.name.startswith("kg_"), (table.name, target)


async def test_write_counts_and_logs_without_the_value(
    db_session: AsyncSession,
    creator: KnowledgeAccess,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret: dict[str, Any] = {"note": "needle-in-the-haystack-7731"}
    created = WORLD_STATE_WRITES.labels(scope="shared", outcome="created")
    before = created._value.get()  # type: ignore[attr-defined]

    with caplog.at_level(logging.INFO, logger="app.services.app_state"):
        await svc.write_state(db_session, creator, "web", "shared", "k", secret)

    assert created._value.get() == before + 1  # type: ignore[attr-defined]
    records = [r for r in caplog.records if r.getMessage() == "world.state.written"]
    assert len(records) == 1
    assert "needle-in-the-haystack-7731" not in str(records[0].__dict__)
    assert records[0].__dict__["app_id"] == "web"
    assert records[0].__dict__["scope"] == "shared"
    assert records[0].__dict__["version"] == 1


async def test_refusals_are_counted(
    db_session: AsyncSession, creator: KnowledgeAccess, admirer: KnowledgeAccess
) -> None:
    forbidden = WORLD_STATE_WRITES.labels(scope="shared", outcome="forbidden")
    before = forbidden._value.get()  # type: ignore[attr-defined]
    with pytest.raises(svc.SharedWriteForbidden):
        await svc.write_state(db_session, admirer, "web", "shared", "k", 1)
    assert forbidden._value.get() == before + 1  # type: ignore[attr-defined]
