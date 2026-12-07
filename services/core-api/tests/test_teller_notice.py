"""A named member is told once that a story they can read names them
(``story-told-by`` task 4.2, design D3; ``story-tellers`` "A member who is named
is told and can remove their name").

``notify_named_tellers`` is the one decision point; story writes and
membership or link grants call it after they commit.
"""

from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from app.models.associations import StoryLegacy
from app.models.invitation import Invitation
from app.models.legacy import Legacy, LegacyMember
from app.models.legacy_link import LegacyLink, LegacyLinkShare
from app.models.notification import Notification
from app.models.person import Person
from app.models.story import Story
from app.models.user import User
from app.services import teller as teller_service
from app.services.invitation import accept_invitation
from app.services.legacy_link import respond_to_link
from app.services.teller import (
    NAMED_NOTICE_MESSAGE,
    NAMED_NOTICE_TITLE,
    STORY_TELLER_NAMED,
    member_person,
    notify_named_tellers,
)


@pytest_asyncio.fixture
async def member_legacy(
    db_session: AsyncSession, test_legacy: Legacy, test_user_2: User
) -> Legacy:
    """``test_legacy`` (creator ``test_user``) with ``test_user_2`` an advocate."""
    db_session.add(
        LegacyMember(legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate")
    )
    await db_session.commit()
    return test_legacy


async def _notices(db: AsyncSession, user: User) -> list[Notification]:
    rows = await db.execute(
        select(Notification).where(
            Notification.type == STORY_TELLER_NAMED, Notification.user_id == user.id
        )
    )
    return list(rows.scalars().all())


async def _create(
    client: AsyncClient,
    headers: dict[str, str],
    legacy: Legacy,
    *,
    teller: dict[str, Any] | None,
    visibility: str = "private",
    status: str = "published",
) -> str:
    body: dict[str, Any] = {
        "title": "A memory",
        "content": "Some words.",
        "visibility": visibility,
        "status": status,
        "legacies": [{"legacy_id": str(legacy.id), "role": "primary", "position": 0}],
    }
    if teller is not None:
        body["teller"] = teller
    response = await client.post("/api/stories/", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _member(user: User) -> dict[str, Any]:
    return {"kind": "member", "user_id": str(user.id)}


async def _direct_story(
    db: AsyncSession,
    *,
    author: User,
    legacy: Legacy,
    teller: User,
    visibility: str = "private",
    status: str = "published",
) -> Story:
    """A story naming ``teller`` written straight to the database."""
    person = await member_person(db, teller.id, author.id)
    story = Story(
        author_id=author.id,
        title="A memory",
        content="Some words.",
        visibility=visibility,
        status=status,
        teller_person_id=person.id,
    )
    db.add(story)
    await db.flush()
    db.add(
        StoryLegacy(story_id=story.id, legacy_id=legacy.id, role="primary", position=0)
    )
    await db.commit()
    return story


class TestStoryWrites:
    @pytest.mark.asyncio
    async def test_create_published_story_tells_the_member_once(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user: User,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        story_id = await _create(
            client, auth_headers, member_legacy, teller=_member(test_user_2)
        )

        notices = await _notices(db_session, test_user_2)
        assert len(notices) == 1
        notice = notices[0]
        assert notice.title == NAMED_NOTICE_TITLE
        assert notice.actor_id == test_user.id
        assert notice.resource_type == "story"
        assert str(notice.resource_id) == story_id
        assert notice.link == f"/legacy/{member_legacy.id}/story/{story_id}"
        # The notice does not quote the story.
        assert "A memory" not in notice.message
        assert "Some words." not in notice.message
        assert notice.status == "unread"

    @pytest.mark.asyncio
    async def test_a_second_save_sends_no_second_notice(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        story_id = await _create(
            client, auth_headers, member_legacy, teller=_member(test_user_2)
        )

        for body in (
            {"title": "Renamed"},
            {"content": "More words."},
            {"teller": _member(test_user_2)},
            {"visibility": "public"},
        ):
            response = await client.put(
                f"/api/stories/{story_id}", json=body, headers=auth_headers
            )
            assert response.status_code == 200, response.text

        assert len(await _notices(db_session, test_user_2)) == 1

    @pytest.mark.asyncio
    async def test_a_draft_sends_none_and_publishing_later_sends_one(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        story_id = await _create(
            client,
            auth_headers,
            member_legacy,
            teller=_member(test_user_2),
            status="draft",
        )
        # Saving the draft again changes nothing for the named member.
        response = await client.put(
            f"/api/stories/{story_id}", json={"title": "Draft"}, headers=auth_headers
        )
        assert response.status_code == 200
        assert await _notices(db_session, test_user_2) == []

        # Publishing: the evolution accept sets status then calls the same
        # function with the story's id.
        story = (
            await db_session.execute(select(Story).where(Story.id == UUID(story_id)))
        ).scalar_one()
        story.status = "published"
        await db_session.commit()
        assert await notify_named_tellers(db_session, story_ids=[story.id]) == 1
        assert len(await _notices(db_session, test_user_2)) == 1

        assert await notify_named_tellers(db_session, story_ids=[story.id]) == 0
        assert len(await _notices(db_session, test_user_2)) == 1

    @pytest.mark.asyncio
    async def test_personal_story_sends_none_until_it_becomes_readable(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        story_id = await _create(
            client,
            auth_headers,
            member_legacy,
            teller=_member(test_user_2),
            visibility="personal",
        )
        assert await _notices(db_session, test_user_2) == []
        # A plain save of the personal story still tells nobody.
        response = await client.put(
            f"/api/stories/{story_id}", json={"title": "Mine"}, headers=auth_headers
        )
        assert response.status_code == 200
        assert await _notices(db_session, test_user_2) == []

        # Widening it to private makes it readable: now they are told, once.
        response = await client.put(
            f"/api/stories/{story_id}",
            json={"visibility": "private"},
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert len(await _notices(db_session, test_user_2)) == 1

    @pytest.mark.asyncio
    async def test_teller_change_tells_the_new_teller_only(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        test_user_3: User,
        db_session: AsyncSession,
    ):
        db_session.add(
            LegacyMember(
                legacy_id=member_legacy.id, user_id=test_user_3.id, role="admirer"
            )
        )
        await db_session.commit()
        story_id = await _create(client, auth_headers, member_legacy, teller=None)
        assert await _notices(db_session, test_user_2) == []

        for user in (test_user_2, test_user_3):
            response = await client.put(
                f"/api/stories/{story_id}",
                json={"teller": _member(user)},
                headers=auth_headers,
            )
            assert response.status_code == 200, response.text

        assert len(await _notices(db_session, test_user_2)) == 1
        assert len(await _notices(db_session, test_user_3)) == 1

    @pytest.mark.asyncio
    async def test_author_naming_themselves_is_not_told(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user: User,
        db_session: AsyncSession,
    ):
        await _create(client, auth_headers, member_legacy, teller=_member(test_user))
        assert await _notices(db_session, test_user) == []

    @pytest.mark.asyncio
    async def test_teller_without_an_account_is_not_told(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        db_session: AsyncSession,
    ):
        await _create(
            client,
            auth_headers,
            member_legacy,
            teller={"kind": "new", "name": "Rose Walsh", "confirmation": "knows"},
        )
        sent = (
            (
                await db_session.execute(
                    select(Notification).where(Notification.type == STORY_TELLER_NAMED)
                )
            )
            .scalars()
            .all()
        )
        assert sent == []

    @pytest.mark.asyncio
    async def test_someone_elses_draft_is_not_readable_so_sends_none(
        self,
        member_legacy: Legacy,
        test_user: User,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        await _direct_story(
            db_session,
            author=test_user,
            legacy=member_legacy,
            teller=test_user_2,
            status="draft",
        )
        assert (
            await notify_named_tellers(db_session, legacy_ids=[member_legacy.id]) == 0
        )
        assert await _notices(db_session, test_user_2) == []


class TestGrants:
    @pytest.mark.asyncio
    async def test_joining_a_legacy_tells_the_named_member_once(
        self,
        test_legacy: Legacy,
        test_user: User,
        test_user_3: User,
        db_session: AsyncSession,
    ):
        story = await _direct_story(
            db_session, author=test_user, legacy=test_legacy, teller=test_user_3
        )
        # Not a member yet: they cannot read it, so nothing is sent.
        assert await notify_named_tellers(db_session, story_ids=[story.id]) == 0
        assert await _notices(db_session, test_user_3) == []

        db_session.add(
            Invitation(
                legacy_id=test_legacy.id,
                email=test_user_3.email,
                role="admirer",
                invited_by=test_user.id,
                token="teller_notice_token",
                expires_at=datetime.now(timezone.utc) + timedelta(days=7),
            )
        )
        await db_session.commit()
        await accept_invitation(
            db=db_session, token="teller_notice_token", user_id=test_user_3.id
        )

        notices = await _notices(db_session, test_user_3)
        assert len(notices) == 1
        assert notices[0].resource_id == story.id
        assert notices[0].link == f"/legacy/{test_legacy.id}/story/{story.id}"

        # A later sweep of the legacy finds nobody left to tell.
        assert await notify_named_tellers(db_session, legacy_ids=[test_legacy.id]) == 0

    @pytest.mark.asyncio
    async def test_accepting_a_link_tells_a_member_of_the_other_legacy(
        self,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
        test_person: Person,
        test_user: User,
        test_user_3: User,
        db_session: AsyncSession,
    ):
        # The named member belongs to legacy 2 only; the story is in legacy 1.
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy_2.id, user_id=test_user_3.id, role="admirer"
            )
        )
        await db_session.commit()
        story = await _direct_story(
            db_session, author=test_user, legacy=test_legacy, teller=test_user_3
        )
        link = LegacyLink(
            person_id=test_person.id,
            requester_legacy_id=test_legacy_2.id,
            target_legacy_id=test_legacy.id,
            requested_by=test_user.id,
            target_share_mode="all",
        )
        db_session.add(link)
        await db_session.commit()
        assert await _notices(db_session, test_user_3) == []

        await respond_to_link(db_session, test_user.id, link.id, "accept")

        notices = await _notices(db_session, test_user_3)
        assert len(notices) == 1
        assert notices[0].resource_id == story.id


async def _private_legacy(db: AsyncSession, creator: User, name: str) -> Legacy:
    person = Person(canonical_name=name)
    db.add(person)
    await db.flush()
    legacy = Legacy(
        name=name, created_by=creator.id, visibility="private", person_id=person.id
    )
    db.add(legacy)
    await db.flush()
    db.add(LegacyMember(legacy_id=legacy.id, user_id=creator.id, role="creator"))
    await db.commit()
    return legacy


def _mentions(notice: Notification, legacy: Legacy) -> bool:
    return any(
        str(legacy.id) in (text or "")
        for text in (notice.title, notice.message, notice.link)
    )


class TestLinkTarget:
    """The notice links only through a legacy the recipient may know."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("recipient_side", ["requester", "target"])
    async def test_link_shared_recipient_gets_their_own_linked_legacy(
        self,
        recipient_side: str,
        test_legacy_2: Legacy,
        test_person: Person,
        test_user: User,
        test_user_3: User,
        db_session: AsyncSession,
    ):
        # The story sits in private legacy 2 only; the recipient is a member of
        # another private legacy that an active link joins to it.
        theirs = await _private_legacy(db_session, test_user_3, "Their Legacy")
        story = await _direct_story(
            db_session, author=test_user, legacy=test_legacy_2, teller=test_user_3
        )
        if recipient_side == "requester":
            # The story side shares everything.
            link = LegacyLink(
                person_id=test_person.id,
                requester_legacy_id=theirs.id,
                target_legacy_id=test_legacy_2.id,
                requested_by=test_user_3.id,
                status="active",
                target_share_mode="all",
            )
            db_session.add(link)
        else:
            # The story side shares this story only.
            link = LegacyLink(
                person_id=test_person.id,
                requester_legacy_id=test_legacy_2.id,
                target_legacy_id=theirs.id,
                requested_by=test_user.id,
                status="active",
                requester_share_mode="selective",
            )
            db_session.add(link)
            await db_session.flush()
            db_session.add(
                LegacyLinkShare(
                    legacy_link_id=link.id,
                    source_legacy_id=test_legacy_2.id,
                    resource_type="story",
                    resource_id=story.id,
                    shared_by=test_user.id,
                )
            )
        await db_session.commit()

        assert await notify_named_tellers(db_session, story_ids=[story.id]) == 1
        (notice,) = await _notices(db_session, test_user_3)
        assert notice.link == f"/legacy/{theirs.id}/story/{story.id}"
        assert not _mentions(notice, test_legacy_2)

    @pytest.mark.asyncio
    async def test_recipient_who_knows_no_legacy_gets_a_notice_without_a_link(
        self,
        test_legacy_2: Legacy,
        test_person: Person,
        test_user: User,
        test_user_3: User,
        db_session: AsyncSession,
    ):
        # A public story kept in a private legacy the recipient is not in. A
        # link that shares nothing from the story side does not count.
        theirs = await _private_legacy(db_session, test_user_3, "Their Legacy")
        db_session.add(
            LegacyLink(
                person_id=test_person.id,
                requester_legacy_id=theirs.id,
                target_legacy_id=test_legacy_2.id,
                requested_by=test_user_3.id,
                status="active",
                target_share_mode="selective",
            )
        )
        await db_session.commit()
        story = await _direct_story(
            db_session,
            author=test_user,
            legacy=test_legacy_2,
            teller=test_user_3,
            visibility="public",
        )

        assert await notify_named_tellers(db_session, story_ids=[story.id]) == 1
        (notice,) = await _notices(db_session, test_user_3)
        assert notice.link is None
        assert notice.resource_id == story.id
        assert notice.message == NAMED_NOTICE_MESSAGE.format(
            author=test_user.name or test_user.username
        )
        assert not _mentions(notice, test_legacy_2)


class TestOnce:
    @pytest.mark.asyncio
    async def test_concurrent_save_and_grant_deliver_once(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        member_legacy: Legacy,
        test_user_2: User,
        db_session: AsyncSession,
    ):
        story_id = await _create(
            client, auth_headers, member_legacy, teller=_member(test_user_2)
        )
        assert len(await _notices(db_session, test_user_2)) == 1

        # A second writer decided from a view in which the notice did not exist
        # yet (it raced the first). The unique index drops its insert.
        async def stale_view(db: AsyncSession, stmt: Select[Any]) -> list[Any]:
            return [(row[0], row[1]) for row in (await db.execute(stmt)).all()]

        with patch.object(teller_service, "_unnotified", stale_view):
            sent = await notify_named_tellers(
                db_session, legacy_ids=[member_legacy.id], user_id=test_user_2.id
            )

        assert sent == 0
        notices = await _notices(db_session, test_user_2)
        assert len(notices) == 1
        assert str(notices[0].resource_id) == story_id
