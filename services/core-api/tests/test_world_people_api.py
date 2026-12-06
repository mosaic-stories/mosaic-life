"""The World ``listPeople`` read over HTTP (story-told-by design D7, task 5.2).

``visible_people`` itself is covered in ``test_teller_visible_people.py``. This
file covers the route: who receives entries, the entry shape, the refusals, the
cache header, the span, and that reading notes no change.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import LegacyMember
from app.models.user import User
from app.models.world import WorldChange
from app.routes import world_people as world_people_routes
from app.services import world_snapshot as ws
from tests.conftest import create_auth_headers_for_user
from tests.test_teller_visible_people import Family, family  # noqa: F401

pytestmark = pytest.mark.asyncio


def _url(legacy_id: UUID) -> str:
    return f"/api/world/v1/legacies/{legacy_id}/people"


async def _read(client: AsyncClient, user: User, legacy_id: UUID) -> Response:
    return await client.get(_url(legacy_id), headers=create_auth_headers_for_user(user))


async def _outsider(db: AsyncSession) -> User:
    user = User(
        email="outsider@example.com",
        google_id="google_outsider",
        provider="google",
        provider_id="google_outsider",
        name="Outsider",
        username="outsider-0004",
    )
    db.add(user)
    await db.commit()
    return user


class TestAnswers:
    async def test_advocate_sees_subject_members_and_readable_people(
        self,
        client: AsyncClient,
        family: Family,  # noqa: F811
        test_user: User,
        test_user_2: User,
        test_user_3: User,
    ) -> None:
        response = await _read(client, test_user_2, family.legacy.id)

        assert response.status_code == 200
        people = response.json()["people"]
        assert [(p["kind"], p["name"]) for p in people] == [
            ("subject", "Ada Walsh"),
            ("person", "Iris Walsh"),  # teller of another member's private story
            ("person", "Mia Walsh"),  # created by the advocate
            ("person", "Sam Walsh"),  # tagged in a readable story's photo
            ("member", "Test User"),
            ("member", "Test User 2"),
            ("member", "Test User 3"),
            ("person", "Tom Walsh"),  # tagged in the gallery
        ]
        by_name = {p["name"]: p for p in people}
        assert set(by_name["Ada Walsh"]) == {"kind", "person_id", "user_id", "name"}
        assert by_name["Ada Walsh"]["person_id"] == str(family.subject.id)
        assert by_name["Iris Walsh"] == {
            "kind": "person",
            "person_id": str(family.private_teller.id),
            "user_id": None,
            "name": "Iris Walsh",
        }
        # A member with a person record carries both identifiers.
        assert by_name["Test User"] == {
            "kind": "member",
            "person_id": str(family.creator_person.id),
            "user_id": str(test_user.id),
            "name": "Test User",
        }
        assert by_name["Test User 3"]["user_id"] == str(test_user_3.id)
        # Tellers of unreadable stories and tags outside the legacy are absent.
        for hidden in ("Rose Walsh", "Dora Walsh", "Hal Walsh", "Otto Walsh"):
            assert hidden not in by_name

    async def test_admirer_receives_an_empty_list(
        self,
        client: AsyncClient,
        family: Family,  # noqa: F811
        test_user_3: User,
    ) -> None:
        response = await _read(client, test_user_3, family.legacy.id)

        assert response.status_code == 200
        assert response.json() == {"people": []}

    async def test_cache_header(
        self,
        client: AsyncClient,
        family: Family,  # noqa: F811
        test_user_2: User,
    ) -> None:
        response = await _read(client, test_user_2, family.legacy.id)
        assert response.headers["Cache-Control"] == "private, no-cache"


class TestRefusals:
    async def test_requires_a_session(
        self,
        client: AsyncClient,
        family: Family,  # noqa: F811
    ) -> None:
        response = await client.get(_url(family.legacy.id))
        assert response.status_code == 401

    async def test_non_member_and_unknown_legacy_get_the_same_403(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        family: Family,  # noqa: F811
    ) -> None:
        outsider = await _outsider(db_session)

        not_a_member = await _read(client, outsider, family.legacy.id)
        unknown = await _read(client, outsider, uuid4())

        assert not_a_member.status_code == 403
        assert unknown.status_code == 403
        assert unknown.json() == not_a_member.json()
        assert "Walsh" not in not_a_member.text

    async def test_pending_member_is_refused(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        family: Family,  # noqa: F811
    ) -> None:
        outsider = await _outsider(db_session)
        db_session.add(
            LegacyMember(
                legacy_id=family.legacy.id, user_id=outsider.id, role="pending"
            )
        )
        await db_session.commit()

        response = await _read(client, outsider, family.legacy.id)
        assert response.status_code == 403


class TestReadOnlyAndObservable:
    async def test_reading_notes_no_change(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        family: Family,  # noqa: F811
        test_user_2: User,
    ) -> None:
        legacy_id = family.legacy.id

        async def changes() -> int:
            result = await db_session.execute(
                select(func.count())
                .select_from(WorldChange)
                .where(WorldChange.legacy_id == legacy_id)
            )
            return int(result.scalar_one())

        head = await ws.read_head(db_session, legacy_id)
        rows = await changes()

        assert (await _read(client, test_user_2, legacy_id)).status_code == 200

        assert await ws.read_head(db_session, legacy_id) == head
        assert await changes() == rows

    async def test_span_carries_legacy_and_count(
        self,
        client: AsyncClient,
        family: Family,  # noqa: F811
        test_user_2: User,
        test_user_3: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        monkeypatch.setattr(world_people_routes, "tracer", provider.get_tracer("test"))

        await _read(client, test_user_2, family.legacy.id)
        await _read(client, test_user_3, family.legacy.id)

        spans = [
            dict(s.attributes or {})
            for s in exporter.get_finished_spans()
            if s.name == "world.people.read"
        ]
        legacy = str(family.legacy.id)
        assert spans == [
            {"legacy_id": legacy, "count": 8},
            {"legacy_id": legacy, "count": 0},
        ]
