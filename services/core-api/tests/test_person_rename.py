"""Renaming a person record, and the export of tellers and people (story-told-by 6.3).

Design D6 (a), the ``person-records`` spec scenarios "Creator fixes a typo",
"Someone else also named her" and "Export after naming Rose".
"""

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy, MediaPerson, StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.models.world import WorldChange
from app.services import settings as settings_service
from tests.conftest import create_auth_headers_for_user

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


async def _legacy(db: AsyncSession, owner: User, name: str = "A legacy") -> Legacy:
    subject = Person(canonical_name=f"{name} subject", created_by_user_id=owner.id)
    db.add(subject)
    await db.flush()
    legacy = Legacy(
        name=name, created_by=owner.id, visibility="private", person_id=subject.id
    )
    db.add(legacy)
    await db.flush()
    db.add(LegacyMember(legacy_id=legacy.id, user_id=owner.id, role="creator"))
    await db.flush()
    return legacy


async def _story(
    db: AsyncSession, author: User, legacy: Legacy, teller: Person | None
) -> Story:
    story = Story(
        author_id=author.id,
        title="A story",
        content="...",
        visibility="private",
        status="published",
        teller_person_id=teller.id if teller else None,
        teller_confirmation="knows" if teller else None,
        teller_confirmed_by=author.id if teller else None,
        teller_confirmed_at=NOW if teller else None,
    )
    db.add(story)
    await db.flush()
    db.add(
        StoryLegacy(story_id=story.id, legacy_id=legacy.id, role="primary", position=0)
    )
    await db.flush()
    return story


async def _photo(
    db: AsyncSession, owner: User, legacy: Legacy, tagged: Person
) -> Media:
    media = Media(
        owner_id=owner.id,
        filename="p.jpg",
        content_type="image/jpeg",
        size_bytes=10,
        storage_path=f"users/{owner.id}/{uuid4()}.jpg",
        confirmed_at=NOW,
        prepared_at=NOW,
    )
    db.add(media)
    await db.flush()
    db.add(MediaLegacy(media_id=media.id, legacy_id=legacy.id, role="primary"))
    db.add(MediaPerson(media_id=media.id, person_id=tagged.id, role="subject"))
    await db.flush()
    return media


@pytest_asyncio.fixture
async def rose(db_session: AsyncSession, test_user: User) -> Person:
    person = Person(canonical_name="Rose Walch", created_by_user_id=test_user.id)
    db_session.add(person)
    await db_session.flush()
    return person


