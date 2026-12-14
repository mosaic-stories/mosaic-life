"""Subject discovery: matching, legacy creation by person id, and the manager's
opt-in (story-told-by design D5, ``person-records`` spec).

Two accounts throughout: ``test_user`` manages a private legacy, and
``test_user_2`` is another signed-in family that is not a member of it.
"""

from datetime import date, datetime, timezone
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy, MediaPerson, StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from tests.conftest import create_auth_headers_for_user

UNKNOWN_ID = "00000000-0000-0000-0000-0000000000aa"


@pytest_asyncio.fixture
async def private_legacy(db_session: AsyncSession, test_user: User) -> Legacy:
    """A private legacy about Ada Quill, managed by test_user."""
    subject = Person(canonical_name="Ada Quill", birth_date=date(1931, 5, 2))
    db_session.add(subject)
    await db_session.flush()
    legacy = Legacy(
        name="Ada Quill",
        birth_date=date(1931, 5, 2),
        created_by=test_user.id,
        visibility="private",
        person_id=subject.id,
    )
    db_session.add(legacy)
    await db_session.flush()
    db_session.add(
        LegacyMember(legacy_id=legacy.id, user_id=test_user.id, role="creator")
    )
    await db_session.commit()
    await db_session.refresh(legacy)
    return legacy


def _headers(user: User) -> dict[str, str]:
    return create_auth_headers_for_user(user)


async def _match(client: AsyncClient, user: User, name: str) -> list[dict]:
    response = await client.get(
        "/api/persons/match-candidates", params={"name": name}, headers=_headers(user)
    )
    assert response.status_code == 200
    return response.json()["candidates"]


async def _create(client: AsyncClient, user: User, person_id: str) -> object:
    return await client.post(
        "/api/legacies/",
        json={"name": "My Ada", "person_id": person_id},
        headers=_headers(user),
    )


async def _set_discovery(
    client: AsyncClient, user: User, legacy: Legacy, enabled: bool
) -> object:
    return await client.put(
        f"/api/legacies/{legacy.id}",
        json={"subject_discovery_enabled": enabled},
        headers=_headers(user),
    )


@pytest.mark.asyncio
class TestDiscoveryDefaults:
    async def test_new_legacy_starts_off(self, client: AsyncClient, test_user: User):
        response = await client.post(
            "/api/legacies/",
            json={"name": "Brand New", "visibility": "private"},
            headers=_headers(test_user),
        )
        assert response.status_code == 201
        assert response.json()["subject_discovery_enabled"] is False

    async def test_rows_that_do_not_set_it_default_off(
        self, db_session: AsyncSession, test_user: User
    ):
        """Rows written without the flag (every row before the migration, and
        every write path that does not name it) read as off."""
        person = Person(canonical_name="Old Row")
        db_session.add(person)
        await db_session.flush()
        legacy = Legacy(name="Old Row", created_by=test_user.id, person_id=person.id)
        db_session.add(legacy)
        await db_session.commit()
        await db_session.refresh(legacy)
        assert legacy.subject_discovery_enabled is False


