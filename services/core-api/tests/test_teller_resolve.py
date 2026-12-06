"""Tests for ``resolve_teller`` and the teller display resolver (story-told-by).

Design D4 (confirmation), D7 (the choice kinds) and D8 (display names); the
``story-tellers`` and ``person-records`` specs.
"""

import logging
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.associations import StoryLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.person import Person
from app.models.story import Story
from app.models.story_teller_decline import StoryTellerDecline
from app.models.user import User
from app.observability.metrics import STORY_TELLER_CHANGES
from app.schemas.teller import (
    MemberTellerChoice,
    NewTellerChoice,
    PersonTellerChoice,
    SubjectTellerChoice,
    TellerChoice,
)
from app.services.story import list_public_stories
from app.services.teller import resolve_teller, teller_identities, teller_views

CHOICE = TypeAdapter(TellerChoice | None)


@dataclass
class Setting:
    legacy: Legacy  # private; author creator, member advocate, pending
    other: Legacy  # the outsider's legacy; the author is not a member
    subject: Person  # Ada Walsh, no account; the legacy is "Grandma Ada"
    story: Story  # the author's private published story in ``legacy``
    readable_teller: Person  # Iris: teller of the member's readable story
    hidden_teller: Person  # Rose: teller only of the member's personal story


async def _story(
    db: AsyncSession,
    author: User,
    legacies: list[Legacy],
    *,
    visibility: str = "private",
    teller: Person | None = None,
) -> Story:
    story = Story(
        author_id=author.id,
        title="A story",
        content="...",
        visibility=visibility,
        status="published",
        teller_person_id=teller.id if teller else None,
        teller_confirmation="knows" if teller else None,
    )
    db.add(story)
    await db.flush()
    for position, legacy in enumerate(legacies):
        db.add(
            StoryLegacy(
                story_id=story.id,
                legacy_id=legacy.id,
                role="primary" if position == 0 else "secondary",
                position=position,
            )
        )
    await db.flush()
    return story


@pytest_asyncio.fixture
async def setting(
    db_session: AsyncSession,
    test_user: User,  # author, creator
    test_user_2: User,  # member, advocate
    test_user_3: User,  # pending
    test_user_4: User,  # outsider: creator of another legacy only
) -> Setting:
    db = db_session
    subject = Person(canonical_name="Ada Walsh")
    other_subject = Person(canonical_name="Otto Walsh")
    iris = Person(canonical_name="Iris Walsh")
    rose = Person(canonical_name="Rose Walsh")
    db.add_all([subject, other_subject, iris, rose])
    await db.flush()
    legacy = Legacy(
        name="Grandma Ada",
        created_by=test_user.id,
        visibility="private",
        person_id=subject.id,
    )
    other = Legacy(
        name="Otto",
        created_by=test_user_4.id,
        visibility="private",
        person_id=other_subject.id,
    )
    db.add_all([legacy, other])
    await db.flush()
    db.add_all(
        [
            LegacyMember(legacy_id=legacy.id, user_id=test_user.id, role="creator"),
            LegacyMember(legacy_id=legacy.id, user_id=test_user_2.id, role="advocate"),
            LegacyMember(legacy_id=legacy.id, user_id=test_user_3.id, role="pending"),
            LegacyMember(legacy_id=other.id, user_id=test_user_4.id, role="creator"),
        ]
    )
    await db.flush()
    story = await _story(db, test_user, [legacy])
    await _story(db, test_user_2, [legacy], teller=iris)
    await _story(db, test_user_2, [legacy], visibility="personal", teller=rose)
    await db.commit()
    return Setting(
        legacy=legacy,
        other=other,
        subject=subject,
        story=story,
        readable_teller=iris,
        hidden_teller=rose,
    )


async def _person_count(db: AsyncSession) -> int:
    return (await db.execute(select(func.count()).select_from(Person))).scalar_one()


async def _refused(
    db: AsyncSession, story: Story, author: User, choice: Any, status: int = 422
) -> str:
    before = (story.teller_person_id, story.teller_confirmation)
    persons = await _person_count(db)
    with pytest.raises(HTTPException) as exc:
        await resolve_teller(db, story, author.id, CHOICE.validate_python(choice))
    assert exc.value.status_code == status
    assert (story.teller_person_id, story.teller_confirmation) == before
    assert await _person_count(db) == persons
    return str(exc.value.detail)


