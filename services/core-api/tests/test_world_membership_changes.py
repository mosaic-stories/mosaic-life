"""Membership, legacy and profile changes are noted in the world log
(world-api-foundation, task group 5)."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invitation import Invitation
from app.models.legacy import Legacy, LegacyMember
from app.models.user import User
from app.models.world import WorldChange
from app.schemas.legacy import LegacyCreate, LegacyUpdate
from app.schemas.preferences import ProfileUpdateRequest
from app.schemas.profile import ProfileUpdate
from app.services import legacy as legacy_service
from app.services import legacy_access_request as access_request_service
from app.services import member as member_service
from app.services import profile as profile_service
from app.services import settings as settings_service
from app.services.invitation import accept_invitation
from app.services.legacy import note_member_changed
from tests.legacy_tripwire import legacy_tripwire  # noqa: F401


async def _log(db: AsyncSession, legacy_id) -> list[WorldChange]:
    rows = await db.execute(
        select(WorldChange)
        .where(WorldChange.legacy_id == legacy_id)
        .order_by(WorldChange.id)
    )
    return list(rows.scalars())


async def _add_member(
    db: AsyncSession, legacy: Legacy, user: User, role: str = "admirer"
) -> int:
    """Seed a member the way the services would; returns the log length."""
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role=role))
    note_member_changed(db, legacy.id, user.id)
    await db.commit()
    return len(await _log(db, legacy.id))


async def _only_new(db: AsyncSession, legacy: Legacy, seen: int) -> WorldChange:
    rows = (await _log(db, legacy.id))[seen:]
    assert len(rows) == 1
    return rows[0]


def _assert_member_changed(row: WorldChange, user: User) -> None:
    assert row.kind == "member.changed"
    assert row.ref_type == "member"
    assert row.ref_id == user.id
    assert row.audience_user_id == user.id


@pytest.mark.asyncio
class TestMembershipChangesNoted:
    async def test_create_legacy_notes_creator(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        created = await legacy_service.create_legacy(
            db_session, test_user.id, LegacyCreate(name="Fresh Legacy")
        )
        rows = await _log(db_session, created.id)
        assert len(rows) == 1
        _assert_member_changed(rows[0], test_user)

    async def test_accept_invitation(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        db_session.add(
            Invitation(
                legacy_id=test_legacy.id,
                email=test_user_2.email,
                role="advocate",
                invited_by=test_user.id,
                token="world-token",
                expires_at=datetime.now(timezone.utc) + timedelta(days=7),
            )
        )
        await db_session.commit()
        await accept_invitation(db_session, "world-token", test_user_2.id)
        _assert_member_changed(await _only_new(db_session, test_legacy, 0), test_user_2)

    async def test_approve_request(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        req = await access_request_service.submit_request(
            db_session, test_user_2.id, test_legacy.id, "advocate"
        )
        await access_request_service.approve_request(
            db_session, test_legacy.id, req.id, test_user.id
        )
        _assert_member_changed(await _only_new(db_session, test_legacy, 0), test_user_2)

    async def test_change_member_role(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        seen = await _add_member(db_session, test_legacy, test_user_2)
        await member_service.change_member_role(
            db_session, test_legacy.id, test_user_2.id, "advocate", test_user.id
        )
        _assert_member_changed(
            await _only_new(db_session, test_legacy, seen), test_user_2
        )

    async def test_remove_member(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        seen = await _add_member(db_session, test_legacy, test_user_2)
        await member_service.remove_member(
            db_session, test_legacy.id, test_user_2.id, test_user.id
        )
        _assert_member_changed(
            await _only_new(db_session, test_legacy, seen), test_user_2
        )

    async def test_leave_legacy(
        self,
        db_session: AsyncSession,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        seen = await _add_member(db_session, test_legacy, test_user_2)
        await member_service.leave_legacy(db_session, test_legacy.id, test_user_2.id)
        _assert_member_changed(
            await _only_new(db_session, test_legacy, seen), test_user_2
        )

    async def test_remove_legacy_member(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        seen = await _add_member(db_session, test_legacy, test_user_2)
        await legacy_service.remove_legacy_member(
            db_session, test_user.id, test_legacy.id, test_user_2.id
        )
        _assert_member_changed(
            await _only_new(db_session, test_legacy, seen), test_user_2
        )

    async def test_rejected_change_notes_nothing(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        legacy_id = test_legacy.id
        with pytest.raises(HTTPException):
            await member_service.leave_legacy(db_session, legacy_id, test_user.id)
        assert await _log(db_session, legacy_id) == []


@pytest.mark.asyncio
class TestLegacyChangesNoted:
    async def test_name_change_is_noted(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        await legacy_service.update_legacy(
            db_session, test_user.id, test_legacy.id, LegacyUpdate(name="Renamed")
        )
        row = await _only_new(db_session, test_legacy, 0)
        assert (row.kind, row.ref_type, row.ref_id) == (
            "legacy.updated",
            "legacy",
            test_legacy.id,
        )
        assert row.audience_user_id is None

    async def test_other_fields_and_same_name_are_not_noted(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        await legacy_service.update_legacy(
            db_session,
            test_user.id,
            test_legacy.id,
            LegacyUpdate(name=test_legacy.name, biography="A new biography"),
        )
        assert await _log(db_session, test_legacy.id) == []


@pytest.mark.asyncio
class TestUserChangesNoted:
    async def test_update_profile_name(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        await profile_service.update_profile(
            db_session, test_user.id, ProfileUpdate(name="New Display Name")
        )
        for legacy in (test_legacy, test_legacy_2):
            row = await _only_new(db_session, legacy, 0)
            assert (row.kind, row.ref_type, row.ref_id) == (
                "user.updated",
                "user",
                test_user.id,
            )
            assert row.audience_user_id is None

    async def test_update_user_profile_name(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        await settings_service.update_user_profile(
            db_session, test_user.id, ProfileUpdateRequest(name="Another Name")
        )
        for legacy in (test_legacy, test_legacy_2):
            row = await _only_new(db_session, legacy, 0)
            assert (row.kind, row.ref_id) == ("user.updated", test_user.id)

    async def test_unchanged_name_and_other_fields_are_not_noted(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ) -> None:
        await profile_service.update_profile(
            db_session, test_user.id, ProfileUpdate(name=test_user.name, bio="Hello")
        )
        await settings_service.update_user_profile(
            db_session,
            test_user.id,
            ProfileUpdateRequest(name=test_user.name, bio="Hi"),
        )
        assert await _log(db_session, test_legacy.id) == []
