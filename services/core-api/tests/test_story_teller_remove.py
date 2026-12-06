"""A named member removes their own name as a story's teller
(``story-told-by`` task 4.1, design D3; ``story-tellers`` and ``story-access``).

``DELETE /api/stories/{story_id}/teller``: the named member only, who must be
able to read the story. Every other caller is refused, and removing a name
grants no other write.
"""

from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.notification import Notification
from app.models.story import Story
from app.models.story_teller_decline import StoryTellerDecline
from app.models.user import User
from app.models.world import WorldChange
from app.observability.metrics import STORY_TELLER_CHANGES
from tests.conftest import create_auth_headers_for_user

# Every write here must note its World change before committing.
pytestmark = pytest.mark.usefixtures("story_tripwire")


def _cleared_count() -> float:
    counter = STORY_TELLER_CHANGES.labels(kind="cleared", actor="teller")
    return counter._value.get()  # type: ignore[attr-defined,no-any-return]


@pytest_asyncio.fixture
async def member_legacy(
    db_session: AsyncSession, test_legacy: Legacy, test_user_2: User, test_user_3: User
) -> Legacy:
    """``test_legacy`` (creator ``test_user``) with ``test_user_2`` as an
    advocate and ``test_user_3`` as an admirer."""
    db_session.add_all(
        [
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate"
            ),
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_3.id, role="admirer"
            ),
        ]
    )
    await db_session.commit()
    return test_legacy