@pytest.mark.asyncio
class TestDiscoveryControl:
    async def test_creator_enables_and_withdraws(
        self, client: AsyncClient, test_user: User, private_legacy: Legacy
    ):
        on = await _set_discovery(client, test_user, private_legacy, True)
        assert on.status_code == 200
        assert on.json()["subject_discovery_enabled"] is True

        detail = await client.get(
            f"/api/legacies/{private_legacy.id}", headers=_headers(test_user)
        )
        assert detail.json()["subject_discovery_enabled"] is True

        off = await _set_discovery(client, test_user, private_legacy, False)
        assert off.json()["subject_discovery_enabled"] is False

    async def test_other_updates_leave_it_unchanged(
        self, client: AsyncClient, test_user: User, private_legacy: Legacy
    ):
        await _set_discovery(client, test_user, private_legacy, True)
        response = await client.put(
            f"/api/legacies/{private_legacy.id}",
            json={"biography": "New words"},
            headers=_headers(test_user),
        )
        assert response.json()["subject_discovery_enabled"] is True

    @pytest.mark.parametrize("role", ["admin", "advocate", "admirer"])
    async def test_non_creator_member_cannot_change_it(
        self,
        role: str,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user_2: User,
        private_legacy: Legacy,
    ):
        db_session.add(
            LegacyMember(legacy_id=private_legacy.id, user_id=test_user_2.id, role=role)
        )
        await db_session.commit()

        response = await _set_discovery(client, test_user_2, private_legacy, True)
        assert response.status_code == 403

        await db_session.refresh(private_legacy)
        assert private_legacy.subject_discovery_enabled is False
        # Only the manager sees the setting.
        detail = await client.get(
            f"/api/legacies/{private_legacy.id}", headers=_headers(test_user_2)
        )
        assert detail.json()["subject_discovery_enabled"] is None

    async def test_non_member_cannot_change_it(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user_2: User,
        private_legacy: Legacy,
    ):
        response = await _set_discovery(client, test_user_2, private_legacy, True)
        assert response.status_code == 403
        await db_session.refresh(private_legacy)
        assert private_legacy.subject_discovery_enabled is False


@pytest.mark.asyncio
class TestTwoFamilies:
    async def test_opt_in_then_revoke_for_matching_and_direct_id(
        self,
        client: AsyncClient,
        test_user: User,
        test_user_2: User,
        private_legacy: Legacy,
    ):
        person_id = str(private_legacy.person_id)

        # Off: the other family neither matches nor uses the identifier.
        assert await _match(client, test_user_2, "Ada Quill") == []
        hidden = await _create(client, test_user_2, person_id)
        unknown = await _create(client, test_user_2, UNKNOWN_ID)
        assert hidden.status_code == unknown.status_code == 404
        assert hidden.json() == unknown.json()

        # On: name and years only.
        await _set_discovery(client, test_user, private_legacy, True)
        candidates = await _match(client, test_user_2, "Ada Quill")
        assert candidates == [
            {
                "person_id": person_id,
                "canonical_name": "Ada Quill",
                "birth_year_range": "1931",
                "death_year_range": None,
                "legacy_count": 1,
                "confidence": candidates[0]["confidence"],
            }
        ]
        # Discovery grants no access to the legacy itself.
        detail = await client.get(
            f"/api/legacies/{private_legacy.id}", headers=_headers(test_user_2)
        )
        assert detail.status_code == 403

        # Withdrawn: hidden again, by name and by identifier.
        await _set_discovery(client, test_user, private_legacy, False)
        assert await _match(client, test_user_2, "Ada Quill") == []
        again = await _create(client, test_user_2, person_id)
        assert again.status_code == 404
        assert again.json() == unknown.json()

    async def test_revoke_keeps_a_familys_own_grant(
        self,
        client: AsyncClient,
        test_user: User,
        test_user_3: User,
        private_legacy: Legacy,
    ):
        """A family that created its own legacy about the subject during the
        opt-in keeps matching through that legacy, which alone is counted."""
        person_id = str(private_legacy.person_id)
        await _set_discovery(client, test_user, private_legacy, True)
        created = await _create(client, test_user_3, person_id)
        assert created.status_code == 201
        assert [
            c["legacy_count"] for c in await _match(client, test_user_3, "Ada")
        ] == [2]

        await _set_discovery(client, test_user, private_legacy, False)
        after = await _match(client, test_user_3, "Ada Quill")
        assert [(c["person_id"], c["legacy_count"]) for c in after] == [(person_id, 1)]

    async def test_subject_shared_by_visible_and_hidden_legacies(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_user_3: User,
        private_legacy: Legacy,
    ):
        """test_user_2 also has a public legacy about Ada; the private one stays
        hidden from a third family: counted once, absent as a link target."""
        public = Legacy(
            name="Ada Quill",
            created_by=test_user_2.id,
            visibility="public",
            person_id=private_legacy.person_id,
        )
        db_session.add(public)
        await db_session.flush()
        db_session.add(
            LegacyMember(legacy_id=public.id, user_id=test_user_2.id, role="creator")
        )
        await db_session.commit()

        candidates = await _match(client, test_user_3, "Ada Quill")
        assert [(c["person_id"], c["legacy_count"]) for c in candidates] == [
            (str(private_legacy.person_id), 1)
        ]

        # Creation through the visible association works.
        created = await _create(client, test_user_3, str(private_legacy.person_id))
        assert created.status_code == 201
        own_id = created.json()["id"]

        # Linking to the hidden legacy answers as for an unknown legacy.
        hidden = await client.post(
            "/api/legacy-links/",
            params={"requester_legacy_id": own_id},
            json={
                "target_legacy_id": str(private_legacy.id),
                "person_id": str(private_legacy.person_id),
            },
            headers=_headers(test_user_3),
        )
        assert hidden.status_code == 404
        visible = await client.post(
            "/api/legacy-links/",
            params={"requester_legacy_id": own_id},
            json={
                "target_legacy_id": str(public.id),
                "person_id": str(private_legacy.person_id),
            },
            headers=_headers(test_user_3),
        )
        assert visible.status_code == 201


