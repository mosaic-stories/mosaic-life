"""App state ownership and the change log (world-api-foundation, group 13).

Covers the data export, legacy and account deletion, the ``state.updated``
change rows, and the separation between app state and knowledge.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app_state import AppState
from app.models.knowledge_graph import KgClaim, KgClaimEvidence, KgClaimVote, KgNode
from app.models.legacy import Legacy, LegacyMember
from app.models.person import Person
from app.models.user import User
from app.models.world import WorldChange
from app.schemas.account import DeleteAccountRequest
from app.services import app_state as svc
from app.services import legacy as legacy_service
from app.services import settings as settings_service
from app.services.knowledge_read import KnowledgeAccess
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture(params=["fk_on", "fk_off"])
async def fk_mode(db_session: AsyncSession, request: Any) -> AsyncGenerator[str, None]:
    """Run with SQLite foreign keys on (as PostgreSQL) and off (its default).

    Deletion must clear app state either way: the services delete explicitly,
    and PostgreSQL's ``ON DELETE`` actions are a second guarantee.
    """
    if db_session.bind.dialect.name != "sqlite" or request.param == "fk_off":
        yield request.param
        return
    await db_session.commit()
    await db_session.execute(text("PRAGMA foreign_keys=ON"))
    yield request.param
    await db_session.rollback()
    await db_session.execute(text("PRAGMA foreign_keys=OFF"))


def _access(legacy: Legacy, user: User, role: str) -> KnowledgeAccess:
    return KnowledgeAccess(
        user_id=user.id,
        legacy_id=legacy.id,
        role=role,
        can_review=role in ("creator", "admin", "advocate"),
    )


async def _states(db: AsyncSession, **where: Any) -> list[AppState]:
    query = select(AppState).order_by(AppState.key)
    for name, value in where.items():
        query = query.where(getattr(AppState, name) == value)
    db.expire_all()
    return list((await db.execute(query)).scalars().all())


async def _delete_account(db: AsyncSession, user_id: UUID) -> None:
    token, _ = settings_service.create_account_deletion_token(user_id)
    await settings_service.delete_user_account(
        db,
        user_id,
        DeleteAccountRequest(confirmation_token=token, confirmation_text="DELETE"),
    )


async def _state_changes(db: AsyncSession) -> list[WorldChange]:
    return list(
        (
            await db.execute(
                select(WorldChange)
                .where(WorldChange.kind == "state.updated")
                .order_by(WorldChange.id)
            )
        )
        .scalars()
        .all()
    )


class TestExport:
    async def test_export_has_private_documents_and_shared_ones_of_created_legacies(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        # test_user created both legacies; test_user_2 is a member of the first
        # and the creator of a third.
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate"
            )
        )
        person = Person(canonical_name="Theirs")
        db_session.add(person)
        await db_session.flush()
        theirs = Legacy(
            name="Theirs",
            created_by=test_user_2.id,
            visibility="private",
            person_id=person.id,
        )
        db_session.add(theirs)
        await db_session.flush()
        db_session.add(
            LegacyMember(legacy_id=theirs.id, user_id=test_user.id, role="admirer")
        )
        await db_session.commit()

        me_1 = _access(test_legacy, test_user, "creator")
        me_2 = _access(test_legacy_2, test_user, "creator")
        me_3 = _access(theirs, test_user, "admirer")
        other = _access(test_legacy, test_user_2, "advocate")
        other_own = _access(theirs, test_user_2, "creator")
        await svc.write_state(db_session, me_1, "web", "me", "pref", {"a": 1})
        await svc.write_state(db_session, me_1, "web", "shared", "board", [1, 2])
        await svc.write_state(db_session, me_1, "web", "shared", "board", [1, 2, 3])
        await svc.write_state(db_session, me_2, "web", "me", "pref", "second")
        await svc.write_state(db_session, me_3, "web", "me", "pref", "in theirs")
        # Not the exporting user's: someone else's private document, and a
        # shared document in a legacy the user does not own.
        await svc.write_state(db_session, other, "web", "me", "secret", "no")
        await svc.write_state(db_session, other_own, "web", "shared", "theirs", "no")

        token, _ = settings_service._create_export_token(test_user.id)
        data = await settings_service.get_user_data_export(
            db_session, test_user.id, token
        )

        by_key = {(a["legacy_id"], a["scope"], a["key"]): a for a in data["apps"]}
        assert set(by_key) == {
            (str(test_legacy.id), "me", "pref"),
            (str(test_legacy.id), "shared", "board"),
            (str(test_legacy_2.id), "me", "pref"),
            (str(theirs.id), "me", "pref"),
        }
        board = by_key[(str(test_legacy.id), "shared", "board")]
        assert (board["app_id"], board["value"], board["version"]) == (
            "web",
            [1, 2, 3],
            2,
        )
        assert board["updated_at"]
        assert by_key[(str(theirs.id), "me", "pref")]["value"] == "in theirs"

    async def test_export_without_app_state_has_an_empty_section(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        token, _ = settings_service._create_export_token(test_user.id)
        data = await settings_service.get_user_data_export(
            db_session, test_user.id, token
        )
        assert data["apps"] == []


class TestDeletion:
    async def test_deleting_a_legacy_leaves_no_app_state_for_it(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate"
            )
        )
        await db_session.commit()
        gone, kept = test_legacy.id, test_legacy_2.id
        for legacy in (test_legacy, test_legacy_2):
            await svc.write_state(
                db_session,
                _access(legacy, test_user, "creator"),
                "web",
                "shared",
                "s",
                1,
            )
            await svc.write_state(
                db_session, _access(legacy, test_user, "creator"), "web", "me", "m", 1
            )
        await svc.write_state(
            db_session,
            _access(test_legacy, test_user_2, "advocate"),
            "web",
            "me",
            "m",
            2,
        )

        await legacy_service.delete_legacy(db_session, test_user.id, gone)

        assert await _states(db_session, legacy_id=gone) == []
        assert len(await _states(db_session, legacy_id=kept)) == 2

    async def test_deleting_an_account_removes_private_and_unnames_shared(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        # test_legacy is not created by test_user_2, so it survives them.
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate"
            )
        )
        await db_session.commit()
        mine = _access(test_legacy, test_user_2, "advocate")
        owner = _access(test_legacy, test_user, "creator")
        await svc.write_state(db_session, mine, "web", "me", "private", "x")
        await svc.write_state(db_session, mine, "web", "shared", "board", "by them")
        await svc.write_state(db_session, owner, "web", "shared", "other", "by owner")
        await svc.write_state(db_session, owner, "web", "me", "owner-private", "y")
        leaving, owner_id = test_user_2.id, test_user.id

        await _delete_account(db_session, leaving)

        rows = {(r.key, r.user_id): r for r in await _states(db_session)}
        assert set(rows) == {
            ("board", None),
            ("other", None),
            ("owner-private", owner_id),
        }
        assert rows[("board", None)].value == "by them"
        assert rows[("board", None)].updated_by_user_id is None
        assert rows[("other", None)].updated_by_user_id == owner_id

    async def test_deleting_the_creator_removes_their_legacies_app_state(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate"
            )
        )
        await db_session.commit()
        await svc.write_state(
            db_session,
            _access(test_legacy, test_user_2, "advocate"),
            "web",
            "me",
            "m",
            1,
        )
        legacy_id = test_legacy.id

        await _delete_account(db_session, test_user.id)

        assert await _states(db_session, legacy_id=legacy_id) == []


class TestStateUpdatedChanges:
    @pytest.fixture(autouse=True)
    def _tripwire(self, world_tripwire: Any) -> None:
        # Every commit that touches app state must note a change.
        world_tripwire.track(AppState)

    async def test_shared_write_and_removal_are_noted_for_everyone(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        access = _access(test_legacy, test_user, "creator")

        await svc.write_state(db_session, access, "web", "shared", "board:1", "a")
        await svc.write_state(db_session, access, "web", "shared", "board:1", "b")
        await svc.remove_state(db_session, access, "web", "shared", "board:1")

        changes = await _state_changes(db_session)
        assert [
            (c.ref_type, c.ref_id, c.ref_key, c.audience_user_id) for c in changes
        ] == [("state", None, "web:shared:board:1", None)] * 3
        assert [c.legacy_id for c in changes] == [test_legacy.id] * 3
        assert len({c.version for c in changes}) == 3

    async def test_private_write_and_removal_are_addressed_to_the_owner(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="admirer"
            )
        )
        await db_session.commit()
        access = _access(test_legacy, test_user_2, "admirer")

        await svc.write_state(db_session, access, "web", "me", "pref", 1)
        await svc.remove_state(db_session, access, "web", "me", "pref")

        changes = await _state_changes(db_session)
        assert [(c.ref_key, c.audience_user_id) for c in changes] == [
            ("web:me:pref", test_user_2.id)
        ] * 2

    async def test_refused_and_failed_writes_note_nothing(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="admirer"
            )
        )
        await db_session.commit()
        owner = _access(test_legacy, test_user, "creator")
        admirer = _access(test_legacy, test_user_2, "admirer")
        await svc.write_state(db_session, owner, "web", "shared", "k", 1)
        before = len(await _state_changes(db_session))

        with pytest.raises(svc.SharedWriteForbidden):
            await svc.write_state(db_session, admirer, "web", "shared", "k", 2)
        with pytest.raises(svc.VersionConflict):
            await svc.write_state(
                db_session, owner, "web", "shared", "k", 2, if_match=9
            )
        with pytest.raises(svc.VersionConflict):
            await svc.write_state(
                db_session, owner, "web", "shared", "k", 2, create_only=True
            )
        with pytest.raises(svc.StateNotFound):
            await svc.remove_state(db_session, owner, "web", "shared", "absent")
        with pytest.raises(svc.AppNotRegistered):
            await svc.write_state(db_session, owner, "nope", "shared", "k", 1)

        assert len(await _state_changes(db_session)) == before


async def _count(db: AsyncSession, model: type) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _kg_counts(db: AsyncSession) -> dict[str, int]:
    return {
        m.__name__: await _count(db, m)
        for m in (KgNode, KgClaim, KgClaimEvidence, KgClaimVote)
    }


class TestSeparation:
    async def test_state_writes_leave_the_snapshot_etag_unchanged(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        url = f"/api/world/v1/legacies/{kg_world.legacy.id}/world"

        async def etag(user: User) -> str:
            response = await client.get(url, headers=create_auth_headers_for_user(user))
            assert response.status_code == 200
            return response.headers["etag"]

        owner, member = kg_world.owner, kg_world.member
        before = {owner.id: await etag(owner), member.id: await etag(member)}

        writer = _access(kg_world.legacy, member, "advocate")
        await svc.write_state(
            db_session,
            writer,
            "web",
            "shared",
            "board",
            {"node": str(kg_world.chicago_story.id)},
        )
        await svc.write_state(db_session, writer, "web", "me", "pref", {"x": 1})
        await svc.remove_state(db_session, writer, "web", "shared", "board")

        assert await etag(owner) == before[owner.id]
        assert await etag(member) == before[member.id]
        # The snapshot answers a conditional request with 304.
        response = await client.get(
            url,
            headers={
                **create_auth_headers_for_user(member),
                "If-None-Match": before[member.id],
            },
        )
        assert response.status_code == 304

    async def test_removing_all_app_state_leaves_knowledge_untouched(
        self, db_session: AsyncSession, kg_world: World
    ) -> None:
        before = await _kg_counts(db_session)
        assert before["KgNode"] > 0 and before["KgClaim"] > 0
        owner = _access(kg_world.legacy, kg_world.owner, "creator")
        member = _access(kg_world.legacy, kg_world.member, "advocate")
        for access in (owner, member):
            await svc.write_state(db_session, access, "web", "me", "p", 1)
        await svc.write_state(db_session, owner, "web", "shared", "s", 1)
        assert await _kg_counts(db_session) == before

        await svc.remove_state(db_session, owner, "web", "me", "p")
        await svc.remove_state(db_session, member, "web", "me", "p")
        await svc.remove_state(db_session, owner, "web", "shared", "s")

        assert await _count(db_session, AppState) == 0
        assert await _kg_counts(db_session) == before