async def _story(
    client: AsyncClient,
    headers: dict[str, str],
    legacy: Legacy,
    teller_user: User | None,
    **extra: Any,
) -> str:
    body: dict[str, Any] = {
        "title": "A memory",
        "content": "Some words.",
        "visibility": "private",
        "legacies": [{"legacy_id": str(legacy.id), "role": "primary", "position": 0}],
        **extra,
    }
    if teller_user is not None:
        body["teller"] = {"kind": "member", "user_id": str(teller_user.id)}
    response = await client.post("/api/stories/", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _teller_person_id(db: AsyncSession, story_id: str) -> UUID | None:
    return (
        await db.execute(
            select(Story.teller_person_id)
            .where(Story.id == UUID(story_id))
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _declines(db: AsyncSession, story_id: str) -> list[UUID]:
    rows = await db.execute(
        select(StoryTellerDecline.user_id).where(
            StoryTellerDecline.story_id == UUID(story_id)
        )
    )
    return list(rows.scalars().all())


async def _removal_notices(db: AsyncSession, story_id: str) -> list[Notification]:
    rows = await db.execute(
        select(Notification).where(
            Notification.type == "story_teller_removed",
            Notification.resource_id == UUID(story_id),
        )
    )
    return list(rows.scalars().all())


class TestNamedMemberRemovesName:
    @pytest.mark.asyncio
    async def test_clears_teller_records_decline_notifies_and_notes(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user: User,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        story_id = await _story(client, auth_headers, member_legacy, test_user_2)
        before = (
            await client.get(f"/api/stories/{story_id}", headers=auth_headers)
        ).json()
        assert before["teller"]["user_id"] == str(test_user_2.id)
        cleared_before = _cleared_count()
        last_change = (
            await db_session.execute(
                select(WorldChange.id)
                .where(WorldChange.legacy_id == member_legacy.id)
                .order_by(WorldChange.id.desc())
                .limit(1)
            )
        ).scalar_one()

        named = create_auth_headers_for_user(test_user_2)
        response = await client.delete(f"/api/stories/{story_id}/teller", headers=named)
        assert response.status_code == 204

        # The teller is cleared; every other field is unchanged.
        after = (
            await client.get(f"/api/stories/{story_id}", headers=auth_headers)
        ).json()
        assert after["teller"] is None
        for field in ("title", "content", "visibility", "status", "updated_at"):
            assert after[field] == before[field], field
        story = await db_session.get(Story, UUID(story_id), populate_existing=True)
        assert story is not None
        assert story.teller_person_id is None
        assert story.teller_confirmation is None
        assert story.teller_confirmed_by is None
        assert story.teller_confirmed_at is None

        assert await _declines(db_session, story_id) == [test_user_2.id]
        assert _cleared_count() == cleared_before + 1

        notices = await _removal_notices(db_session, story_id)
        assert len(notices) == 1
        notice = notices[0]
        assert notice.user_id == test_user.id
        assert notice.actor_id == test_user_2.id
        assert notice.resource_type == "story"
        assert notice.link == f"/legacy/{member_legacy.id}/story/{story_id}"

        changes = await db_session.execute(
            select(WorldChange.kind, WorldChange.ref_type, WorldChange.ref_id).where(
                WorldChange.legacy_id == member_legacy.id,
                WorldChange.id > last_change,
            )
        )
        assert ("story.updated", "story", UUID(story_id)) in changes.all()

        # The author cannot name this member on this story again.
        rename = await client.put(
            f"/api/stories/{story_id}",
            json={"teller": {"kind": "member", "user_id": str(test_user_2.id)}},
            headers=auth_headers,
        )
        assert rename.status_code == 422
        assert await _teller_person_id(db_session, story_id) is None

    @pytest.mark.asyncio
    async def test_repeat_is_a_noop(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        story_id = await _story(client, auth_headers, member_legacy, test_user_2)
        named = create_auth_headers_for_user(test_user_2)
        first = await client.delete(f"/api/stories/{story_id}/teller", headers=named)
        assert first.status_code == 204
        cleared_before = _cleared_count()

        again = await client.delete(f"/api/stories/{story_id}/teller", headers=named)
        assert again.status_code == 204
        assert _cleared_count() == cleared_before
        assert await _declines(db_session, story_id) == [test_user_2.id]
        assert len(await _removal_notices(db_session, story_id)) == 1

    @pytest.mark.asyncio
    async def test_named_on_public_story(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        story_id = await _story(
            client, auth_headers, member_legacy, test_user_2, visibility="public"
        )
        named = create_auth_headers_for_user(test_user_2)
        response = await client.delete(f"/api/stories/{story_id}/teller", headers=named)
        assert response.status_code == 204
        assert await _teller_person_id(db_session, story_id) is None


class TestRefused:
    @pytest.mark.asyncio
    async def test_author_is_refused(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        """The author changes the teller through the story's update."""
        story_id = await _story(client, auth_headers, member_legacy, test_user_2)
        teller_before = await _teller_person_id(db_session, story_id)

        response = await client.delete(
            f"/api/stories/{story_id}/teller", headers=auth_headers
        )
        assert response.status_code == 403
        assert await _teller_person_id(db_session, story_id) == teller_before
        assert await _declines(db_session, story_id) == []

    @pytest.mark.asyncio
    async def test_another_member_is_refused(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        test_user_3: User,
        db_session: AsyncSession,
    ):
        story_id = await _story(client, auth_headers, member_legacy, test_user_2)
        teller_before = await _teller_person_id(db_session, story_id)

        other = create_auth_headers_for_user(test_user_3)
        # test_user_3 can read the private story as a member, but is not its teller.
        assert (
            await client.get(f"/api/stories/{story_id}", headers=other)
        ).status_code == 200
        response = await client.delete(f"/api/stories/{story_id}/teller", headers=other)
        assert response.status_code == 403
        assert await _teller_person_id(db_session, story_id) == teller_before
        assert await _declines(db_session, story_id) == []
        assert await _removal_notices(db_session, story_id) == []

    @pytest.mark.asyncio
    async def test_story_without_teller_is_refused(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        story_id = await _story(client, auth_headers, member_legacy, None)
        named = create_auth_headers_for_user(test_user_2)
        response = await client.delete(f"/api/stories/{story_id}/teller", headers=named)
        assert response.status_code == 403
        assert await _declines(db_session, story_id) == []

    @pytest.mark.asyncio
    async def test_unknown_story_is_404(self, client: AsyncClient, test_user_2: User):
        named = create_auth_headers_for_user(test_user_2)
        response = await client.delete(
            "/api/stories/00000000-0000-0000-0000-000000000000/teller", headers=named
        )
        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_draft_is_404_to_the_named_member(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        """Another author's draft is not disclosed, even to its named teller."""
        story_id = await _story(
            client, auth_headers, member_legacy, test_user_2, status="draft"
        )
        teller_before = await _teller_person_id(db_session, story_id)
        assert teller_before is not None

        named = create_auth_headers_for_user(test_user_2)
        response = await client.delete(f"/api/stories/{story_id}/teller", headers=named)
        assert response.status_code == 404
        assert await _teller_person_id(db_session, story_id) == teller_before
        assert await _declines(db_session, story_id) == []

    @pytest.mark.asyncio
    async def test_personal_story_is_refused_as_on_read(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        """A member named on a personal story cannot read it, so cannot remove
        their name; the answer matches the story's detail read."""
        story_id = await _story(
            client, auth_headers, member_legacy, test_user_2, visibility="personal"
        )
        teller_before = await _teller_person_id(db_session, story_id)

        named = create_auth_headers_for_user(test_user_2)
        read = await client.get(f"/api/stories/{story_id}", headers=named)
        response = await client.delete(f"/api/stories/{story_id}/teller", headers=named)
        assert response.status_code == read.status_code == 403
        assert await _teller_person_id(db_session, story_id) == teller_before
        assert await _declines(db_session, story_id) == []


class TestNamedMemberGainsNoWrite:
    """``story-access``: write access is never inferred from read access, and
    being named teller grants nothing beyond removing one's own name."""

    @pytest.mark.asyncio
    async def test_named_member_cannot_modify_the_story(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        test_user_3: User,
        db_session: AsyncSession,
    ):
        story_id = await _story(client, auth_headers, member_legacy, test_user_2)
        before = (
            await client.get(f"/api/stories/{story_id}", headers=auth_headers)
        ).json()
        named = create_auth_headers_for_user(test_user_2)
        base = f"/api/stories/{story_id}"

        refused = [
            await client.put(base, json={"title": "Mine now"}, headers=named),
            await client.put(base, json={"content": "Rewritten."}, headers=named),
            await client.put(base, json={"visibility": "public"}, headers=named),
            await client.put(
                base,
                json={"teller": {"kind": "member", "user_id": str(test_user_3.id)}},
                headers=named,
            ),
            await client.put(base, json={"teller": None}, headers=named),
            await client.delete(base, headers=named),
            await client.delete(f"{base}/versions/draft", headers=named),
            await client.post(f"{base}/versions/1/activate", headers=named),
            await client.post(f"{base}/evolution/discard-active", headers=named),
        ]
        assert [r.status_code for r in refused] == [403] * len(refused)

        after = (
            await client.get(f"/api/stories/{story_id}", headers=auth_headers)
        ).json()
        for field in ("title", "content", "visibility", "status", "teller"):
            assert after[field] == before[field], field
