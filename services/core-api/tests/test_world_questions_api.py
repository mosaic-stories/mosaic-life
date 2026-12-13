"""The questions read over HTTP (``world-questions`` spec, question-engine 4.2)."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.question_response import QuestionResponse
from app.models.user import User
from app.models.world import WorldChange
from app.services import world_snapshot as ws
from app.services.questions.responses import upsert_response
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World

pytestmark = pytest.mark.asyncio


def _url(legacy_id: UUID | Legacy, query: str = "") -> str:
    lid = legacy_id.id if isinstance(legacy_id, Legacy) else legacy_id
    return f"/api/world/v1/legacies/{lid}/questions{query}"


async def _ask(
    client: AsyncClient,
    user: User,
    legacy: Legacy,
    query: str = "",
    **headers: str,
) -> Response:
    return await client.get(
        _url(legacy, query),
        headers={**create_auth_headers_for_user(user), **headers},
    )


class TestRefusals:
    async def test_requires_a_session(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        assert (await client.get(_url(kg_world.legacy))).status_code == 401

    async def test_non_member_and_missing_legacy_get_the_same_403(
        self, client: AsyncClient, kg_world: World, test_user_3: User
    ) -> None:
        headers = create_auth_headers_for_user(test_user_3)
        not_a_member = await client.get(_url(kg_world.legacy), headers=headers)
        missing = await client.get(_url(uuid4()), headers=headers)

        assert not_a_member.status_code == 403
        assert missing.json() == not_a_member.json()
        assert "questions" not in not_a_member.json()

    async def test_unknown_lens_is_422_and_returns_no_questions(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _ask(client, kg_world.member, kg_world.legacy, "?lens=map")

        assert response.status_code == 422
        assert "questions" not in response.json()

    @pytest.mark.parametrize("limit", ["0", "21", "-1", "abc"])
    async def test_limit_out_of_range_is_422(
        self, client: AsyncClient, kg_world: World, limit: str
    ) -> None:
        response = await _ask(
            client, kg_world.member, kg_world.legacy, f"?limit={limit}"
        )
        assert response.status_code == 422


class TestAnswers:
    async def test_advocate_gets_questions(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _ask(client, kg_world.member, kg_world.legacy)

        assert response.status_code == 200
        body = response.json()
        assert body["viewer"] == {"role": "advocate", "can_review": True}
        assert len(body["questions"]) == 3  # default limit
        assert body["has_more"] is True
        first = body["questions"][0]
        assert set(first) == {"id", "lens", "kind", "text", "gap", "answer_with"}
        assert first["kind"] == "gap"
        assert first["gap"]["rule"] == "no_home"
        assert first["gap"]["node_id"] is None
        assert first["gap"]["reason"]
        assert first["answer_with"] == ["story", "conversation", "recording"]
        assert response.headers["Cache-Control"] == "private, no-cache"
        assert response.headers["ETag"].startswith('W/"')

    async def test_limit_and_lens(self, client: AsyncClient, kg_world: World) -> None:
        response = await _ask(
            client, kg_world.member, kg_world.legacy, "?lens=house&limit=20"
        )

        body = response.json()
        assert response.status_code == 200
        assert body["has_more"] is False
        assert {q["lens"] for q in body["questions"]} == {"house"}
        assert any(q["kind"] == "starter" for q in body["questions"])

    async def test_owner_gets_questions_too(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _ask(client, kg_world.owner, kg_world.legacy)
        assert response.status_code == 200
        assert response.json()["questions"]

    async def test_admirer_gets_an_empty_list(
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
        assert response.json() == {
            "viewer": {"role": "admirer", "can_review": False},
            "questions": [],
            "has_more": False,
        }
        assert response.headers["Cache-Control"] == "private, no-cache"

    async def test_admirer_can_revalidate_too(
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
        first = await _ask(client, test_user_3, kg_world.legacy)

        again = await _ask(
            client,
            test_user_3,
            kg_world.legacy,
            **{"If-None-Match": first.headers["ETag"]},
        )

        assert again.status_code == 304


class TestConditional:
    async def test_matching_tag_answers_304_without_a_body(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        first = await _ask(client, kg_world.member, kg_world.legacy)
        etag = first.headers["ETag"]

        again = await _ask(
            client, kg_world.member, kg_world.legacy, **{"If-None-Match": etag}
        )

        assert again.status_code == 304
        assert again.content == b""
        assert again.headers["ETag"] == etag
        assert again.headers["Cache-Control"] == "private, no-cache"

    async def test_a_stale_tag_gets_the_full_answer(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _ask(
            client,
            kg_world.member,
            kg_world.legacy,
            **{"If-None-Match": 'W/"nope"'},
        )
        assert response.status_code == 200

    async def test_tag_depends_on_lens_and_limit(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        plain = await _ask(client, kg_world.member, kg_world.legacy)
        house = await _ask(client, kg_world.member, kg_world.legacy, "?lens=house")
        more = await _ask(client, kg_world.member, kg_world.legacy, "?limit=5")

        assert len({r.headers["ETag"] for r in (plain, house, more)}) == 3

    async def test_a_recorded_response_gives_a_new_tag_and_list(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        first = await _ask(client, kg_world.member, kg_world.legacy)
        etag = first.headers["ETag"]
        top = first.json()["questions"][0]["id"]

        await upsert_response(
            db_session,
            user_id=kg_world.member.id,
            legacy_id=kg_world.legacy.id,
            question_key=top,
            response="put_away",
        )
        await db_session.commit()
        after = await _ask(
            client, kg_world.member, kg_world.legacy, **{"If-None-Match": etag}
        )

        assert after.status_code == 200
        assert after.headers["ETag"] != etag
        assert top not in {q["id"] for q in after.json()["questions"]}

    async def test_another_members_response_does_not_move_my_tag(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        first = await _ask(client, kg_world.member, kg_world.legacy)
        top = first.json()["questions"][0]["id"]
        await upsert_response(
            db_session,
            user_id=kg_world.owner.id,
            legacy_id=kg_world.legacy.id,
            question_key=top,
            response="answered",
        )
        await db_session.commit()

        again = await _ask(
            client,
            kg_world.member,
            kg_world.legacy,
            **{"If-None-Match": first.headers["ETag"]},
        )

        assert again.status_code == 304


class TestReadOnly:
    async def test_asking_writes_nothing_and_notes_no_change(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        legacy_id = kg_world.legacy.id
        head = await ws.read_head(db_session, legacy_id)
        changes = (
            await db_session.execute(select(func.count()).select_from(WorldChange))
        ).scalar_one()

        response = await _ask(client, kg_world.member, kg_world.legacy)
        assert response.status_code == 200

        assert await ws.read_head(db_session, legacy_id) == head
        assert (
            await db_session.execute(select(func.count()).select_from(WorldChange))
        ).scalar_one() == changes
        assert (
            await db_session.execute(select(func.count()).select_from(QuestionResponse))
        ).scalar_one() == 0