@pytest.mark.asyncio
class TestCreationByPersonId:
    async def test_each_kind_of_identifier(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        private_legacy: Legacy,
    ):
        """test_legacy is public, about test_person; private_legacy is hidden
        from test_user_2."""
        teller = Person(canonical_name="Rose Walsh", created_by_user_id=test_user.id)
        tagged = Person(canonical_name="Tom Walsh", created_by_user_id=test_user.id)
        photo = Media(
            owner_id=test_user.id,
            filename="p.jpg",
            content_type="image/jpeg",
            size_bytes=1,
            storage_path="user/x/p.jpg",
            confirmed_at=datetime.now(timezone.utc),
            prepared_at=datetime.now(timezone.utc),
        )
        db_session.add_all([teller, tagged, photo])
        await db_session.flush()
        story = Story(
            author_id=test_user.id,
            title="Rose",
            content="...",
            visibility="public",
            teller_person_id=teller.id,
            teller_confirmation="knows",
        )
        db_session.add(story)
        await db_session.flush()
        db_session.add_all(
            [
                StoryLegacy(
                    story_id=story.id,
                    legacy_id=test_legacy.id,
                    role="primary",
                    position=0,
                ),
                MediaLegacy(
                    media_id=photo.id,
                    legacy_id=test_legacy.id,
                    role="primary",
                    position=0,
                ),
                MediaPerson(media_id=photo.id, person_id=tagged.id, role="subject"),
            ]
        )
        await db_session.commit()

        unknown = await _create(client, test_user_2, UNKNOWN_ID)
        assert unknown.status_code == 404
        for hidden_id in (teller.id, tagged.id, private_legacy.person_id):
            response = await _create(client, test_user_2, str(hidden_id))
            assert response.status_code == 404
            assert response.json() == unknown.json()

        # A teller or tagged person is refused even for the member who used them.
        for own_use in (teller.id, tagged.id):
            response = await _create(client, test_user, str(own_use))
            assert response.status_code == 404

        # A discoverable subject: public, or private and the caller is a member.
        public = await _create(client, test_user_2, str(test_legacy.person_id))
        assert public.status_code == 201
        member = await _create(client, test_user, str(private_legacy.person_id))
        assert member.status_code == 201

        names = (
            await db_session.execute(text("SELECT count(*) FROM legacies"))
        ).scalar()
        assert names == 4  # test_legacy, private_legacy and the two created


@pytest.mark.asyncio
async def test_tagging_a_new_name_records_its_creator(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    test_media: Media,
):
    response = await client.post(
        f"/api/media/{test_media.id}/people",
        json={"name": "New Cousin", "role": "subject"},
        headers=_headers(test_user),
    )
    assert response.status_code in (200, 201)
    person = await db_session.get(Person, UUID(response.json()["person_id"]))
    assert person is not None
    assert person.created_by_user_id == test_user.id
