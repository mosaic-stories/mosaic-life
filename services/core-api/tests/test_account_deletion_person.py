"""Account deletion and person records (story-told-by design D6, (a); task 6.2).

``person-records`` spec, "Deleting an account removes the member's person
record": the member's linked record goes and every story naming them has no
teller, unless the record is a legacy's subject, which keeps it unlinked. The
records only the account's own stories, photos and legacies used go with them.
The person and story writes are bulk statements the World tripwire cannot see,
so the change log is checked here directly.
"""

import logging
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import MediaLegacy, MediaPerson, StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.media import Media
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.models.world import WorldChange
from app.observability.metrics import PERSONS_REMOVED
from tests.test_knowledge_ownership import _delete_account, enforce_foreign_keys  # noqa: F401

pytestmark = pytest.mark.asyncio


async def _person(db: AsyncSession, name: str, **kw: object) -> UUID:
    person = Person(canonical_name=name, **kw)
    db.add(person)
    await db.flush()
    return person.id


async def _legacy(db: AsyncSession, creator: User, person_id: UUID) -> Legacy:
    legacy = Legacy(
        name="Other", created_by=creator.id, visibility="private", person_id=person_id
    )
    db.add(legacy)
    await db.flush()
    db.add(LegacyMember(legacy_id=legacy.id, user_id=creator.id, role="creator"))
    await db.flush()
    return legacy


async def _story(
    db: AsyncSession,
    author: User,
    legacies: list[Legacy],
    teller_id: UUID | None = None,
    *,
    confirmed: bool = False,
) -> UUID:
    story = Story(
        author_id=author.id,
        title="A story",
        content="...",
        visibility="private",
        status="published",
        teller_person_id=teller_id,
        teller_confirmation="knows" if confirmed else None,
        teller_confirmed_by=author.id if confirmed else None,
        teller_confirmed_at=datetime.now(timezone.utc) if confirmed else None,
    )
    db.add(story)
    await db.flush()
    for i, legacy in enumerate(legacies):
        db.add(
            StoryLegacy(
                story_id=story.id,
                legacy_id=legacy.id,
                role="primary" if i == 0 else "secondary",
                position=i,
            )
        )
    await db.flush()
    return story.id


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


