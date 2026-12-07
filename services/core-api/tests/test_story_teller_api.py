"""Route tests for a story's teller on create, update and the story reads
(``story-told-by`` task 3.2; ``story-tellers`` and ``story-authoring`` specs)."""

from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from tests.conftest import create_auth_headers_for_user


def _body(legacy: Legacy, **extra: Any) -> dict[str, Any]:
    return {
        "title": "A memory",
        "content": "Some words.",
        "visibility": "private",
        "legacies": [{"legacy_id": str(legacy.id), "role": "primary", "position": 0}],
        **extra,
    }


@pytest_asyncio.fixture
async def member_legacy(
    db_session: AsyncSession, test_legacy: Legacy, test_user_2: User
) -> Legacy:
    """``test_legacy`` with ``test_user_2`` as an advocate."""
    db_session.add(
        LegacyMember(legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate")
    )
    await db_session.commit()
    return test_legacy


async def _create(
    client: AsyncClient, headers: dict[str, str], legacy: Legacy, **extra: Any
) -> Any:
    return await client.post(
        "/api/stories/", json=_body(legacy, **extra), headers=headers
    )


class TestCreateWithTeller:
    @pytest.mark.asyncio
    async def test_no_teller_by_default(
        self, client: AsyncClient, auth_headers: dict[str, str], test_legacy: Legacy
    ):
        response = await _create(client, auth_headers, test_legacy)
        assert response.status_code == 201
        assert response.json()["teller"] is None

    @pytest.mark.asyncio
    async def test_subject_without_account_needs_confirmation(
        self, client: AsyncClient, auth_headers: dict[str, str], test_legacy: Legacy
    ):
        teller = {"kind": "subject", "legacy_id": str(test_legacy.id)}
        refused = await _create(client, auth_headers, test_legacy, teller=teller)
        assert refused.status_code == 422

        response = await _create(
            client,
            auth_headers,
            test_legacy,
            teller={**teller, "confirmation": "deceased"},
        )
        assert response.status_code == 201
        result = response.json()["teller"]
        assert result["kind"] == "subject"
        assert result["name"] == test_legacy.name
        assert result["confirmation"] == "deceased"
        assert result["confirmed_by"] is not None

    @pytest.mark.asyncio
    async def test_member_teller_and_detail(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
    ):
        response = await _create(
            client,
            auth_headers,
            member_legacy,
            teller={"kind": "member", "user_id": str(test_user_2.id)},
        )
        assert response.status_code == 201
        teller = response.json()["teller"]
        assert teller["kind"] == "member"
        assert teller["user_id"] == str(test_user_2.id)
        assert teller["name"] == test_user_2.name
        assert teller["confirmation"] is None

        story_id = response.json()["id"]
        detail = await client.get(f"/api/stories/{story_id}", headers=auth_headers)
        assert detail.status_code == 200
        assert detail.json()["teller"]["user_id"] == str(test_user_2.id)

    @pytest.mark.asyncio
    async def test_new_person_teller(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        test_legacy: Legacy,
        db_session: AsyncSession,
    ):
        response = await _create(
            client,
            auth_headers,
            test_legacy,
            teller={"kind": "new", "name": "Rose Walsh", "confirmation": "knows"},
        )
        assert response.status_code == 201
        teller = response.json()["teller"]
        assert teller["kind"] == "person"
        assert teller["name"] == "Rose Walsh"
        assert teller["confirmation"] == "knows"

        story = await db_session.get(Story, UUID(response.json()["id"]))
        assert story is not None
        assert story.teller_person_id == UUID(teller["person_id"])

    @pytest.mark.asyncio
    async def test_refused_teller_creates_no_story(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        test_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        """A non-member cannot be named; the story is not created."""
        legacy_id = str(test_legacy.id)  # a rollback expires loaded objects
        response = await _create(
            client,
            auth_headers,
            test_legacy,
            teller={"kind": "member", "user_id": str(test_user_2.id)},
        )
        assert response.status_code == 422
        # The request's session is closed (rolled back) in production; the
        # test shares one session, so roll back here.
        await db_session.rollback()
        listed = await client.get(
            "/api/stories/", params={"legacy_id": legacy_id}, headers=auth_headers
        )
        assert listed.json() == []

    @pytest.mark.asyncio
    async def test_unknown_teller_kind_is_a_validation_error(
        self, client: AsyncClient, auth_headers: dict[str, str], test_legacy: Legacy
    ):
        response = await _create(
            client, auth_headers, test_legacy, teller={"kind": "robot"}
        )
        assert response.status_code == 422


class TestUpdateTeller:
    async def _story(
        self,
        client: AsyncClient,
        headers: dict[str, str],
        legacy: Legacy,
        **extra: Any,
    ) -> str:
        response = await _create(client, headers, legacy, **extra)
        assert response.status_code == 201
        return str(response.json()["id"])

    @pytest.mark.asyncio
    async def test_set_keep_and_clear(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
    ):
        story_id = await self._story(client, auth_headers, member_legacy)

        # Set
        response = await client.put(
            f"/api/stories/{story_id}",
            json={"teller": {"kind": "member", "user_id": str(test_user_2.id)}},
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["teller"]["user_id"] == str(test_user_2.id)

        # Omitted leaves it unchanged
        response = await client.put(
            f"/api/stories/{story_id}",
            json={"title": "Renamed"},
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["teller"]["user_id"] == str(test_user_2.id)

        # Explicit null clears it
        response = await client.put(
            f"/api/stories/{story_id}", json={"teller": None}, headers=auth_headers
        )
        assert response.status_code == 200
        assert response.json()["teller"] is None
        detail = await client.get(f"/api/stories/{story_id}", headers=auth_headers)
        assert detail.json()["teller"] is None

    @pytest.mark.asyncio
    async def test_change_replaces_confirmation(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
    ):
        story_id = await self._story(
            client,
            auth_headers,
            member_legacy,
            teller={"kind": "new", "name": "Rose Walsh", "confirmation": "knows"},
        )
        response = await client.put(
            f"/api/stories/{story_id}",
            json={"teller": {"kind": "member", "user_id": str(test_user_2.id)}},
            headers=auth_headers,
        )
        assert response.status_code == 200
        teller = response.json()["teller"]
        assert teller["kind"] == "member"
        assert teller["confirmation"] is None
        assert teller["confirmed_by"] is None

    @pytest.mark.asyncio
    async def test_refused_choice_leaves_story_unchanged(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        test_legacy: Legacy,
        test_person: Person,
    ):
        story_id = await self._story(client, auth_headers, test_legacy)
        response = await client.put(
            f"/api/stories/{story_id}",
            json={
                "title": "Should not stick",
                "teller": {"kind": "subject", "legacy_id": str(test_legacy.id)},
            },
            headers=auth_headers,
        )
        assert response.status_code == 422  # confirmation missing
        detail = await client.get(f"/api/stories/{story_id}", headers=auth_headers)
        assert detail.json()["teller"] is None

    @pytest.mark.asyncio
    async def test_non_author_update_is_refused(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user: User,
        test_user_2: User,
    ):
        story_id = await self._story(
            client,
            auth_headers,
            member_legacy,
            teller={"kind": "new", "name": "Rose Walsh", "confirmation": "knows"},
        )
        other = create_auth_headers_for_user(test_user_2)
        for body in (
            {"teller": {"kind": "member", "user_id": str(test_user_2.id)}},
            {"teller": None},
        ):
            response = await client.put(
                f"/api/stories/{story_id}", json=body, headers=other
            )
            assert response.status_code == 403

        detail = await client.get(f"/api/stories/{story_id}", headers=auth_headers)
        assert detail.json()["teller"]["name"] == "Rose Walsh"

    @pytest.mark.asyncio
    async def test_confirmation_only_for_author(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
    ):
        story_id = await self._story(
            client,
            auth_headers,
            member_legacy,
            teller={"kind": "new", "name": "Rose Walsh", "confirmation": "knows"},
        )
        as_author = (
            await client.get(f"/api/stories/{story_id}", headers=auth_headers)
        ).json()["teller"]
        assert as_author["confirmation"] == "knows"

        other = create_auth_headers_for_user(test_user_2)
        as_member = (
            await client.get(f"/api/stories/{story_id}", headers=other)
        ).json()["teller"]
        assert as_member["name"] == "Rose Walsh"
        assert as_member["confirmation"] is None
        assert as_member["confirmed_by"] is None
        assert as_member["confirmed_at"] is None

        listed = await client.get(
            "/api/stories/", params={"legacy_id": str(member_legacy.id)}, headers=other
        )
        assert listed.json()[0]["teller"]["confirmation"] is None


class TestListsCarryTellers:
    @pytest.mark.asyncio
    async def test_every_list_carries_the_teller(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
    ):
        response = await _create(
            client,
            auth_headers,
            member_legacy,
            visibility="public",
            teller={"kind": "new", "name": "Rose Walsh", "confirmation": "knows"},
        )
        assert response.status_code == 201
        story_id = response.json()["id"]

        by_legacy = await client.get(
            "/api/stories/",
            params={"legacy_id": str(member_legacy.id)},
            headers=auth_headers,
        )
        assert by_legacy.json()[0]["teller"]["name"] == "Rose Walsh"
        assert by_legacy.json()[0]["teller"]["confirmation"] == "knows"

        mine = await client.get(
            "/api/stories/", params={"scope": "mine"}, headers=auth_headers
        )
        assert mine.json()["items"][0]["teller"]["name"] == "Rose Walsh"

        shared = await client.get(
            "/api/stories/",
            params={"scope": "shared"},
            headers=create_auth_headers_for_user(test_user_2),
        )
        item = shared.json()["items"][0]
        assert item["id"] == story_id
        assert item["teller"]["name"] == "Rose Walsh"
        assert item["teller"]["confirmation"] is None

        public = await client.get(
            "/api/stories/public", params={"legacy_id": str(member_legacy.id)}
        )
        assert public.json()[0]["teller"]["name"] == "Rose Walsh"
        assert public.json()[0]["teller"]["confirmation"] is None

    @pytest.mark.asyncio
    async def test_list_query_count_does_not_grow_with_stories(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        engine = db_session.bind.sync_engine  # type: ignore[union-attr]

        async def count_for(total: int) -> int:
            existing = (
                await client.get(
                    "/api/stories/",
                    params={"legacy_id": str(member_legacy.id)},
                    headers=auth_headers,
                )
            ).json()
            for index in range(len(existing), total):
                body: dict[str, Any] = {}
                if index % 2 == 0:
                    body["teller"] = {
                        "kind": "new",
                        "name": f"Teller {index}",
                        "confirmation": "knows",
                    }
                else:
                    body["teller"] = {
                        "kind": "member",
                        "user_id": str(test_user_2.id),
                    }
                response = await _create(client, auth_headers, member_legacy, **body)
                assert response.status_code == 201

            statements: list[str] = []

            def _count(*args: Any) -> None:
                statements.append(args[2])

            event.listen(engine, "before_cursor_execute", _count)
            try:
                response = await client.get(
                    "/api/stories/",
                    params={"legacy_id": str(member_legacy.id)},
                    headers=auth_headers,
                )
            finally:
                event.remove(engine, "before_cursor_execute", _count)
            assert response.status_code == 200
            assert len(response.json()) == total
            assert all(item["teller"] is not None for item in response.json())
            return len(statements)

        five = await count_for(5)
        twenty = await count_for(20)
        assert twenty == five
