"""What each subscriber is told (world-api-foundation, task groups 11 and 13.3).

Drives ``on_wake`` the way the stream does: ``connect`` builds a subscriber the
way the route does (a baseline for a first connection, a ``Last-Event-ID`` for a
resume) and ``wake`` evaluates it after a change.
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.models.legacy import LegacyMember
from app.models.user import User
from app.observability.metrics import WORLD_EVENTS_SENT
from app.schemas.associations import LegacyAssociationCreate
from app.schemas.story import StoryCreate, StoryUpdate
from app.services import knowledge as k
from app.services import member as member_service
from app.services import story as story_service
from app.services import world_events as svc
from app.services import world_snapshot as ws
from app.services.knowledge import EntityMention, StoryKnowledge
from app.services.world_cursor import decode_cursor
from app.services.world_events import (
    CloseStream,
    ServerSentEvent,
    StreamConfig,
    StreamSession,
    Subscriber,
    WorldEventWatcher,
)
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World, find_claim

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def watcher(db_engine: Any) -> AsyncGenerator[WorldEventWatcher, None]:
    w = WorldEventWatcher(
        async_sessionmaker(db_engine, expire_on_commit=False), poll_interval=2
    )
    svc.set_watcher(w)
    yield w
    svc.set_watcher(None)


@pytest_asyncio.fixture
async def admirer(db_session: AsyncSession, kg_world: World, test_user_3: User) -> User:
    db_session.add(
        LegacyMember(
            legacy_id=kg_world.legacy.id, user_id=test_user_3.id, role="admirer"
        )
    )
    await db_session.commit()
    return test_user_3


async def connect(
    db: AsyncSession,
    world: World,
    user: User,
    *,
    resume: str | None = None,
    include: bool = False,
) -> Subscriber:
    """A subscriber as the route builds it."""
    member = await db.get(LegacyMember, (world.legacy.id, user.id))
    assert member is not None
    sub = Subscriber(
        user_id=user.id,
        legacy_id=world.legacy.id,
        role=member.role,
        can_review=member.role in ("advocate", "creator"),
        last_event_id=resume,
        observed_version=await ws.read_head(db, world.legacy.id),
        include_disputed=include,
    )
    if resume is None:
        await svc.establish_baseline(sub)
    return sub


def names(events: list[ServerSentEvent]) -> list[str]:
    return [e.event for e in events]


def refs(events: list[ServerSentEvent]) -> list[dict[str, str]]:
    return [json.loads(e.data)["ref"] for e in events if e.data != "{}"]


async def create_story(
    db: AsyncSession, world: World, visibility: str, title: str = "New story"
) -> UUID:
    created = await story_service.create_story(
        db,
        world.owner.id,
        StoryCreate(
            title=title,
            content="Body",
            visibility=visibility,
            legacies=[
                LegacyAssociationCreate(legacy_id=world.legacy.id, role="primary")
            ],
        ),
    )
    return created.id


async def gather(db: AsyncSession, world: World, story_id: UUID, name: str) -> None:
    await k.replace_story_knowledge(
        db,
        story_id=story_id,
        legacy_id=world.legacy.id,
        knowledge=StoryKnowledge(
            entities=[EntityMention("person", name, role="about", confidence=0.9)],
            model_id="test-model",
        ),
    )


class TestKnowledgeEvents:
    async def test_another_member_confirms_a_visible_claim(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.confirm_claim(db_session, family.id, kg_world.owner.id)

        events = await svc.on_wake(sub)

        assert names(events) == ["claim.confirmed"]
        assert refs(events) == [{"type": "claim", "id": str(family.id)}]

    async def test_every_event_carries_the_same_fresh_cursor(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        story_id = await create_story(db_session, kg_world, "private")
        await gather(db_session, kg_world, story_id, "Cousin Vera")

        events = await svc.on_wake(sub)

        assert "story.created" in names(events) and len(events) > 1
        (token,) = {e.id for e in events}
        assert token is not None
        cursor = decode_cursor(
            token, legacy_id=kg_world.legacy.id, user_id=kg_world.member.id
        )
        assert cursor is not None
        assert cursor.version == await ws.read_head(db_session, kg_world.legacy.id)
        assert cursor.digest == sub.digest

    async def test_a_published_story_the_subscriber_can_read(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        story_id = await create_story(db_session, kg_world, "private")

        events = await svc.on_wake(sub)

        assert names(events) == ["story.created"]
        assert refs(events) == [{"type": "story", "id": str(story_id)}]

    async def test_an_updated_story_is_story_updated(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        await story_service.update_story(
            db=db_session,
            user_id=kg_world.owner.id,
            story_id=kg_world.chicago_story.id,
            data=StoryUpdate(title="Chicago, again"),
            background_tasks=BackgroundTasks(),
        )

        assert names(await svc.on_wake(sub)) == ["story.updated"]

    async def test_another_members_personal_story_is_not_announced(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        head = await ws.read_head(db_session, kg_world.legacy.id)
        story_id = await create_story(db_session, kg_world, "personal", "Mine alone")
        await gather(db_session, kg_world, story_id, "Cousin Vera")
        assert await ws.read_head(db_session, kg_world.legacy.id) > head

        assert await svc.on_wake(sub) == []
        # The hidden change is not examined again either.
        assert sub.evaluated_version == await ws.read_head(
            db_session, kg_world.legacy.id
        )
        assert await svc.on_wake(sub) == []

    async def test_a_story_leaving_the_view_is_a_bare_sync(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        await story_service.update_story(
            db=db_session,
            user_id=kg_world.owner.id,
            story_id=kg_world.chicago_story.id,
            data=StoryUpdate(visibility="personal"),
            background_tasks=BackgroundTasks(),
        )

        events = await svc.on_wake(sub)

        assert names(events) == ["sync"]
        assert events[0].data == "{}" and events[0].id is not None

    async def test_an_admirer_is_not_told_of_proposed_claims(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        kg_world: World,
        admirer: User,
    ) -> None:
        advocate = await connect(db_session, kg_world, kg_world.member)
        reader = await connect(db_session, kg_world, admirer)
        await gather(db_session, kg_world, kg_world.chicago_story.id, "Cousin Vera")

        assert names(await svc.on_wake(advocate)) == ["claim.proposed"]
        assert await svc.on_wake(reader) == []

    async def test_more_than_twenty_changes_become_one_sync(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        for n in range(svc.MAX_TYPED_EVENTS + 1):
            await create_story(db_session, kg_world, "private", f"Story {n}")

        assert names(await svc.on_wake(sub)) == ["sync"]

    async def test_a_claim_update_with_no_typed_event_is_a_sync(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        # Removing a story leaves the view and its claims' evidence changes.
        await story_service.delete_story(
            db_session, kg_world.owner.id, kg_world.chicago_story.id
        )

        assert names(await svc.on_wake(sub)) == ["sync"]


class TestInclude:
    async def test_a_reviewer_following_disputed_claims_hears_the_dispute(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        following = await connect(db_session, kg_world, kg_world.member, include=True)
        plain = await connect(db_session, kg_world, kg_world.member)
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.dispute_claim(db_session, family.id, kg_world.owner.id)

        assert names(await svc.on_wake(following)) == ["claim.disputed"]
        # Without it the claim left their view: nothing names it.
        assert names(await svc.on_wake(plain)) == ["sync"]

    async def test_include_is_ignored_below_advocate(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        kg_world: World,
        admirer: User,
    ) -> None:
        sub = await connect(db_session, kg_world, admirer, include=True)
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.dispute_claim(db_session, family.id, kg_world.owner.id)

        assert await svc.on_wake(sub) == []


class TestAccessChanges:
    async def test_a_removed_member_is_closed_at_the_next_wake(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        await member_service.remove_member(
            db_session, kg_world.legacy.id, kg_world.member.id, kg_world.owner.id
        )

        with pytest.raises(CloseStream) as closing:
            await svc.on_wake(sub)
        assert closing.value.reason == "membership_removed"

    async def test_a_removed_member_cannot_reconnect(
        self,
        client: AsyncClient,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        await member_service.remove_member(
            db_session, kg_world.legacy.id, kg_world.member.id, kg_world.owner.id
        )
        response = await client.get(
            f"/api/world/v1/legacies/{kg_world.legacy.id}/events",
            headers={**create_auth_headers_for_user(kg_world.member)},
        )
        assert response.status_code == 403
        assert watcher.stream_count() == 0

    async def test_a_lowered_role_gets_a_sync_then_follows_admirer_rules(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        await member_service.change_member_role(
            db_session,
            kg_world.legacy.id,
            kg_world.member.id,
            "admirer",
            kg_world.owner.id,
        )

        events = await svc.on_wake(sub)
        assert names(events) == ["sync"]
        assert (sub.role, sub.can_review) == ("admirer", False)

        # An admirer is not told of proposed claims any more.
        await gather(db_session, kg_world, kg_world.chicago_story.id, "Cousin Vera")
        assert await svc.on_wake(sub) == []

    async def test_a_raised_role_gets_a_sync(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        kg_world: World,
        admirer: User,
    ) -> None:
        sub = await connect(db_session, kg_world, admirer)
        await member_service.change_member_role(
            db_session, kg_world.legacy.id, admirer.id, "advocate", kg_world.owner.id
        )

        assert names(await svc.on_wake(sub)) == ["sync"]


class TestResume:
    async def last_id(
        self, db: AsyncSession, world: World, user: User, change: Any
    ) -> str:
        """The id of an event the user received, after a change they can see."""
        sub = await connect(db, world, user)
        await change()
        (event,) = await svc.on_wake(sub)
        assert event.id is not None
        return event.id

    async def test_a_missed_visible_confirm_is_reported(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        member, owner = kg_world.member, kg_world.owner
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        chicago = await find_claim(db_session, "is_a", "Aunt Rose")

        async def first() -> None:
            await k.confirm_claim(db_session, family.id, owner.id)

        last = await self.last_id(db_session, kg_world, member, first)
        # The connection drops; this happens while the member is away.
        await k.confirm_claim(db_session, chicago.id, owner.id)

        sub = await connect(db_session, kg_world, member, resume=last)
        events = await svc.on_wake(sub)

        assert names(events) == ["claim.confirmed"]
        assert refs(events) == [{"type": "claim", "id": str(chicago.id)}]

    async def test_nothing_missed_sends_nothing_even_after_hidden_changes(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")

        async def first() -> None:
            await k.confirm_claim(db_session, family.id, kg_world.owner.id)

        last = await self.last_id(db_session, kg_world, kg_world.member, first)

        sub = await connect(db_session, kg_world, kg_world.member, resume=last)
        assert await svc.on_wake(sub) == []  # nothing happened at all

        story_id = await create_story(db_session, kg_world, "personal", "Mine alone")
        await gather(db_session, kg_world, story_id, "Cousin Vera")
        again = await connect(db_session, kg_world, kg_world.member, resume=last)
        assert await svc.on_wake(again) == []  # hidden changes only
        assert await svc.on_wake(again) == []

    async def test_a_missed_departure_from_the_view_is_a_sync(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")

        async def first() -> None:
            await k.confirm_claim(db_session, family.id, kg_world.owner.id)

        last = await self.last_id(db_session, kg_world, kg_world.member, first)
        await story_service.update_story(
            db=db_session,
            user_id=kg_world.owner.id,
            story_id=kg_world.chicago_story.id,
            data=StoryUpdate(visibility="personal"),
            background_tasks=BackgroundTasks(),
        )

        sub = await connect(db_session, kg_world, kg_world.member, resume=last)
        assert names(await svc.on_wake(sub)) == ["sync"]

    @pytest.mark.parametrize("token", ["garbage", "p.9"])
    async def test_an_unusable_position_is_a_sync(
        self,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        kg_world: World,
        token: str,
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member, resume=token)
        assert names(await svc.on_wake(sub)) == ["sync"]
        assert await svc.on_wake(sub) == []  # now current

    async def test_another_members_position_is_a_sync(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")

        async def first() -> None:
            await k.confirm_claim(db_session, family.id, kg_world.owner.id)

        theirs = await self.last_id(db_session, kg_world, kg_world.member, first)
        sub = await connect(db_session, kg_world, kg_world.owner, resume=theirs)
        assert names(await svc.on_wake(sub)) == ["sync"]

    async def test_a_position_for_another_include_is_a_sync(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        family = await find_claim(db_session, "family_of", "Aunt Rose")

        async def first() -> None:
            await k.confirm_claim(db_session, family.id, kg_world.owner.id)

        last = await self.last_id(db_session, kg_world, kg_world.member, first)
        sub = await connect(
            db_session, kg_world, kg_world.member, resume=last, include=True
        )
        assert names(await svc.on_wake(sub)) == ["sync"]

    async def test_a_removed_member_cannot_resume(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member, resume="x")
        await member_service.remove_member(
            db_session, kg_world.legacy.id, kg_world.member.id, kg_world.owner.id
        )
        with pytest.raises(CloseStream):
            await svc.on_wake(sub)


class TestStateEvents:
    def url(self, world: World, tail: str) -> str:
        return f"/api/world/v1/legacies/{world.legacy.id}/apps/web/state{tail}"

    async def put(
        self, client: AsyncClient, world: World, user: User, tail: str, value: Any
    ) -> None:
        response = await client.put(
            self.url(world, tail),
            headers=create_auth_headers_for_user(user),
            json={"value": value},
        )
        assert response.status_code in (200, 201), response.text

    async def test_a_shared_write_reaches_the_other_member(
        self,
        client: AsyncClient,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        await self.put(client, kg_world, kg_world.owner, "/shared/layout", {"a": 1})

        events = await svc.on_wake(sub)

        assert names(events) == ["state.updated"]
        assert refs(events) == [
            {"type": "state", "app": "web", "scope": "shared", "key": "layout"}
        ]
        assert events[0].id is not None

    async def test_an_admirer_can_read_shared_state(
        self,
        client: AsyncClient,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        kg_world: World,
        admirer: User,
    ) -> None:
        sub = await connect(db_session, kg_world, admirer)
        await self.put(client, kg_world, kg_world.owner, "/shared/a:b", 1)

        events = await svc.on_wake(sub)
        assert refs(events)[0]["key"] == "a:b"  # keys may hold colons

    async def test_a_private_write_reaches_only_its_owner(
        self,
        client: AsyncClient,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        other = await connect(db_session, kg_world, kg_world.member)
        owner = await connect(db_session, kg_world, kg_world.owner)
        await self.put(client, kg_world, kg_world.owner, "/me/draft", "secret")

        assert await svc.on_wake(other) == []
        events = await svc.on_wake(owner)
        assert refs(events) == [
            {"type": "state", "app": "web", "scope": "me", "key": "draft"}
        ]
        assert "secret" not in events[0].data

    async def test_a_removal_is_announced_and_state_follows_a_resume(
        self,
        client: AsyncClient,
        watcher: WorldEventWatcher,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        await self.put(client, kg_world, kg_world.owner, "/shared/k", 1)
        first = await connect(db_session, kg_world, kg_world.member)
        # Reconnect after missing a removal.
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.confirm_claim(db_session, family.id, kg_world.owner.id)
        (seen,) = await svc.on_wake(first)
        assert seen.id is not None
        removed = await client.delete(
            self.url(kg_world, "/shared/k"),
            headers=create_auth_headers_for_user(kg_world.owner),
        )
        assert removed.status_code == 204

        sub = await connect(db_session, kg_world, kg_world.member, resume=seen.id)
        assert names(await svc.on_wake(sub)) == ["state.updated"]


class TestStream:
    async def test_events_are_written_with_their_id_and_counted(
        self, watcher: WorldEventWatcher, db_session: AsyncSession, kg_world: World
    ) -> None:
        sub = await connect(db_session, kg_world, kg_world.member)
        watcher.subscribe(sub)
        stream = StreamSession(watcher, sub)
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.confirm_claim(db_session, family.id, kg_world.owner.id)
        sub.wake.set()
        counter = WORLD_EVENTS_SENT.labels(event="claim.confirmed")
        before = counter._value.get()

        async def never() -> bool:
            return False

        chunks = [
            chunk
            async for chunk in svc.stream_events(
                stream,
                StreamConfig(heartbeat_seconds=10, lifetime_seconds=0.2),
                never,
            )
        ]

        (event,) = [c for c in chunks if "event: claim.confirmed" in c]
        assert event.startswith("id: ") and f'"id":"{family.id}"' in event
        assert counter._value.get() == before + 1
        assert stream.events_sent == 1


class TestRoute:
    @pytest.mark.parametrize(
        ("query", "expected"), [("", False), ("?include=disputed", True)]
    )
    async def test_include_reaches_the_subscriber(
        self,
        client: AsyncClient,
        watcher: WorldEventWatcher,
        kg_world: World,
        monkeypatch: pytest.MonkeyPatch,
        query: str,
        expected: bool,
    ) -> None:
        seen: list[bool] = []
        baseline = svc.establish_baseline

        async def record(sub: Subscriber) -> None:
            seen.append(sub.include_disputed)
            await baseline(sub)

        monkeypatch.setattr(svc, "establish_baseline", record)
        settings = get_settings().model_copy(
            update={
                "world_events_heartbeat_seconds": 10,
                "world_events_lifetime_seconds": 0.05,
            }
        )
        monkeypatch.setattr("app.routes.world_events.get_settings", lambda: settings)

        response = await client.get(
            f"/api/world/v1/legacies/{kg_world.legacy.id}/events{query}",
            headers=create_auth_headers_for_user(kg_world.member),
        )

        assert response.status_code == 200
        assert seen == [expected]

    async def test_an_unknown_include_is_rejected(
        self, client: AsyncClient, watcher: WorldEventWatcher, kg_world: World
    ) -> None:
        response = await client.get(
            f"/api/world/v1/legacies/{kg_world.legacy.id}/events?include=all",
            headers=create_auth_headers_for_user(kg_world.member),
        )
        assert response.status_code == 422