@pytest.mark.asyncio
class TestKinds:
    async def test_subject_without_account_needs_confirmation(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        choice = {"kind": "subject", "legacy_id": str(setting.legacy.id)}
        await _refused(db_session, setting.story, test_user, choice)

        person = await resolve_teller(
            db_session,
            setting.story,
            test_user.id,
            SubjectTellerChoice(
                kind="subject", legacy_id=setting.legacy.id, confirmation="deceased"
            ),
        )
        assert person is not None and person.id == setting.subject.id
        assert setting.story.teller_person_id == setting.subject.id
        assert setting.story.teller_confirmation == "deceased"
        assert setting.story.teller_confirmed_by == test_user.id
        assert setting.story.teller_confirmed_at is not None

    async def test_subject_with_account_needs_none(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_4: User,
    ):
        setting.subject.user_id = test_user_4.id
        await db_session.flush()
        person = await resolve_teller(
            db_session,
            setting.story,
            test_user.id,
            SubjectTellerChoice(kind="subject", legacy_id=setting.legacy.id),
        )
        assert person is not None and person.id == setting.subject.id
        assert setting.story.teller_confirmation is None
        assert setting.story.teller_confirmed_by is None

    async def test_member_gets_linked_person_once(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_2: User,
    ):
        choice = MemberTellerChoice(kind="member", user_id=test_user_2.id)
        first = await resolve_teller(db_session, setting.story, test_user.id, choice)
        assert first is not None
        assert first.user_id == test_user_2.id
        assert first.canonical_name == "Test User 2"
        assert first.created_by_user_id == test_user.id
        assert setting.story.teller_person_id == first.id
        assert setting.story.teller_confirmation is None

        persons = await _person_count(db_session)
        second_story = await _story(db_session, test_user, [setting.legacy])
        second = await resolve_teller(db_session, second_story, test_user.id, choice)
        assert second is not None and second.id == first.id
        # Re-naming on the first story is a no-op, too.
        again = await resolve_teller(db_session, setting.story, test_user.id, choice)
        assert again is not None and again.id == first.id
        assert await _person_count(db_session) == persons

    async def test_visible_person_needs_confirmation(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        iris = setting.readable_teller
        choice = {"kind": "person", "person_id": str(iris.id)}
        await _refused(db_session, setting.story, test_user, choice)

        person = await resolve_teller(
            db_session,
            setting.story,
            test_user.id,
            PersonTellerChoice(kind="person", person_id=iris.id, confirmation="knows"),
        )
        assert person is not None and person.id == iris.id
        assert setting.story.teller_confirmation == "knows"

    async def test_new_person(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        person = await resolve_teller(
            db_session,
            setting.story,
            test_user.id,
            NewTellerChoice(kind="new", name="  Rose Walsh ", confirmation="knows"),
        )
        assert person is not None
        assert person.canonical_name == "Rose Walsh"
        assert person.created_by_user_id == test_user.id
        assert person.user_id is None
        assert person.id != setting.hidden_teller.id
        assert setting.story.teller_person_id == person.id
        assert setting.story.teller_confirmation == "knows"

    async def test_new_person_requires_confirmation_and_name(self):
        with pytest.raises(ValidationError):
            CHOICE.validate_python({"kind": "new", "name": "Rose Walsh"})
        with pytest.raises(ValidationError):
            CHOICE.validate_python(
                {"kind": "new", "name": "  ", "confirmation": "knows"}
            )
        with pytest.raises(ValidationError):
            CHOICE.validate_python(
                {"kind": "new", "name": "Rose", "confirmation": "maybe"}
            )
        assert CHOICE.validate_python(None) is None

    async def test_clear(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        await resolve_teller(
            db_session,
            setting.story,
            test_user.id,
            NewTellerChoice(kind="new", name="Rose Walsh", confirmation="knows"),
        )
        assert (
            await resolve_teller(db_session, setting.story, test_user.id, None) is None
        )
        assert setting.story.teller_person_id is None
        assert setting.story.teller_confirmation is None
        assert setting.story.teller_confirmed_by is None
        assert setting.story.teller_confirmed_at is None


@pytest.mark.asyncio
class TestRefusals:
    async def test_non_member(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_4: User,
    ):
        detail = await _refused(
            db_session,
            setting.story,
            test_user,
            {"kind": "member", "user_id": str(test_user_4.id)},
        )
        unknown = await _refused(
            db_session,
            setting.story,
            test_user,
            {"kind": "member", "user_id": str(uuid4())},
        )
        assert detail == unknown

    async def test_pending_member(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_3: User,
    ):
        await _refused(
            db_session,
            setting.story,
            test_user,
            {"kind": "member", "user_id": str(test_user_3.id)},
        )

    async def test_invisible_person_answers_as_unknown(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        hidden = await _refused(
            db_session,
            setting.story,
            test_user,
            {
                "kind": "person",
                "person_id": str(setting.hidden_teller.id),
                "confirmation": "knows",
            },
        )
        unknown = await _refused(
            db_session,
            setting.story,
            test_user,
            {"kind": "person", "person_id": str(uuid4()), "confirmation": "knows"},
        )
        assert hidden == unknown

    async def test_subject_of_other_legacy(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        await _refused(
            db_session,
            setting.story,
            test_user,
            {
                "kind": "subject",
                "legacy_id": str(setting.other.id),
                "confirmation": "knows",
            },
        )

    async def test_declined_member(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_2: User,
    ):
        db_session.add(
            StoryTellerDecline(story_id=setting.story.id, user_id=test_user_2.id)
        )
        await db_session.flush()
        await _refused(
            db_session,
            setting.story,
            test_user,
            {"kind": "member", "user_id": str(test_user_2.id)},
        )
        # Not on another story, where they have not declined.
        other_story = await _story(db_session, test_user, [setting.legacy])
        await resolve_teller(
            db_session,
            other_story,
            test_user.id,
            MemberTellerChoice(kind="member", user_id=test_user_2.id),
        )
        # Nor through their linked record by person id on the declined story.
        linked = (
            await db_session.execute(
                select(Person).where(Person.user_id == test_user_2.id)
            )
        ).scalar_one()
        await _refused(
            db_session,
            setting.story,
            test_user,
            {"kind": "person", "person_id": str(linked.id)},
        )

    async def test_non_author(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user_2: User,
    ):
        await _refused(db_session, setting.story, test_user_2, None, status=403)


@pytest.mark.asyncio
class TestConfirmation:
    async def test_cleared_when_teller_changes(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_2: User,
    ):
        story = setting.story
        await resolve_teller(
            db_session,
            story,
            test_user.id,
            PersonTellerChoice(
                kind="person",
                person_id=setting.readable_teller.id,
                confirmation="knows",
            ),
        )
        assert story.teller_confirmation == "knows"

        # To a member: no confirmation is kept.
        await resolve_teller(
            db_session,
            story,
            test_user.id,
            MemberTellerChoice(kind="member", user_id=test_user_2.id),
        )
        assert story.teller_confirmation is None
        assert story.teller_confirmed_by is None
        assert story.teller_confirmed_at is None

        # Back to a person without an account: asked for again.
        await _refused(
            db_session,
            story,
            test_user,
            {"kind": "person", "person_id": str(setting.readable_teller.id)},
        )

    async def test_change_between_people_without_accounts_asks_again(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        story = setting.story
        await resolve_teller(
            db_session,
            story,
            test_user.id,
            PersonTellerChoice(
                kind="person",
                person_id=setting.readable_teller.id,
                confirmation="knows",
            ),
        )
        await _refused(
            db_session,
            story,
            test_user,
            {"kind": "subject", "legacy_id": str(setting.legacy.id)},
        )
        assert story.teller_person_id == setting.readable_teller.id

    async def test_same_teller_keeps_or_replaces_confirmation(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        story = setting.story
        iris = setting.readable_teller.id
        await resolve_teller(
            db_session,
            story,
            test_user.id,
            PersonTellerChoice(kind="person", person_id=iris, confirmation="knows"),
        )
        confirmed_at = story.teller_confirmed_at

        await resolve_teller(
            db_session,
            story,
            test_user.id,
            PersonTellerChoice(kind="person", person_id=iris),
        )
        assert story.teller_confirmation == "knows"
        assert story.teller_confirmed_at == confirmed_at

        await resolve_teller(
            db_session,
            story,
            test_user.id,
            PersonTellerChoice(kind="person", person_id=iris, confirmation="deceased"),
        )
        assert story.teller_confirmation == "deceased"


@pytest.mark.asyncio
class TestNamingGrantsNothing:
    async def test_no_membership_change(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_2: User,
    ):
        before = (
            await db_session.execute(
                select(LegacyMember.legacy_id, LegacyMember.user_id, LegacyMember.role)
            )
        ).all()
        await resolve_teller(
            db_session,
            setting.story,
            test_user.id,
            MemberTellerChoice(kind="member", user_id=test_user_2.id),
        )
        await resolve_teller(
            db_session,
            setting.story,
            test_user.id,
            NewTellerChoice(kind="new", name="Rose Walsh", confirmation="knows"),
        )
        after = (
            await db_session.execute(
                select(LegacyMember.legacy_id, LegacyMember.user_id, LegacyMember.role)
            )
        ).all()
        assert sorted(before, key=str) == sorted(after, key=str)
        assert setting.story.author_id == test_user.id
        assert setting.story.visibility == "private"


@pytest.mark.asyncio
class TestObservability:
    async def test_metric_and_log_without_names(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        caplog: pytest.LogCaptureFixture,
    ):
        counter = STORY_TELLER_CHANGES.labels(kind="new", actor="author")
        before = counter._value.get()
        with caplog.at_level(logging.INFO, logger="app.services.teller"):
            await resolve_teller(
                db_session,
                setting.story,
                test_user.id,
                NewTellerChoice(kind="new", name="Rose Walsh", confirmation="knows"),
            )
        assert counter._value.get() == before + 1
        records = [r for r in caplog.records if r.getMessage() == "story.teller_set"]
        assert len(records) == 1
        record: Any = records[0]
        assert record.story_id == str(setting.story.id)
        assert record.user_id == str(test_user.id)
        assert record.teller_kind == "new"
        assert record.confirmation == "knows"
        assert "Rose" not in str(record.__dict__)


@pytest.mark.asyncio
class TestDisplay:
    async def test_names_by_kind(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_2: User,
    ):
        db = db_session
        # The subject is named by the legacy's name, not canonical_name.
        subject_story = setting.story
        await resolve_teller(
            db,
            subject_story,
            test_user.id,
            SubjectTellerChoice(
                kind="subject", legacy_id=setting.legacy.id, confirmation="knows"
            ),
        )
        member_story = await _story(db, test_user, [setting.legacy])
        member = await resolve_teller(
            db,
            member_story,
            test_user.id,
            MemberTellerChoice(kind="member", user_id=test_user_2.id),
        )
        person_story = await _story(db, test_user, [setting.legacy])
        await resolve_teller(
            db,
            person_story,
            test_user.id,
            NewTellerChoice(kind="new", name="Rose Walsh", confirmation="knows"),
        )
        plain = await _story(db, test_user, [setting.legacy])
        # A member renames themselves: the new name shows.
        test_user_2.name = "Tess Walsh"
        await db.flush()

        found = await teller_identities(
            db,
            [subject_story.id, member_story.id, person_story.id, plain.id],
            test_user.id,
        )
        assert plain.id not in found
        assert (found[subject_story.id].kind, found[subject_story.id].name) == (
            "subject",
            "Grandma Ada",
        )
        assert found[subject_story.id].person_id == setting.subject.id
        assert member is not None
        assert found[member_story.id].kind == "member"
        assert found[member_story.id].name == "Tess Walsh"
        assert found[member_story.id].user_id == test_user_2.id
        assert (found[person_story.id].kind, found[person_story.id].name) == (
            "person",
            "Rose Walsh",
        )
        assert await teller_identities(db, [], test_user.id) == {}

        # The username comes with a teller who has an account, so a client can
        # link to the profile; a person without an account has none.
        assert found[member_story.id].username == test_user_2.username
        assert found[person_story.id].username is None
        views = await teller_views(db, [member_story, person_story], test_user.id)
        member_view = views[member_story.id]
        person_view = views[person_story.id]
        assert member_view is not None and person_view is not None
        assert member_view.username == test_user_2.username
        assert person_view.username is None

    async def test_primary_legacy_name_first(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        db = db_session
        # A second legacy about the same person, named differently.
        second = Legacy(
            name="Ada W.",
            created_by=test_user.id,
            visibility="private",
            person_id=setting.subject.id,
        )
        db.add(second)
        await db.flush()
        db.add(LegacyMember(legacy_id=second.id, user_id=test_user.id, role="creator"))
        await db.flush()
        primary_first = await _story(db, test_user, [setting.legacy, second])
        primary_second = await _story(db, test_user, [second, setting.legacy])
        for story in (primary_first, primary_second):
            story.teller_person_id = setting.subject.id
        await db.flush()

        found = await teller_identities(
            db, [primary_first.id, primary_second.id], test_user.id
        )
        assert found[primary_first.id].name == "Grandma Ada"
        assert found[primary_second.id].name == "Ada W."

    async def test_views_constant_queries_and_author_only_confirmation(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_2: User,
    ):
        db = db_session
        stories = [setting.story]
        for _ in range(9):
            stories.append(await _story(db, test_user, [setting.legacy]))
        for story in stories:
            await resolve_teller(
                db,
                story,
                test_user.id,
                PersonTellerChoice(
                    kind="person",
                    person_id=setting.readable_teller.id,
                    confirmation="knows",
                ),
            )
        await db.flush()

        statements: list[str] = []

        def _count(*args: Any) -> None:
            statements.append(args[2])

        engine = db.bind.sync_engine  # type: ignore[union-attr]
        event.listen(engine, "before_cursor_execute", _count)
        try:
            as_author = await teller_views(db, stories, test_user.id)
            author_queries = len(statements)
            as_member = await teller_views(db, stories, test_user_2.id)
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        assert author_queries == 1
        assert len(statements) == 2

        view = as_author[setting.story.id]
        assert view is not None
        assert (view.kind, view.name, view.confirmation) == (
            "person",
            "Iris Walsh",
            "knows",
        )
        assert view.confirmed_by == test_user.id
        assert view.confirmed_at is not None
        other = as_member[setting.story.id]
        assert other is not None
        assert other.confirmation is None
        assert other.confirmed_by is None
        assert other.confirmed_at is None

    async def test_views_without_tellers(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        views = await teller_views(db_session, [setting.story], test_user.id)
        assert views == {setting.story.id: None}


def _kind_name(view: Any) -> tuple[str, str]:
    assert view is not None
    return view.kind, view.name


async def _public_legacy(
    db: AsyncSession, creator: User, name: str, subject: Person
) -> Legacy:
    legacy = Legacy(
        name=name, created_by=creator.id, visibility="public", person_id=subject.id
    )
    db.add(legacy)
    await db.flush()
    db.add(LegacyMember(legacy_id=legacy.id, user_id=creator.id, role="creator"))
    await db.flush()
    return legacy


@pytest.mark.asyncio
class TestDisplayHidesUnknownLegacies:
    """A teller is named by a legacy only when the viewer may know that legacy.

    ``setting.legacy`` ("Grandma Ada") is private; Ada Walsh is its subject.
    """

    async def test_anonymous_public_list(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        db = db_session
        gus = Person(canonical_name="Gus")
        db.add(gus)
        await db.flush()
        garden = await _public_legacy(db, test_user, "Garden Club", gus)
        # A public story in a public legacy, also shared with the private
        # legacy whose subject is the teller.
        hidden = await _story(
            db,
            test_user,
            [garden, setting.legacy],
            visibility="public",
            teller=setting.subject,
        )
        await db.commit()

        listed = {s.id: s for s in await list_public_stories(db, garden.id)}
        assert _kind_name(listed[hidden.id].teller) == ("person", "Ada Walsh")
        views = await teller_views(db, [hidden], None)
        assert _kind_name(views[hidden.id]) == ("person", "Ada Walsh")

        # When the teller is also the subject of a public legacy of the story,
        # that legacy names them, even though the private one is primary.
        ada_public = await _public_legacy(
            db, test_user, "Ada, in public", setting.subject
        )
        shown = await _story(
            db,
            test_user,
            [setting.legacy, ada_public],
            visibility="public",
            teller=setting.subject,
        )
        await db.commit()
        listed = {s.id: s for s in await list_public_stories(db, ada_public.id)}
        assert _kind_name(listed[shown.id].teller) == ("subject", "Ada, in public")

    async def test_signed_in_member_and_non_member(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_2: User,
        test_user_3: User,
        test_user_4: User,
    ):
        db = db_session
        gus = Person(canonical_name="Gus")
        db.add(gus)
        await db.flush()
        garden = await _public_legacy(db, test_user_4, "Garden Club", gus)
        story = await _story(
            db,
            test_user_4,
            [garden, setting.legacy],
            visibility="public",
            teller=setting.subject,
        )
        await db.flush()

        # The outsider and the pending member do not know the private legacy.
        for viewer in (test_user_4, test_user_3):
            views = await teller_views(db, [story], viewer.id)
            assert _kind_name(views[story.id]) == ("person", "Ada Walsh")
        # Active members do, the author among them.
        for viewer in (test_user_2, test_user):
            views = await teller_views(db, [story], viewer.id)
            assert _kind_name(views[story.id]) == ("subject", "Grandma Ada")

        # A subject linked to an account falls back to the member's name.
        setting.subject.user_id = test_user_3.id
        await db.flush()
        views = await teller_views(db, [story], test_user_4.id)
        assert _kind_name(views[story.id]) == ("member", test_user_3.name)
        views = await teller_views(db, [story], None)
        assert _kind_name(views[story.id]) == ("member", test_user_3.name)

    async def test_primary_first_among_known_legacies(
        self,
        db_session: AsyncSession,
        setting: Setting,
        test_user: User,
        test_user_4: User,
    ):
        db = db_session
        ada_w = await _public_legacy(db, test_user, "Ada W.", setting.subject)
        memorial = await _public_legacy(db, test_user, "Ada Memorial", setting.subject)
        # The private legacy is primary; the public ones follow by position.
        private_first = await _story(
            db,
            test_user,
            [setting.legacy, memorial, ada_w],
            visibility="public",
            teller=setting.subject,
        )
        public_first = await _story(
            db,
            test_user,
            [ada_w, setting.legacy, memorial],
            visibility="public",
            teller=setting.subject,
        )
        await db.flush()
        stories = [private_first, public_first]

        member = await teller_views(db, stories, test_user.id)
        assert _kind_name(member[private_first.id]) == ("subject", "Grandma Ada")
        assert _kind_name(member[public_first.id]) == ("subject", "Ada W.")
        for viewer in (None, test_user_4.id):
            views = await teller_views(db, stories, viewer)
            assert _kind_name(views[private_first.id]) == ("subject", "Ada Memorial")
            assert _kind_name(views[public_first.id]) == ("subject", "Ada W.")

    async def test_one_query_for_one_or_five_stories(
        self, db_session: AsyncSession, setting: Setting, test_user: User
    ):
        db = db_session
        gus = Person(canonical_name="Gus")
        db.add(gus)
        await db.flush()
        garden = await _public_legacy(db, test_user, "Garden Club", gus)
        stories = [
            await _story(
                db,
                test_user,
                [garden, setting.legacy],
                visibility="public",
                teller=setting.subject,
            )
            for _ in range(5)
        ]
        await db.flush()

        statements: list[str] = []

        def _count(*args: Any) -> None:
            statements.append(args[2])

        engine = db.bind.sync_engine  # type: ignore[union-attr]
        counts: list[int] = []
        event.listen(engine, "before_cursor_execute", _count)
        try:
            for viewer in (None, test_user.id):
                for batch in (stories[:1], stories):
                    statements.clear()
                    await teller_views(db, batch, viewer)
                    counts.append(len(statements))
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        assert counts == [1, 1, 1, 1]
