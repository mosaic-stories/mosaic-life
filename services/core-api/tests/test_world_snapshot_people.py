"""Tellers in the World snapshot and in sync (``story-told-by`` design D9).

Covers the ``world-snapshot`` requirements this change modifies: each story
summary names its teller's person, the people collection holds the tellers of
the returned stories and no one else, and teller changes reach sync with the
story itself.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import BackgroundTasks
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.story import Story
from app.models.user import User
from app.schemas.legacy import LegacyUpdate
from app.schemas.profile import ProfileUpdate
from app.schemas.story import StoryUpdate
from app.schemas.teller import (
    MemberTellerChoice,
    NewTellerChoice,
    PersonTellerChoice,
    SubjectTellerChoice,
    TellerChoice,
)
from app.schemas.world import (
    WorldLegacy,
    WorldPerson,
    WorldStory,
    WorldUser,
    WorldView,
    WorldViewer,
)
from app.services import legacy as legacy_service
from app.services import profile as profile_service
from app.services import story as story_service
from app.services import teller as teller_service
from app.services import world_snapshot as ws
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World, make_story
from tests.world_client import ClientState, unresolved_references, view_of

pytestmark = pytest.mark.asyncio

_COLLECTIONS = ("nodes", "claims", "stories", "media", "people", "users")


async def _get(
    client: AsyncClient,
    user: User,
    legacy: Legacy,
    query: str = "",
    *,
    etag: str | None = None,
) -> Response:
    headers = create_auth_headers_for_user(user)
    if etag:
        headers["If-None-Match"] = etag
    return await client.get(
        f"/api/world/v1/legacies/{legacy.id}/world{query}", headers=headers
    )


async def _full(client: AsyncClient, user: User, legacy: Legacy) -> dict[str, Any]:
    response = await _get(client, user, legacy)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert body["mode"] == "full"
    return body


async def _sync(
    client: AsyncClient, user: User, legacy: Legacy, cursor: str
) -> dict[str, Any]:
    response = await _get(client, user, legacy, f"?since={cursor}")
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert body["mode"] == "delta"
    return body


async def _set_teller(
    db: AsyncSession, author: User, story: Story, choice: TellerChoice | None
) -> None:
    await story_service.update_story(
        db, author.id, story.id, StoryUpdate(teller=choice), BackgroundTasks()
    )


def _rose() -> NewTellerChoice:
    return NewTellerChoice(kind="new", name="Rose Walsh", confirmation="knows")


def _story(body: dict[str, Any], story: Story) -> dict[str, Any]:
    found: dict[str, Any] = next(s for s in body["stories"] if s["id"] == str(story.id))
    return found


def _ids(body: dict[str, Any], name: str) -> set[str]:
    return {item["id"] for item in body[name]}


def _no_changed_items(body: dict[str, Any]) -> bool:
    return not any(body[name] for name in _COLLECTIONS)


def _assert_sync_equals_full(
    before: dict[str, Any], delta: dict[str, Any], fresh: dict[str, Any]
) -> None:
    state = ClientState()
    state.apply(before)
    state.apply(delta)
    assert state.missing == [] and unresolved_references(state) == []
    assert state.collections() == view_of(fresh)


class TestPeopleInTheSnapshot:
    async def test_no_teller_means_no_people(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        body = await _full(client, kg_world.member, kg_world.legacy)
        assert body["people"] == []
        assert all(s["teller_person_id"] is None for s in body["stories"])

    async def test_teller_of_a_readable_story_is_present(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        await _set_teller(db_session, kg_world.owner, kg_world.chicago_story, _rose())
        body = await _full(client, kg_world.member, kg_world.legacy)

        (rose,) = body["people"]
        assert rose["name"] == "Rose Walsh"
        assert rose["kind"] == "person"
        assert rose["user_id"] is None
        assert _story(body, kg_world.chicago_story)["teller_person_id"] == rose["id"]
        others = [
            s for s in body["stories"] if s["id"] != str(kg_world.chicago_story.id)
        ]
        assert all(s["teller_person_id"] is None for s in others)

    async def test_member_teller_carries_their_user(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        await _set_teller(
            db_session,
            kg_world.owner,
            kg_world.springfield_story,
            MemberTellerChoice(kind="member", user_id=kg_world.member.id),
        )
        body = await _full(client, kg_world.member, kg_world.legacy)

        (person,) = body["people"]
        assert person["kind"] == "member"
        assert person["user_id"] == str(kg_world.member.id)
        assert person["name"] == kg_world.member.name
        assert (
            _story(body, kg_world.springfield_story)["teller_person_id"] == person["id"]
        )
        assert str(kg_world.member.id) in _ids(body, "users")

    async def test_subject_teller_uses_kind_subject_and_the_legacy_name(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        await _set_teller(
            db_session,
            kg_world.owner,
            kg_world.chicago_story,
            SubjectTellerChoice(
                kind="subject", legacy_id=kg_world.legacy.id, confirmation="deceased"
            ),
        )
        body = await _full(client, kg_world.member, kg_world.legacy)

        assert body["people"] == [
            {
                "id": str(kg_world.legacy.person_id),
                "name": kg_world.legacy.name,
                "kind": "subject",
                "user_id": None,
            }
        ]
        # The subject's knowledge entity is unchanged and separate.
        subject_node = body["legacy"]["subject_node_id"]
        assert subject_node and subject_node != str(kg_world.legacy.person_id)

    async def test_one_teller_of_two_stories_is_listed_once_and_sorted(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        await _set_teller(db_session, kg_world.owner, kg_world.chicago_story, _rose())
        rose_id = (await _full(client, kg_world.owner, kg_world.legacy))["people"][0][
            "id"
        ]
        await _set_teller(
            db_session,
            kg_world.owner,
            kg_world.springfield_story,
            NewTellerChoice(kind="new", name="aaron Bell", confirmation="knows"),
        )
        third = await make_story(db_session, kg_world.owner, kg_world.legacy, "Third")
        await _set_teller(
            db_session,
            kg_world.owner,
            third,
            PersonTellerChoice(
                kind="person", person_id=UUID(rose_id), confirmation="knows"
            ),
        )
        body = await _full(client, kg_world.member, kg_world.legacy)
        # By name (case-insensitively) then id; Rose once for two stories.
        assert [p["name"] for p in body["people"]] == ["aaron Bell", "Rose Walsh"]
        assert _story(body, third)["teller_person_id"] == rose_id
        assert _story(body, kg_world.chicago_story)["teller_person_id"] == rose_id

    async def test_teller_only_on_another_members_personal_story_is_absent(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        await _set_teller(db_session, kg_world.owner, kg_world.personal_story, _rose())

        member = await _full(client, kg_world.member, kg_world.legacy)
        assert member["people"] == []
        assert "Rose Walsh" not in str(member)
        await db_session.refresh(kg_world.personal_story)
        rose_id = kg_world.personal_story.teller_person_id
        assert rose_id is not None
        assert str(rose_id) not in str(member)

        # The author reads their personal story, so they see her.
        owner = await _full(client, kg_world.owner, kg_world.legacy)
        assert [p["id"] for p in owner["people"]] == [str(rose_id)]


class TestHiddenTellerChangesAreSilent:
    async def test_naming_or_renaming_a_hidden_teller_moves_no_etag_or_delta(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        hidden = await make_story(
            db_session, kg_world.owner, kg_world.legacy, "Only mine", "personal"
        )
        first = await _get(client, kg_world.member, kg_world.legacy)
        before = first.json()
        head = await ws.read_head(db_session, kg_world.legacy.id)

        await _set_teller(db_session, kg_world.owner, hidden, _rose())
        # The change was noted (the log moved), yet the member cannot see it.
        assert await ws.read_head(db_session, kg_world.legacy.id) > head
        repeat = await _get(
            client, kg_world.member, kg_world.legacy, etag=first.headers["etag"]
        )
        assert repeat.status_code == 304

        delta_response = await _get(
            client, kg_world.member, kg_world.legacy, f"?since={before['cursor']}"
        )
        assert delta_response.headers["etag"] == first.headers["etag"]
        delta = delta_response.json()
        assert delta["mode"] == "delta"
        assert _no_changed_items(delta)
        assert delta["present"]["people"] == []
        assert "Rose Walsh" not in str(delta)

        # A later change of that teller (to a member) stays silent too.
        await _set_teller(
            db_session,
            kg_world.owner,
            hidden,
            MemberTellerChoice(kind="member", user_id=kg_world.member.id),
        )
        repeat = await _get(
            client, kg_world.member, kg_world.legacy, etag=first.headers["etag"]
        )
        assert repeat.status_code == 304
        delta = await _sync(client, kg_world.member, kg_world.legacy, delta["cursor"])
        assert _no_changed_items(delta)
        assert delta["present"]["people"] == []


class TestTellerChangesSync:
    async def test_set_change_and_clear_sync_like_a_full_read(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        reader, legacy, story = kg_world.member, kg_world.legacy, kg_world.chicago_story

        before = await _full(client, reader, legacy)
        await _set_teller(db_session, kg_world.owner, story, _rose())
        delta = await _sync(client, reader, legacy, before["cursor"])
        (rose,) = delta["people"]
        assert rose["name"] == "Rose Walsh"
        assert _story(delta, story)["teller_person_id"] == rose["id"]
        assert delta["present"]["people"] == [rose["id"]]
        after_set = await _full(client, reader, legacy)
        _assert_sync_equals_full(before, delta, after_set)

        # Changed to a member: the member's person and user come along, and
        # Rose leaves `present`.
        await _set_teller(
            db_session,
            kg_world.owner,
            story,
            MemberTellerChoice(kind="member", user_id=reader.id),
        )
        delta = await _sync(client, reader, legacy, after_set["cursor"])
        (member,) = delta["people"]
        assert member["kind"] == "member" and member["user_id"] == str(reader.id)
        assert str(reader.id) in _ids(delta, "users")
        assert delta["present"]["people"] == [member["id"]]
        after_change = await _full(client, reader, legacy)
        _assert_sync_equals_full(after_set, delta, after_change)

        # The named member removes their name: the summary has no teller.
        await teller_service.remove_own_name(db_session, story.id, reader.id)
        delta = await _sync(client, reader, legacy, after_change["cursor"])
        assert _story(delta, story)["teller_person_id"] is None
        assert delta["people"] == [] and delta["present"]["people"] == []
        _assert_sync_equals_full(
            after_change, delta, await _full(client, reader, legacy)
        )

    async def test_member_rename_resends_their_person(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        await _set_teller(
            db_session,
            kg_world.owner,
            kg_world.chicago_story,
            MemberTellerChoice(kind="member", user_id=kg_world.member.id),
        )
        before = await _full(client, kg_world.owner, kg_world.legacy)

        await profile_service.update_profile(
            db_session, kg_world.member.id, ProfileUpdate(name="Renamed Member")
        )
        delta = await _sync(client, kg_world.owner, kg_world.legacy, before["cursor"])
        (person,) = delta["people"]
        assert person["name"] == "Renamed Member"
        assert delta["stories"] == []
        _assert_sync_equals_full(
            before, delta, await _full(client, kg_world.owner, kg_world.legacy)
        )

    async def test_legacy_rename_resends_the_subject(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        await _set_teller(
            db_session,
            kg_world.owner,
            kg_world.chicago_story,
            SubjectTellerChoice(
                kind="subject", legacy_id=kg_world.legacy.id, confirmation="deceased"
            ),
        )
        before = await _full(client, kg_world.member, kg_world.legacy)

        await legacy_service.update_legacy(
            db_session,
            kg_world.owner.id,
            kg_world.legacy.id,
            LegacyUpdate(name="Grandma Ada"),
        )
        delta = await _sync(client, kg_world.member, kg_world.legacy, before["cursor"])
        (subject,) = delta["people"]
        assert subject == {
            "id": str(kg_world.legacy.person_id),
            "name": "Grandma Ada",
            "kind": "subject",
            "user_id": None,
        }
        _assert_sync_equals_full(
            before, delta, await _full(client, kg_world.member, kg_world.legacy)
        )

    async def test_admirer_sees_tellers_of_stories_they_can_read(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=kg_world.legacy.id, user_id=test_user_3.id, role="admirer"
            )
        )
        await db_session.commit()
        before = await _full(client, test_user_3, kg_world.legacy)
        await _set_teller(db_session, kg_world.owner, kg_world.chicago_story, _rose())
        delta = await _sync(client, test_user_3, kg_world.legacy, before["cursor"])
        _assert_sync_equals_full(
            before, delta, await _full(client, test_user_3, kg_world.legacy)
        )


async def test_build_delta_brings_tellers_and_renamed_people() -> None:
    """A changed story brings its teller and the teller's user; a person is
    resent by its own ref, by its linked user's change, or (the subject) by a
    legacy change; a hidden person id brings nothing."""
    now = datetime.now(UTC)
    author, member_user = uuid4(), uuid4()
    rose, member, subject = uuid4(), uuid4(), uuid4()

    def story(teller: UUID | None) -> WorldStory:
        return WorldStory(
            id=uuid4(),
            title="T",
            author_id=author,
            visibility="private",
            status="published",
            created_at=now,
            teller_person_id=teller,
        )

    by_member, by_rose, by_subject = story(member), story(rose), story(subject)
    view = WorldView(
        legacy=WorldLegacy(id=uuid4(), name="Ada"),
        viewer=WorldViewer(role="advocate", can_review=True),
        nodes=[],
        claims=[],
        stories=[by_member, by_rose, by_subject],
        media=[],
        people=[
            WorldPerson(id=subject, name="Ada", kind="subject"),
            WorldPerson(id=member, name="Max", kind="member", user_id=member_user),
            WorldPerson(id=rose, name="Rose", kind="person"),
        ],
        users=[WorldUser(id=author, name="A"), WorldUser(id=member_user, name="Max")],
    )

    delta = ws.build_delta(
        view, ws.ChangedIds(stories={by_member.id}, people={uuid4()}), cursor="c"
    )
    assert [p.id for p in delta.people] == [member]
    assert {u.id for u in delta.users} == {author, member_user}
    assert delta.present is not None
    assert delta.present.people == [subject, member, rose]

    by_ref = ws.build_delta(view, ws.ChangedIds(people={rose}), cursor="c")
    assert by_ref.stories == [] and [p.id for p in by_ref.people] == [rose]
    assert by_ref.users == []

    by_user = ws.build_delta(view, ws.ChangedIds(users={member_user}), cursor="c")
    assert [p.id for p in by_user.people] == [member]
    assert [u.id for u in by_user.users] == [member_user]

    by_legacy = ws.build_delta(view, ws.ChangedIds(legacy_changed=True), cursor="c")
    assert [p.id for p in by_legacy.people] == [subject]

    nothing = ws.build_delta(view, ws.ChangedIds(), cursor="c")
    assert nothing.people == [] and nothing.present is not None
    assert nothing.present.people == [subject, member, rose]
