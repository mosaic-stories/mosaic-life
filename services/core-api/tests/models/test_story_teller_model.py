"""Data model for story-told-by: teller columns, declines, person links, ref type.

SQLite runs these through ``fk_db`` (foreign keys on). The migration file is
checked for the pieces SQLite cannot show.
"""

from pathlib import Path

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy
from app.models.person import Person
from app.models.story import Story
from app.models.story_teller_decline import StoryTellerDecline
from app.models.user import User
from app.models.world import REF_TYPES

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "d7a3f1c85e62_add_story_teller.py"
)


def test_person_is_a_ref_type_and_media_is_kept() -> None:
    assert "person" in REF_TYPES
    assert "media" in REF_TYPES


def test_migration_lists_both_ref_types_and_restores_on_downgrade() -> None:
    text = MIGRATION.read_text()
    assert '"media"' in text and '"person"' in text
    assert "DELETE FROM world_changes WHERE ref_type = 'person'" in text


@pytest.mark.asyncio
async def test_legacy_discovery_defaults_off(
    fk_db: AsyncSession, test_legacy: Legacy
) -> None:
    assert test_legacy.subject_discovery_enabled is False


@pytest.mark.asyncio
async def test_story_teller_defaults_to_null(
    fk_db: AsyncSession, test_story: Story
) -> None:
    assert test_story.teller_person_id is None
    assert test_story.teller_confirmation is None
    assert test_story.teller_confirmed_by is None
    assert test_story.teller_confirmed_at is None


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["knows", "deceased"])
async def test_valid_confirmations_accepted(
    fk_db: AsyncSession, test_story: Story, value: str
) -> None:
    test_story.teller_confirmation = value
    await fk_db.commit()
    await fk_db.refresh(test_story)
    assert test_story.teller_confirmation == value


@pytest.mark.asyncio
async def test_invalid_confirmation_rejected(
    fk_db: AsyncSession, test_story: Story
) -> None:
    test_story.teller_confirmation = "maybe"
    with pytest.raises(IntegrityError):
        await fk_db.commit()


@pytest.mark.asyncio
async def test_deleting_teller_person_nulls_story_teller(
    fk_db: AsyncSession, test_story: Story
) -> None:
    person = Person(canonical_name="Rose")
    fk_db.add(person)
    await fk_db.flush()
    test_story.teller_person_id = person.id
    await fk_db.commit()

    await fk_db.execute(delete(Person).where(Person.id == person.id))
    await fk_db.commit()
    await fk_db.refresh(test_story)
    assert test_story.teller_person_id is None


@pytest.mark.asyncio
async def test_one_person_record_per_user(fk_db: AsyncSession, test_user: User) -> None:
    fk_db.add(Person(canonical_name="A", user_id=test_user.id))
    await fk_db.commit()
    fk_db.add(Person(canonical_name="B", user_id=test_user.id))
    with pytest.raises(IntegrityError):
        await fk_db.commit()


@pytest.mark.asyncio
async def test_many_persons_may_have_no_user(
    fk_db: AsyncSession, test_user: User
) -> None:
    fk_db.add_all(
        [
            Person(canonical_name="A", created_by_user_id=test_user.id),
            Person(canonical_name="B", created_by_user_id=test_user.id),
        ]
    )
    await fk_db.commit()


@pytest.mark.asyncio
async def test_deleting_user_unlinks_person(
    fk_db: AsyncSession, test_user_2: User
) -> None:
    person = Person(
        canonical_name="M", user_id=test_user_2.id, created_by_user_id=test_user_2.id
    )
    fk_db.add(person)
    await fk_db.commit()

    await fk_db.execute(delete(User).where(User.id == test_user_2.id))
    await fk_db.commit()
    await fk_db.refresh(person)
    assert person.user_id is None
    assert person.created_by_user_id is None


@pytest.mark.asyncio
async def test_decline_primary_key_and_cascades(
    fk_db: AsyncSession, test_story: Story, test_user_2: User
) -> None:
    fk_db.add(StoryTellerDecline(story_id=test_story.id, user_id=test_user_2.id))
    await fk_db.commit()
    row = (await fk_db.execute(select(StoryTellerDecline))).scalar_one()
    assert row.created_at is not None

    story_id = test_story.id
    with pytest.raises(IntegrityError):
        await fk_db.execute(
            insert(StoryTellerDecline).values(story_id=story_id, user_id=test_user_2.id)
        )
    await fk_db.rollback()

    await fk_db.execute(delete(Story).where(Story.id == story_id))
    await fk_db.commit()
    assert (await fk_db.execute(select(StoryTellerDecline))).scalars().all() == []