async def _name(db: AsyncSession, person_id: UUID) -> str:
    return (
        await db.execute(
            select(Person.canonical_name)
            .where(Person.id == person_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _noted(db: AsyncSession, person_id: UUID) -> set[tuple[UUID, str]]:
    rows = await db.execute(
        select(WorldChange.legacy_id, WorldChange.kind).where(
            WorldChange.ref_type == "person", WorldChange.ref_id == person_id
        )
    )
    return {(legacy_id, kind) for legacy_id, kind in rows.all()}


async def _rename(
    client: AsyncClient, headers: dict[str, str], person_id: UUID, name: str
) -> Any:
    return await client.patch(
        f"/api/persons/{person_id}", json={"name": name}, headers=headers
    )


class TestRename:
    async def test_requires_auth(self, client: AsyncClient, rose: Person):
        response = await client.patch(f"/api/persons/{rose.id}", json={"name": "X"})
        assert response.status_code == 401

    async def test_creator_fixes_a_typo(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        auth_headers: dict[str, str],
        rose: Person,
        caplog: pytest.LogCaptureFixture,
    ):
        legacy = await _legacy(db_session, test_user)
        other = await _legacy(db_session, test_user, "Second")
        await _story(db_session, test_user, legacy, rose)
        await _photo(db_session, test_user, other, rose)
        await db_session.commit()

        with caplog.at_level(logging.INFO):
            response = await _rename(client, auth_headers, rose.id, "  Rose Walsh  ")

        assert response.status_code == 200
        assert response.json() == {"id": str(rose.id), "canonical_name": "Rose Walsh"}
        assert await _name(db_session, rose.id) == "Rose Walsh"
        assert await _noted(db_session, rose.id) == {
            (legacy.id, "person.updated"),
            (other.id, "person.updated"),
        }
        assert "Rose" not in caplog.text
        assert "Walsh" not in caplog.text

    async def test_unused_record_renames_without_noting(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        rose: Person,
    ):
        await db_session.commit()
        response = await _rename(client, auth_headers, rose.id, "Rose Walsh")
        assert response.status_code == 200
        assert await _noted(db_session, rose.id) == set()

    @pytest.mark.parametrize("name", ["", "   ", "x" * 201])
    async def test_invalid_names_are_422(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        rose: Person,
        name: str,
    ):
        await db_session.commit()
        response = await _rename(client, auth_headers, rose.id, name)
        assert response.status_code == 422
        assert await _name(db_session, rose.id) == "Rose Walch"

    async def test_unknown_person_is_404(
        self, client: AsyncClient, auth_headers: dict[str, str]
    ):
        response = await _rename(client, auth_headers, uuid4(), "Anyone")
        assert response.status_code == 404

    async def test_not_the_creator_is_404_and_unchanged(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user_2: User,
        rose: Person,
    ):
        await db_session.commit()
        response = await _rename(
            client, create_auth_headers_for_user(test_user_2), rose.id, "Rose Walsh"
        )
        assert response.status_code == 404
        assert await _name(db_session, rose.id) == "Rose Walch"
        assert await _noted(db_session, rose.id) == set()

    async def test_another_members_story_names_her_is_409(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        auth_headers: dict[str, str],
        rose: Person,
    ):
        own = await _legacy(db_session, test_user)
        await _story(db_session, test_user, own, rose)
        theirs = await _legacy(db_session, test_user_2, "Theirs")
        await _story(db_session, test_user_2, theirs, rose)
        await db_session.commit()

        response = await _rename(client, auth_headers, rose.id, "Rose Walsh")

        assert response.status_code == 409
        assert await _name(db_session, rose.id) == "Rose Walch"
        assert await _noted(db_session, rose.id) == set()

    async def test_another_members_photo_tags_her_is_409(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user_2: User,
        auth_headers: dict[str, str],
        rose: Person,
    ):
        theirs = await _legacy(db_session, test_user_2, "Theirs")
        await _photo(db_session, test_user_2, theirs, rose)
        await db_session.commit()

        response = await _rename(client, auth_headers, rose.id, "Rose Walsh")

        assert response.status_code == 409
        assert await _name(db_session, rose.id) == "Rose Walch"

    async def test_own_photo_does_not_block(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        auth_headers: dict[str, str],
        rose: Person,
    ):
        legacy = await _legacy(db_session, test_user)
        await _photo(db_session, test_user, legacy, rose)
        await db_session.commit()
        response = await _rename(client, auth_headers, rose.id, "Rose Walsh")
        assert response.status_code == 200

    async def test_subject_is_refused(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        auth_headers: dict[str, str],
    ):
        legacy = await _legacy(db_session, test_user)
        subject_id = legacy.person_id
        assert subject_id is not None
        await db_session.commit()

        response = await _rename(client, auth_headers, subject_id, "Someone Else")

        assert response.status_code == 403
        assert await _name(db_session, subject_id) == "A legacy subject"

    async def test_linked_record_is_refused(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        auth_headers: dict[str, str],
    ):
        linked = Person(
            canonical_name="Test User 2",
            user_id=test_user_2.id,
            created_by_user_id=test_user.id,
        )
        db_session.add(linked)
        await db_session.commit()

        response = await _rename(client, auth_headers, linked.id, "Renamed")

        assert response.status_code == 403
        assert await _name(db_session, linked.id) == "Test User 2"


async def _export(db: AsyncSession, user_id: UUID) -> dict[str, Any]:
    token, _ = settings_service._create_export_token(user_id)
    return await settings_service.get_user_data_export(db, user_id, token)


class TestExport:
    async def test_export_after_naming_rose(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        rose: Person,
    ):
        legacy = await _legacy(db_session, test_user)
        story = await _story(db_session, test_user, legacy, rose)
        plain = await _story(db_session, test_user, legacy, None)
        # A linked record made on the member's behalf, and a record someone
        # else made and the member never created: neither is listed.
        db_session.add(
            Person(
                canonical_name="Test User",
                user_id=test_user.id,
                created_by_user_id=test_user.id,
            )
        )
        db_session.add(
            Person(canonical_name="Not Mine", created_by_user_id=test_user_2.id)
        )
        await db_session.commit()

        export = await _export(db_session, test_user.id)

        by_id = {s["id"]: s for s in export["stories"]}
        teller = by_id[str(story.id)]["teller"]
        assert teller["person_id"] == str(rose.id)
        assert teller["kind"] == "person"
        assert teller["name"] == "Rose Walch"
        assert teller["confirmation"] == "knows"
        assert by_id[str(plain.id)]["teller"] is None

        people = {p["id"]: p for p in export["people"]}
        assert str(rose.id) in people
        assert people[str(rose.id)]["name"] == "Rose Walch"
        assert people[str(rose.id)]["kind"] == "person"
        assert people[str(rose.id)]["created_at"]
        assert legacy.person_id is not None
        assert people[str(legacy.person_id)]["kind"] == "subject"
        names = {p["name"] for p in export["people"]}
        assert "Test User" not in names
        assert "Not Mine" not in names

    async def test_export_without_people_has_empty_section(
        self, db_session: AsyncSession, test_user: User
    ):
        await db_session.commit()
        export = await _export(db_session, test_user.id)
        assert export["people"] == []
