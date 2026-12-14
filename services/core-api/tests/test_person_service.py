"""Tests for Person matching service.

Matching returns legacy subjects only, through legacies the viewer may
discover (story-told-by design D5, person-records spec).
"""

from datetime import date, datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy, MediaPerson, StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.services.person import find_match_candidates


async def _subject(
    db: AsyncSession,
    name: str,
    creator: User,
    *,
    visibility: str = "public",
    discovery: bool = False,
    person: Person | None = None,
    birth_date: date | None = None,
) -> tuple[Person, Legacy]:
    """A legacy about ``name`` (or about ``person``), created by ``creator``."""
    if person is None:
        person = Person(canonical_name=name, birth_date=birth_date)
        db.add(person)
        await db.flush()
    legacy = Legacy(
        name=name,
        created_by=creator.id,
        visibility=visibility,
        subject_discovery_enabled=discovery,
        person_id=person.id,
    )
    db.add(legacy)
    await db.flush()
    db.add(LegacyMember(legacy_id=legacy.id, user_id=creator.id, role="creator"))
    await db.commit()
    return person, legacy


@pytest.mark.asyncio
class TestFindMatchCandidates:
    async def test_exact_name_match(self, db_session: AsyncSession, test_user: User):
        await _subject(db_session, "John Smith", test_user)

        candidates = await find_match_candidates(
            db=db_session, viewer_id=test_user.id, name="John Smith"
        )
        assert len(candidates) >= 1
        assert candidates[0].canonical_name == "John Smith"
        assert candidates[0].confidence > 0.0

    async def test_no_match(self, db_session: AsyncSession, test_user: User):
        await _subject(db_session, "John Smith", test_user)

        candidates = await find_match_candidates(
            db=db_session, viewer_id=test_user.id, name="Completely Different Name"
        )
        assert len(candidates) == 0

    async def test_date_boosts_confidence(
        self, db_session: AsyncSession, test_user: User
    ):
        await _subject(db_session, "John Smith", test_user, birth_date=date(1950, 1, 1))

        candidates_with_date = await find_match_candidates(
            db=db_session,
            viewer_id=test_user.id,
            name="John Smith",
            birth_date=date(1950, 1, 1),
        )
        candidates_without_date = await find_match_candidates(
            db=db_session, viewer_id=test_user.id, name="John Smith"
        )

        assert len(candidates_with_date) >= 1
        assert len(candidates_without_date) >= 1
        assert (
            candidates_with_date[0].confidence >= candidates_without_date[0].confidence
        )

    async def test_legacy_count(self, db_session: AsyncSession, test_user: User):
        await _subject(db_session, "Person With Legacies", test_user)

        candidates = await find_match_candidates(
            db=db_session, viewer_id=test_user.id, name="Person With Legacies"
        )
        assert len(candidates) >= 1
        assert candidates[0].legacy_count == 1

    async def test_exclude_person_id(self, db_session: AsyncSession, test_user: User):
        person, _ = await _subject(db_session, "Excluded Person", test_user)

        candidates = await find_match_candidates(
            db=db_session,
            viewer_id=test_user.id,
            name="Excluded Person",
            exclude_person_id=person.id,
        )
        assert len(candidates) == 0


