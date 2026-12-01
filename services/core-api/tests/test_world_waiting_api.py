"""The waiting read over HTTP (``world-waiting`` spec, overview-waiting-card).

The service itself is covered in ``test_world_waiting.py``. This file covers the
route: refusals, who is told what, the cache header, and that asking changes
nothing (change-log head, sync, event streams).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.user import User
from app.models.world import WorldChange
from app.services import world_events as svc
from app.services import world_snapshot as ws
from app.services.world_events import WorldEventWatcher
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World
from tests.test_world_event_delivery import connect, watcher  # noqa: F401

pytestmark = pytest.mark.asyncio


def _url(legacy_id: UUID | Legacy, suffix: str = "waiting") -> str:
    lid = legacy_id.id if isinstance(legacy_id, Legacy) else legacy_id
    return f"/api/world/v1/legacies/{lid}/{suffix}"


async def _ask(client: AsyncClient, user: User, legacy: Legacy) -> Response:
    return await client.get(_url(legacy), headers=create_auth_headers_for_user(user))


async def _change_count(db: AsyncSession, legacy_id: UUID) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(WorldChange)
        .where(WorldChange.legacy_id == legacy_id)
    )
    return int(result.scalar_one())


class TestRefusals:
    async def test_requires_a_session(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await client.get(_url(kg_world.legacy))
        assert response.status_code == 401

    async def test_non_member_and_missing_legacy_get_the_same_403(
        self, client: AsyncClient, kg_world: World, test_user_3: User
    ) -> None:
        headers = create_auth_headers_for_user(test_user_3)
        not_a_member = await client.get(_url(kg_world.legacy), headers=headers)
        missing = await client.get(_url(uuid4()), headers=headers)

        assert not_a_member.status_code == 403
        assert missing.status_code == 403
        assert missing.json() == not_a_member.json()
        # Nothing in the body names the legacy or a detail.
        text = not_a_member.text
        assert str(kg_world.legacy.id) not in text
        assert "Aunt Rose" not in text


class TestAnswers:
    async def test_admirer_is_told_nothing(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=kg_world.legacy.id, user_id=test_user_3.id, role="admirer"
            )
        )
        await db_session.commit()

        response = await _ask(client, test_user_3, kg_world.legacy)

        assert response.status_code == 200
        body = response.json()
        assert body["viewer"] == {"role": "admirer", "can_review": False}
        assert body["details"] == {"count": 0, "newest_at": None, "sample": []}

    async def test_reviewer_gets_count_sample_and_newest_time(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _ask(client, kg_world.member, kg_world.legacy)

        assert response.status_code == 200
        body = response.json()
        assert body["viewer"] == {"role": "advocate", "can_review": True}
        details = body["details"]
        assert details["count"] >= 3
        assert len(details["sample"]) == 3
        assert details["newest_at"] is not None
        assert set(details["sample"][0]) == {"id", "type", "name"}

    async def test_cache_header(self, client: AsyncClient, kg_world: World) -> None:
        response = await _ask(client, kg_world.member, kg_world.legacy)
        assert response.headers["Cache-Control"] == "private, no-cache"


class TestReadOnly:
    async def test_asking_notes_no_change_and_sends_nothing(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        watcher: WorldEventWatcher,  # noqa: F811
        kg_world: World,
    ) -> None:
        legacy_id = kg_world.legacy.id
        headers = create_auth_headers_for_user(kg_world.member)
        first = await client.get(_url(legacy_id, "world"), headers=headers)
        cursor = first.json()["cursor"]
        sub = await connect(db_session, kg_world, kg_world.member)
        head = await ws.read_head(db_session, legacy_id)
        rows = await _change_count(db_session, legacy_id)

        response = await _ask(client, kg_world.member, kg_world.legacy)
        assert response.status_code == 200

        assert await ws.read_head(db_session, legacy_id) == head
        assert await _change_count(db_session, legacy_id) == rows
        delta: dict[str, Any] = (
            await client.get(_url(legacy_id, f"world?since={cursor}"), headers=headers)
        ).json()
        assert delta["mode"] == "delta"
        assert not any(delta[k] for k in ("nodes", "claims", "stories", "users"))
        assert await svc.on_wake(sub) == []
