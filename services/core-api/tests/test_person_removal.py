"""Removing person records nothing uses (story-told-by design D6).

``person-records`` spec: "A person without an account is removed when nothing
uses them". One test per use in ``teller.PERSON_USES`` (plus the account
link) shows the record kept while that use remains and removed with it; the
others cover each caller: story delete, draft discard, teller change and
clear, teller removal by the named member, photo untag and media delete.
"""

import logging
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIConversation
from app.models.associations import MediaLegacy, MediaPerson, StoryLegacy
from app.models.knowledge_graph import KgNode
from app.models.legacy import Legacy, LegacyMember
from app.models.legacy_link import LegacyLink
from app.models.media import Media
from app.models.person import Person
from app.models.story import Story
from app.models.story_evolution import StoryEvolutionSession
from app.models.user import User
from app.observability.metrics import PERSONS_REMOVED
from app.schemas.media import MediaPersonCreate
from app.schemas.teller import NewTellerChoice
from app.services import media as media_service
from app.services import story as story_service
from app.services import story_evolution
from app.services.teller import (
    PERSON_USES,
    remove_own_name,
    remove_unused_person,
    resolve_teller,
)
from tests.conftest import create_auth_headers_for_user

pytestmark = pytest.mark.asyncio


class _Storage:
    def delete_file(self, path: str) -> None:
        return None

    def generate_download_url(self, path: str, *args: object, **kwargs: object) -> str:
        return f"/media/{path}"


@pytest.fixture(autouse=True)
def _storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media_service, "get_storage_adapter", lambda: _Storage())


async def _person(db: AsyncSession, name: str = "Rose Walsh", **kw: object) -> UUID:
    person = Person(canonical_name=name, **kw)
    db.add(person)
    await db.flush()
    return person.id


async def _story(
    db: AsyncSession,
    author: User,
    legacy: Legacy,
    teller_id: UUID | None = None,
) -> Story:
    story = Story(
        author_id=author.id,
        title="A story",
        content="...",
        visibility="private",
        status="published",
        teller_person_id=teller_id,
        teller_confirmation="knows" if teller_id else None,
    )
    db.add(story)
    await db.flush()
    db.add(
        StoryLegacy(story_id=story.id, legacy_id=legacy.id, role="primary", position=0)
    )
    await db.flush()
    return story


async def _photo(db: AsyncSession, owner: User, legacy: Legacy, *tagged: UUID) -> UUID:
    media = Media(
        owner_id=owner.id,
        filename="photo.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        storage_path=f"users/{owner.id}/{uuid4()}.jpg",
        confirmed_at=datetime.now(timezone.utc),
        prepared_at=datetime.now(timezone.utc),
    )
    db.add(media)
    await db.flush()
    db.add(MediaLegacy(media_id=media.id, legacy_id=legacy.id, role="primary"))
    for person_id in tagged:
        db.add(MediaPerson(media_id=media.id, person_id=person_id, role="subject"))
    await db.flush()
    return media.id


async def _exists(db: AsyncSession, person_id: UUID) -> bool:
    found = await db.execute(select(Person.id).where(Person.id == person_id))
    return found.scalar_one_or_none() is not None


async def _teller_story(db: AsyncSession, story_id: UUID) -> Story:
    found = await db.execute(select(Story).where(Story.id == story_id))
    return found.scalar_one()


async def test_the_uses_are_listed_in_one_place() -> None:
    # A new reference to persons adds a column here and a test below.
    assert {f"{c.class_.__tablename__}.{c.key}" for c in PERSON_USES} == {
        "legacies.person_id",
        "kg_nodes.person_id",
        "media_persons.person_id",
        "stories.teller_person_id",
        "legacy_links.person_id",
    }