async def _record(db: AsyncSession, person_id: UUID) -> Person | None:
    return (
        await db.execute(
            select(Person)
            .where(Person.id == person_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _fresh_story(db: AsyncSession, story_id: UUID) -> Story | None:
    return (
        await db.execute(
            select(Story)
            .where(Story.id == story_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _noted(db: AsyncSession, story_id: UUID) -> set[tuple[UUID, str]]:
    rows = await db.execute(
        select(WorldChange.legacy_id, WorldChange.kind).where(
            WorldChange.ref_type == "story", WorldChange.ref_id == story_id
        )
    )
    return {(legacy_id, kind) for legacy_id, kind in rows.all()}


async def _join(db: AsyncSession, legacy: Legacy, user: User) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role="advocate"))
    await db.flush()


async def test_member_named_on_anothers_story(
    enforce_foreign_keys: None,  # noqa: F811
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_legacy: Legacy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The story stays, has no teller, and both its legacies see the change."""
    second = await _legacy(db_session, test_user, await _person(db_session, "Otto"))
    await _join(db_session, test_legacy, test_user_2)
    member = await _person(
        db_session, "Member", user_id=test_user_2.id, created_by_user_id=test_user.id
    )
    story_id = await _story(
        db_session, test_user, [test_legacy, second], member, confirmed=True
    )
    photo_id = await _photo(db_session, test_user, test_legacy, member)
    await db_session.commit()
    deleted_id = test_user_2.id
    legacy_ids = {test_legacy.id, second.id}
    counter = PERSONS_REMOVED.labels(reason="account_deleted")
    before = counter._value.get()

    with caplog.at_level(logging.INFO, logger="app.services.teller"):
        await _delete_account(db_session, deleted_id)

    assert await _record(db_session, member) is None
    story = await _fresh_story(db_session, story_id)
    assert story is not None
    assert story.teller_person_id is None
    assert story.teller_confirmation is None
    assert story.teller_confirmed_by is None
    assert story.teller_confirmed_at is None
    assert {(lid, "story.updated") for lid in legacy_ids} <= await _noted(
        db_session, story_id
    )
    tags = await db_session.execute(
        select(MediaPerson).where(MediaPerson.media_id == photo_id)
    )
    assert tags.scalars().all() == []
    assert counter._value.get() == before + 1
    removed = [r for r in caplog.records if r.getMessage() == "person.removed"]
    assert [r.reason for r in removed] == ["account_deleted"]  # type: ignore[attr-defined]
    assert "Member" not in repr(removed[0].__dict__)


async def test_member_who_is_a_legacys_subject(
    enforce_foreign_keys: None,  # noqa: F811
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_legacy: Legacy,
) -> None:
    """The legacy keeps its subject, whose record no longer names an account."""
    await _join(db_session, test_legacy, test_user_2)
    subject = test_legacy.person_id
    record = await db_session.get(Person, subject)
    assert record is not None
    record.user_id = test_user_2.id
    story_id = await _story(db_session, test_user, [test_legacy], subject)
    await db_session.commit()
    legacy_id = test_legacy.id

    await _delete_account(db_session, test_user_2.id)

    kept = await _record(db_session, subject)
    assert kept is not None and kept.user_id is None
    legacy = (
        await db_session.execute(
            select(Legacy)
            .where(Legacy.id == legacy_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert legacy.person_id == subject
    # The story still names the subject, now a person without an account; how
    # that teller is shown changed, so the story is noted.
    story = await _fresh_story(db_session, story_id)
    assert story is not None and story.teller_person_id == subject
    assert (legacy_id, "story.updated") in await _noted(db_session, story_id)


async def test_own_content_takes_unused_people_with_it(
    enforce_foreign_keys: None,  # noqa: F811
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_legacy: Legacy,
) -> None:
    """People only the account's stories and photos used go; others stay."""
    await _join(db_session, test_legacy, test_user_2)
    leaver = test_user_2.id
    rose = await _person(db_session, "Rose", created_by_user_id=leaver)
    lily = await _person(db_session, "Lily", created_by_user_id=leaver)
    ada = await _person(db_session, "Ada", created_by_user_id=leaver)
    await _story(db_session, test_user_2, [test_legacy], rose, confirmed=True)
    await _story(db_session, test_user_2, [test_legacy], ada, confirmed=True)
    await _photo(db_session, test_user_2, test_legacy, lily)
    # Ada is also named on a story that stays.
    await _story(db_session, test_user, [test_legacy], ada, confirmed=True)
    await db_session.commit()
    counter = PERSONS_REMOVED.labels(reason="account_deleted")
    before = counter._value.get()

    await _delete_account(db_session, leaver)

    assert await _record(db_session, rose) is None
    assert await _record(db_session, lily) is None
    kept = await _record(db_session, ada)
    assert kept is not None and kept.created_by_user_id is None
    assert counter._value.get() == before + 2


async def test_subject_only_of_a_legacy_the_account_created(
    enforce_foreign_keys: None,  # noqa: F811
    db_session: AsyncSession,
    test_user: User,
    test_user_2: User,
    test_legacy: Legacy,
) -> None:
    """That legacy goes with the account, so the record is deleted, not kept."""
    await _join(db_session, test_legacy, test_user_2)
    own = await _person(db_session, "Leaver", user_id=test_user_2.id)
    await _legacy(db_session, test_user_2, own)
    otto = await _person(db_session, "Otto")
    await _legacy(db_session, test_user_2, otto)
    story_id = await _story(db_session, test_user, [test_legacy], own)
    await db_session.commit()

    await _delete_account(db_session, test_user_2.id)

    assert await _record(db_session, own) is None
    assert await _record(db_session, otto) is None
    story = await _fresh_story(db_session, story_id)
    assert story is not None and story.teller_person_id is None
