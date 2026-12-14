"""Tests for ``visible_people`` and person search over it (story-told-by D5).

A person without an account is visible in a legacy only as the teller of a
story the caller can read there, as a tag on a photo of the legacy the caller
can see, or as a record the caller created (``person-records`` spec).
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy, MediaPerson, StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.person import Person
from app.models.story import Story
from app.models.story_attachment import StoryAttachment
from app.models.user import User
from app.services.person import search_persons
from app.services.teller import visible_people
from tests.conftest import create_auth_headers_for_user


@dataclass
class Family:
    legacy: Legacy
    subject: Person
    creator_person: Person  # the creator's own linked record
    personal_teller: Person  # teller only of the creator's personal story
    draft_teller: Person  # teller only of the creator's private draft
    private_teller: Person  # teller of the creator's published private story
    gallery_tag: Person  # tagged in a photo in the legacy's gallery
    story_photo_tag: Person  # tagged in a photo attached to a readable story
    hidden_tag: Person  # tagged in the creator's photo outside the legacy
    advocate_created: Person  # created by the advocate, used nowhere
    other_legacy_teller: Person  # teller of a public story in another legacy


async def _story(
    db: AsyncSession,
    author: User,
    legacy: Legacy,
    teller: Person,
    *,
    visibility: str,
    status: str = "published",
) -> Story:
    story = Story(
        author_id=author.id,
        title=f"Told by {teller.canonical_name}",
        content="...",
        visibility=visibility,
        status=status,
        teller_person_id=teller.id,
        teller_confirmation="knows",
    )
    db.add(story)
    await db.flush()
    db.add(
        StoryLegacy(story_id=story.id, legacy_id=legacy.id, role="primary", position=0)
    )
    await db.flush()
    return story


def _photo(owner: User, name: str) -> Media:
    return Media(
        owner_id=owner.id,
        filename=f"{name}.jpg",
        content_type="image/jpeg",
        size_bytes=10,
        storage_path=f"user/{owner.id}/{name}.jpg",
        confirmed_at=datetime.now(timezone.utc),
        prepared_at=datetime.now(timezone.utc),
    )


@pytest_asyncio.fixture
async def family(
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_user_3: User,
) -> Family:
    """A private legacy: creator test_user, advocate test_user_2, admirer test_user_3."""
    db = db_session
    people = {
        key: Person(canonical_name=name)
        for key, name in {
            "subject": "Ada Walsh",
            "personal_teller": "Rose Walsh",
            "draft_teller": "Dora Walsh",
            "private_teller": "Iris Walsh",
            "gallery_tag": "Tom Walsh",
            "story_photo_tag": "Sam Walsh",
            "hidden_tag": "Hal Walsh",
            "other_legacy_teller": "Otto Walsh",
        }.items()
    }
    people["creator_person"] = Person(canonical_name="Old Name", user_id=test_user.id)
    people["advocate_created"] = Person(
        canonical_name="Mia Walsh", created_by_user_id=test_user_2.id
    )
    db.add_all(people.values())
    await db.flush()

    legacy = Legacy(
        name="Ada Walsh",
        created_by=test_user.id,
        visibility="private",
        person_id=people["subject"].id,
    )
    other = Legacy(
        name="Elsewhere",
        created_by=test_user.id,
        visibility="public",
        person_id=(await _new_person(db, "Elsewhere")).id,
    )
    db.add_all([legacy, other])
    await db.flush()
    db.add_all(
        [
            LegacyMember(legacy_id=legacy.id, user_id=test_user.id, role="creator"),
            LegacyMember(legacy_id=legacy.id, user_id=test_user_2.id, role="advocate"),
            LegacyMember(legacy_id=legacy.id, user_id=test_user_3.id, role="admirer"),
            LegacyMember(legacy_id=other.id, user_id=test_user.id, role="creator"),
        ]
    )
    await db.flush()

    await _story(
        db, test_user, legacy, people["personal_teller"], visibility="personal"
    )
    await _story(
        db,
        test_user,
        legacy,
        people["draft_teller"],
        visibility="private",
        status="draft",
    )
    readable = await _story(
        db, test_user, legacy, people["private_teller"], visibility="private"
    )
    await _story(
        db, test_user, other, people["other_legacy_teller"], visibility="public"
    )

    gallery_photo = _photo(test_user, "gallery")
    story_photo = _photo(test_user, "story")
    outside_photo = _photo(test_user, "outside")
    db.add_all([gallery_photo, story_photo, outside_photo])
    await db.flush()
    db.add_all(
        [
            MediaLegacy(
                media_id=gallery_photo.id,
                legacy_id=legacy.id,
                role="primary",
                position=0,
            ),
            MediaLegacy(
                media_id=outside_photo.id,
                legacy_id=other.id,
                role="primary",
                position=0,
            ),
            StoryAttachment(
                story_id=readable.id,
                media_id=story_photo.id,
                role="illustration",
                added_by=test_user.id,
            ),
            MediaPerson(
                media_id=gallery_photo.id,
                person_id=people["gallery_tag"].id,
                role="subject",
            ),
            MediaPerson(
                media_id=story_photo.id,
                person_id=people["story_photo_tag"].id,
                role="subject",
            ),
            MediaPerson(
                media_id=outside_photo.id,
                person_id=people["hidden_tag"].id,
                role="subject",
            ),
        ]
    )
    await db.commit()
    return Family(legacy=legacy, **people)


async def _new_person(db: AsyncSession, name: str) -> Person:
    person = Person(canonical_name=name)
    db.add(person)
    await db.flush()
    return person


def _people_ids(people: list) -> set[UUID]:
    return {p.person_id for p in people if p.kind == "person"}


@pytest.mark.asyncio
class TestVisiblePeople:
    async def test_subject_and_members(
        self,
        db_session: AsyncSession,
        family: Family,
        test_user: User,
        test_user_2: User,
        test_user_3: User,
    ):
        people = await visible_people(db_session, test_user_2.id, family.legacy.id)

        subject = [p for p in people if p.kind == "subject"]
        assert [(p.person_id, p.name) for p in subject] == [
            (family.subject.id, "Ada Walsh")
        ]
        members = {p.user_id: p for p in people if p.kind == "member"}
        assert set(members) == {test_user.id, test_user_2.id, test_user_3.id}
        # A member with a linked record carries it, under their current name.
        assert members[test_user.id].person_id == family.creator_person.id
        assert members[test_user.id].name == "Test User"
        assert members[test_user_2.id].person_id is None

    async def test_people_without_accounts_for_another_member(
        self, db_session: AsyncSession, family: Family, test_user_2: User
    ):
        people = await visible_people(db_session, test_user_2.id, family.legacy.id)

        assert _people_ids(people) == {
            family.private_teller.id,  # teller of a readable private story
            family.gallery_tag.id,
            family.story_photo_tag.id,
            family.advocate_created.id,  # the caller's own record
        }

    async def test_excludes_tellers_of_personal_stories_and_drafts(
        self, db_session: AsyncSession, family: Family, test_user_2: User
    ):
        ids = _people_ids(
            await visible_people(db_session, test_user_2.id, family.legacy.id)
        )
        assert family.personal_teller.id not in ids
        assert family.draft_teller.id not in ids
        assert family.hidden_tag.id not in ids
        assert family.other_legacy_teller.id not in ids

    async def test_author_sees_own_personal_and_draft_tellers(
        self, db_session: AsyncSession, family: Family, test_user: User
    ):
        ids = _people_ids(
            await visible_people(db_session, test_user.id, family.legacy.id)
        )
        assert family.personal_teller.id in ids
        assert family.draft_teller.id in ids
        # Someone else's own record stays theirs.
        assert family.advocate_created.id not in ids

    async def test_non_member_sees_no_one(
        self, db_session: AsyncSession, family: Family, test_user_4: User
    ):
        assert await visible_people(db_session, test_user_4.id, family.legacy.id) == []

    async def test_sorted_by_name(
        self, db_session: AsyncSession, family: Family, test_user_2: User
    ):
        people = await visible_people(db_session, test_user_2.id, family.legacy.id)
        names = [p.name.casefold() for p in people]
        assert names == sorted(names)


@pytest.mark.asyncio
class TestSearchPersons:
    async def test_advocate_gets_visible_people_only(
        self, db_session: AsyncSession, family: Family, test_user_2: User
    ):
        results = await search_persons(
            db_session, test_user_2.id, "walsh", family.legacy.id, limit=50
        )
        assert {r.id for r in results} == {
            family.subject.id,
            family.private_teller.id,
            family.gallery_tag.id,
            family.story_photo_tag.id,
            family.advocate_created.id,
        }

    async def test_admirer_gets_members_and_subject_only(
        self, db_session: AsyncSession, family: Family, test_user_3: User
    ):
        walsh = await search_persons(
            db_session, test_user_3.id, "walsh", family.legacy.id, limit=50
        )
        assert [r.id for r in walsh] == [family.subject.id]

        member = await search_persons(
            db_session, test_user_3.id, "test user", family.legacy.id
        )
        assert [(r.id, r.canonical_name) for r in member] == [
            (family.creator_person.id, "Test User")
        ]

    async def test_route_hides_personal_story_teller(
        self,
        client: AsyncClient,
        family: Family,
        test_user_2: User,
    ):
        response = await client.get(
            "/api/persons/search",
            params={"q": "Rose Walsh", "legacy_id": str(family.legacy.id)},
            headers=create_auth_headers_for_user(test_user_2),
        )
        assert response.status_code == 200
        assert response.json() == []

    async def test_route_refuses_non_member(
        self,
        client: AsyncClient,
        family: Family,
        test_user_4: User,
    ):
        response = await client.get(
            "/api/persons/search",
            params={"q": "Walsh", "legacy_id": str(family.legacy.id)},
            headers=create_auth_headers_for_user(test_user_4),
        )
        assert response.status_code == 403