@pytest.mark.asyncio
class TestMatchingCoversOnlyDiscoverableSubjects:
    async def test_teller_only_person_is_not_matched(
        self, db_session: AsyncSession, test_user: User, test_user_2: User
    ):
        _, legacy = await _subject(db_session, "Family Legacy", test_user)
        rose = Person(canonical_name="Rose Walsh", created_by_user_id=test_user.id)
        db_session.add(rose)
        await db_session.flush()
        story = Story(
            author_id=test_user.id,
            title="Rose's telling",
            content="...",
            visibility="public",
            teller_person_id=rose.id,
            teller_confirmation="knows",
        )
        db_session.add(story)
        await db_session.flush()
        db_session.add(
            StoryLegacy(
                story_id=story.id, legacy_id=legacy.id, role="primary", position=0
            )
        )
        await db_session.commit()

        for viewer in (test_user, test_user_2):
            candidates = await find_match_candidates(
                db=db_session, viewer_id=viewer.id, name="Rose Walsh"
            )
            assert candidates == []

    async def test_photo_tag_only_person_is_not_matched(
        self, db_session: AsyncSession, test_user: User, test_user_2: User
    ):
        _, legacy = await _subject(db_session, "Family Legacy", test_user)
        tagged = Person(canonical_name="Tagged Cousin", created_by_user_id=test_user.id)
        media = Media(
            owner_id=test_user.id,
            filename="photo.jpg",
            content_type="image/jpeg",
            size_bytes=10,
            storage_path="user/x/photo.jpg",
            confirmed_at=datetime.now(timezone.utc),
            prepared_at=datetime.now(timezone.utc),
        )
        db_session.add_all([tagged, media])
        await db_session.flush()
        db_session.add_all(
            [
                MediaLegacy(
                    media_id=media.id, legacy_id=legacy.id, role="primary", position=0
                ),
                MediaPerson(media_id=media.id, person_id=tagged.id, role="subject"),
            ]
        )
        await db_session.commit()

        for viewer in (test_user, test_user_2):
            candidates = await find_match_candidates(
                db=db_session, viewer_id=viewer.id, name="Tagged Cousin"
            )
            assert candidates == []

    async def test_public_subject_is_matched_by_anyone(
        self, db_session: AsyncSession, test_user: User, test_user_2: User
    ):
        person, _ = await _subject(db_session, "Public Subject", test_user)

        candidates = await find_match_candidates(
            db=db_session, viewer_id=test_user_2.id, name="Public Subject"
        )
        assert [c.person_id for c in candidates] == [person.id]
        assert candidates[0].legacy_count == 1

    async def test_private_subject_hidden_from_outsider(
        self, db_session: AsyncSession, test_user: User, test_user_2: User
    ):
        person, _ = await _subject(
            db_session, "Private Subject", test_user, visibility="private"
        )

        outsider = await find_match_candidates(
            db=db_session, viewer_id=test_user_2.id, name="Private Subject"
        )
        member = await find_match_candidates(
            db=db_session, viewer_id=test_user.id, name="Private Subject"
        )
        assert outsider == []
        assert [c.person_id for c in member] == [person.id]

    async def test_pending_member_does_not_discover(
        self, db_session: AsyncSession, test_user: User, test_user_2: User
    ):
        _, legacy = await _subject(
            db_session, "Private Subject", test_user, visibility="private"
        )
        db_session.add(
            LegacyMember(legacy_id=legacy.id, user_id=test_user_2.id, role="pending")
        )
        await db_session.commit()

        candidates = await find_match_candidates(
            db=db_session, viewer_id=test_user_2.id, name="Private Subject"
        )
        assert candidates == []

    async def test_opt_in_then_revoke(
        self, db_session: AsyncSession, test_user: User, test_user_2: User
    ):
        person, legacy = await _subject(
            db_session, "Opted Subject", test_user, visibility="private"
        )

        legacy.subject_discovery_enabled = True
        await db_session.commit()
        opted_in = await find_match_candidates(
            db=db_session, viewer_id=test_user_2.id, name="Opted Subject"
        )
        assert [c.person_id for c in opted_in] == [person.id]

        legacy.subject_discovery_enabled = False
        await db_session.commit()
        revoked = await find_match_candidates(
            db=db_session, viewer_id=test_user_2.id, name="Opted Subject"
        )
        assert revoked == []

    async def test_shared_subject_counts_only_discoverable_legacies(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_user_3: User,
    ):
        person, _ = await _subject(db_session, "Shared Subject", test_user)
        await _subject(
            db_session,
            "Shared Subject",
            test_user_2,
            visibility="private",
            person=person,
        )

        outsider = await find_match_candidates(
            db=db_session, viewer_id=test_user_3.id, name="Shared Subject"
        )
        assert len(outsider) == 1
        assert outsider[0].legacy_count == 1

        member = await find_match_candidates(
            db=db_session, viewer_id=test_user_2.id, name="Shared Subject"
        )
        assert len(member) == 1
        assert member[0].legacy_count == 2

    async def test_hidden_subjects_filtered_before_the_limit(
        self, db_session: AsyncSession, test_user: User, test_user_2: User
    ):
        for _ in range(4):
            await _subject(db_session, "Margaret Hale", test_user, visibility="private")
        visible, _ = await _subject(db_session, "Margaret Hale", test_user)

        candidates = await find_match_candidates(
            db=db_session, viewer_id=test_user_2.id, name="Margaret Hale", limit=1
        )
        assert [c.person_id for c in candidates] == [visible.id]