class TestOneTestPerUse:
    async def test_story_teller(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        rose = await _person(db_session)
        first = await _story(db_session, test_user, test_legacy, rose)
        second = await _story(db_session, test_user, test_legacy, rose)
        await db_session.commit()

        # Last story naming her deleted? Not yet: another story still does.
        await story_service.delete_story(db_session, test_user.id, first.id)
        assert await _exists(db_session, rose)

        story = await _teller_story(db_session, second.id)
        await resolve_teller(db_session, story, test_user.id, None)
        await db_session.commit()
        assert not await _exists(db_session, rose)

    async def test_media_tag(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        # Spec: teller changed but photo tag remains.
        rose = await _person(db_session)
        story = await _story(db_session, test_user, test_legacy, rose)
        media_id = await _photo(db_session, test_user, test_legacy, rose)
        await db_session.commit()

        story = await _teller_story(db_session, story.id)
        await resolve_teller(
            db_session,
            story,
            test_user.id,
            NewTellerChoice(kind="new", name="Iris Walsh", confirmation="knows"),
        )
        await db_session.commit()
        assert await _exists(db_session, rose)

        await media_service.delete_media(db_session, test_user.id, media_id)
        assert not await _exists(db_session, rose)

    async def test_legacy_subject(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        subject = await _person(db_session, "Ada Walsh")
        legacy = Legacy(name="Grandma Ada", created_by=test_user.id, person_id=subject)
        db_session.add(legacy)
        story = await _story(db_session, test_user, test_legacy, subject)
        await db_session.commit()

        await story_service.delete_story(db_session, test_user.id, story.id)
        assert await _exists(db_session, subject)

        # legacies.person_id is required: the use ends with the legacy.
        await db_session.delete(legacy)
        assert await remove_unused_person(db_session, subject)
        await db_session.commit()
        assert not await _exists(db_session, subject)

    async def test_knowledge_entity(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        rose = await _person(db_session)
        node = KgNode(
            legacy_id=test_legacy.id,
            type="person",
            name="Rose",
            name_key="rose",
            person_id=rose,
        )
        db_session.add(node)
        media_id = await _photo(db_session, test_user, test_legacy, rose)
        await db_session.commit()

        await media_service.untag_person(db_session, test_user.id, media_id, rose)
        assert await _exists(db_session, rose)

        await db_session.delete(node)
        assert await remove_unused_person(db_session, rose)
        await db_session.commit()
        assert not await _exists(db_session, rose)

    async def test_legacy_link(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        rose = await _person(db_session)
        link = LegacyLink(
            person_id=rose,
            requester_legacy_id=test_legacy.id,
            target_legacy_id=test_legacy_2.id,
            requested_by=test_user.id,
        )
        db_session.add(link)
        story = await _story(db_session, test_user, test_legacy, rose)
        await db_session.commit()

        await story_service.delete_story(db_session, test_user.id, story.id)
        assert await _exists(db_session, rose)

        await db_session.delete(link)
        assert await remove_unused_person(db_session, rose)
        await db_session.commit()
        assert not await _exists(db_session, rose)

    async def test_linked_account(
        self,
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
        member = await _person(db_session, "Member", user_id=test_user_2.id)
        story = await _story(db_session, test_user, test_legacy, member)
        await db_session.commit()

        # The named member removes their name: their linked record stays.
        await remove_own_name(db_session, story.id, test_user_2.id)
        assert await _exists(db_session, member)

        # Unlinked (as account deletion does), nothing else uses it.
        record = await db_session.get(Person, member)
        assert record is not None
        record.user_id = None
        assert await remove_unused_person(db_session, member)
        await db_session.commit()
        assert not await _exists(db_session, member)


class TestCallers:
    async def test_last_story_deleted_removes_the_teller(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        # Spec scenario: last story deleted.
        rose = await _person(db_session)
        story = await _story(db_session, test_user, test_legacy, rose)
        await db_session.commit()

        await story_service.delete_story(db_session, test_user.id, story.id)
        assert not await _exists(db_session, rose)

    async def test_changing_the_teller_removes_an_unused_previous_one(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        story = await _story(db_session, test_user, test_legacy)
        await db_session.commit()
        story = await _teller_story(db_session, story.id)

        typo = await resolve_teller(
            db_session,
            story,
            test_user.id,
            NewTellerChoice(kind="new", name="Rose Wlash", confirmation="knows"),
        )
        await db_session.commit()
        assert typo is not None
        typo_id = typo.id

        story = await _teller_story(db_session, story.id)
        fixed = await resolve_teller(
            db_session,
            story,
            test_user.id,
            NewTellerChoice(kind="new", name="Rose Walsh", confirmation="knows"),
        )
        await db_session.commit()
        assert fixed is not None
        assert not await _exists(db_session, typo_id)
        assert await _exists(db_session, fixed.id)

    async def test_untagging_the_last_photo_removes_the_person(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        rose = await _person(db_session)
        first = await _photo(db_session, test_user, test_legacy, rose)
        second = await _photo(db_session, test_user, test_legacy, rose)
        await db_session.commit()

        await media_service.untag_person(db_session, test_user.id, first, rose)
        assert await _exists(db_session, rose)
        await media_service.untag_person(db_session, test_user.id, second, rose)
        assert not await _exists(db_session, rose)

    async def test_media_delete_checks_every_person_tagged(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        rose = await _person(db_session)
        iris = await _person(db_session, "Iris Walsh")
        media_id = await _photo(db_session, test_user, test_legacy, rose, iris)
        await _story(db_session, test_user, test_legacy, iris)
        await db_session.commit()

        await media_service.delete_media(db_session, test_user.id, media_id)
        assert not await _exists(db_session, rose)
        assert await _exists(db_session, iris)  # still a story's teller

    async def test_discarding_a_draft_removes_its_new_teller(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        rose = await _person(db_session)
        story = await _story(db_session, test_user, test_legacy, rose)
        story.status = "draft"
        conversation = AIConversation(user_id=test_user.id, persona_id="biographer")
        db_session.add(conversation)
        await db_session.flush()
        db_session.add(
            StoryEvolutionSession(
                story_id=story.id,
                base_version_number=1,
                conversation_id=conversation.id,
                phase="elicitation",
                created_by=test_user.id,
            )
        )
        await db_session.commit()

        result = await story_evolution.discard_active_session(
            db_session, story.id, test_user.id
        )
        assert result is not None and result.story_deleted
        assert not await _exists(db_session, rose)

    async def test_removal_logs_and_counts_without_the_name(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        rose = await _person(db_session, "Rose Walsh")
        story = await _story(db_session, test_user, test_legacy, rose)
        await db_session.commit()
        counter = PERSONS_REMOVED.labels(reason="unused")
        before = counter._value.get()

        with caplog.at_level(logging.INFO, logger="app.services.teller"):
            await story_service.delete_story(db_session, test_user.id, story.id)

        assert counter._value.get() == before + 1
        removed = [r for r in caplog.records if r.getMessage() == "person.removed"]
        assert len(removed) == 1
        assert removed[0].person_id == str(rose)  # type: ignore[attr-defined]
        assert removed[0].reason == "unused"  # type: ignore[attr-defined]
        assert "Rose" not in repr(removed[0].__dict__)

    async def test_an_unknown_or_missing_id_is_a_no_op(
        self, db_session: AsyncSession
    ) -> None:
        assert not await remove_unused_person(db_session, None)
        assert not await remove_unused_person(db_session, uuid4())


class TestTagPersonById:
    """``tag_person`` never returns a hidden person by identifier."""

    async def _hidden_teller(self, db: AsyncSession, outsider: User) -> UUID:
        """A teller of another family's private story only."""
        subject = await _person(db, "Otto Walsh")
        other = Legacy(
            name="Otto",
            created_by=outsider.id,
            visibility="private",
            person_id=subject,
        )
        db.add(other)
        await db.flush()
        db.add(LegacyMember(legacy_id=other.id, user_id=outsider.id, role="creator"))
        hidden = await _person(db, "Hidden Walsh")
        await _story(db, outsider, other, hidden)
        await db.commit()
        return hidden

    async def test_visible_person_is_tagged(
        self,
        client: AsyncClient,
        test_user: User,
        test_legacy: Legacy,
        test_media: Media,
    ) -> None:
        response = await client.post(
            f"/api/media/{test_media.id}/people",
            json={"person_id": str(test_legacy.person_id), "role": "subject"},
            headers=create_auth_headers_for_user(test_user),
        )
        assert response.status_code in (200, 201)
        assert response.json()["person_id"] == str(test_legacy.person_id)

    async def test_hidden_person_answers_like_an_unknown_id(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        test_user_4: User,
        test_media: Media,
    ) -> None:
        hidden = await self._hidden_teller(db_session, test_user_4)
        headers = create_auth_headers_for_user(test_user)
        url = f"/api/media/{test_media.id}/people"

        unknown = await client.post(
            url, json={"person_id": str(uuid4()), "role": "subject"}, headers=headers
        )
        refused = await client.post(
            url, json={"person_id": str(hidden), "role": "subject"}, headers=headers
        )

        assert unknown.status_code == refused.status_code == 404
        assert refused.json() == unknown.json()
        assert "Hidden" not in refused.text
        tags = await db_session.execute(
            select(MediaPerson).where(MediaPerson.person_id == hidden)
        )
        assert tags.scalars().all() == []

    async def test_own_record_is_tagged_on_an_item_in_no_legacy(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        media = Media(
            owner_id=test_user.id,
            filename="loose.jpg",
            content_type="image/jpeg",
            size_bytes=1024,
            storage_path=f"users/{test_user.id}/loose.jpg",
            confirmed_at=datetime.now(timezone.utc),
            prepared_at=datetime.now(timezone.utc),
        )
        db_session.add(media)
        mine = await _person(db_session, "Cousin", created_by_user_id=test_user.id)
        await db_session.commit()

        tagged = await media_service.tag_person(
            db_session,
            test_user.id,
            media.id,
            MediaPersonCreate(person_id=mine, role="subject"),
        )
        assert tagged.person_id == mine
