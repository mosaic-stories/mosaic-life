"""Incremental sync and its fallbacks (world-api-foundation, task group 9)."""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.legacy import Legacy, LegacyMember
from app.models.story import Story
from app.models.user import User
from app.models.world import WorldChange
from app.observability.metrics import WORLD_SNAPSHOT_DURATION
from app.schemas.associations import LegacyAssociationCreate
from app.schemas.story import StoryCreate
from app.services import knowledge as k
from app.services import member as member_service
from app.services import story as story_service
from app.services import world_cursor as wc
from app.services import world_snapshot as ws
from app.services.knowledge import EntityMention, StoryKnowledge
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World, find_claim, make_story
from tests.world_client import ClientState, unresolved_references, view_of

pytestmark = pytest.mark.asyncio


def _url(legacy: Legacy, query: str = "") -> str:
    return f"/api/world/v1/legacies/{legacy.id}/world{query}"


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
    return await client.get(_url(legacy, query), headers=headers)


async def _full(client: AsyncClient, user: User, legacy: Legacy) -> dict[str, Any]:
    response = await _get(client, user, legacy)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert body["mode"] == "full"
    return body


async def _sync(
    client: AsyncClient, user: User, legacy: Legacy, cursor: str, extra: str = ""
) -> dict[str, Any]:
    response = await _get(client, user, legacy, f"?since={cursor}{extra}")
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def _ids(body: dict[str, Any], name: str) -> set[str]:
    return {item["id"] for item in body[name]}


def _present(body: dict[str, Any]) -> dict[str, set[str]]:
    return {name: set(ids) for name, ids in body["present"].items()}


def _full_ids(body: dict[str, Any]) -> dict[str, set[str]]:
    return {
        name: _ids(body, name)
        for name in ("nodes", "claims", "stories", "media", "people", "users")
    }


def _empty_delta(body: dict[str, Any]) -> bool:
    return body["mode"] == "delta" and not any(
        body[name]
        for name in ("nodes", "claims", "stories", "media", "people", "users")
    )


async def _publish_story_naming(
    db: AsyncSession, author: User, legacy: Legacy, title: str, *names: str
) -> Story:
    created = await story_service.create_story(
        db,
        author.id,
        StoryCreate(
            title=title,
            content="Body",
            visibility="private",
            legacies=[LegacyAssociationCreate(legacy_id=legacy.id, role="primary")],
        ),
    )
    await k.replace_story_knowledge(
        db,
        story_id=created.id,
        legacy_id=legacy.id,
        knowledge=StoryKnowledge(
            entities=[
                EntityMention("person", n, role="about", confidence=0.9) for n in names
            ],
            model_id="test-model",
        ),
    )
    story = await db.get(Story, created.id)
    assert story is not None
    return story


class TestDelta:
    async def test_story_added(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        before = await _full(client, kg_world.member, kg_world.legacy)
        story = await _publish_story_naming(
            db_session, kg_world.owner, kg_world.legacy, "Uncle Bob's boat", "Uncle Bob"
        )

        delta = await _sync(client, kg_world.member, kg_world.legacy, before["cursor"])
        assert delta["mode"] == "delta"
        assert delta["cursor"] != before["cursor"]
        assert _ids(delta, "stories") == {str(story.id)}
        assert [n["name"] for n in delta["nodes"]] == ["Uncle Bob"]
        (claim,) = delta["claims"]
        assert claim["evidence"] == [{"story_id": str(story.id), "role": "about"}]
        # The author is sent too, so the story resolves on its own.
        assert str(kg_world.owner.id) in _ids(delta, "users")
        # Nothing unchanged except what the new items refer to.
        assert _ids(delta, "claims") == {claim["id"]}
        assert _ids(delta, "nodes") == {n["id"] for n in delta["nodes"]}
        assert _present(delta)["stories"] == _ids(before, "stories") | {str(story.id)}
        assert _present(delta)["claims"] == _ids(before, "claims") | {claim["id"]}

        state = ClientState()
        state.apply(before)
        state.apply(delta)
        assert state.missing == [] and unresolved_references(state) == []
        assert state.collections() == view_of(
            await _full(client, kg_world.member, kg_world.legacy)
        )

    async def test_story_deleted(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        before = await _full(client, kg_world.member, kg_world.legacy)
        chicago = str(kg_world.chicago_story.id)
        assert chicago in _ids(before, "stories")
        await story_service.delete_story(
            db_session, kg_world.owner.id, kg_world.chicago_story.id
        )

        delta = await _sync(client, kg_world.member, kg_world.legacy, before["cursor"])
        assert delta["mode"] == "delta"
        assert chicago not in _present(delta)["stories"]
        # Claims evidenced only by that story left the visible identifiers.
        gone = _ids(before, "claims") - _present(delta)["claims"]
        assert gone
        # A claim that kept other evidence is re-sent without the deleted story.
        survivor = next(c for c in delta["claims"] if c["predicate"] == "family_of")
        assert {e["story_id"] for e in survivor["evidence"]} == {
            str(kg_world.springfield_story.id)
        }
        assert chicago not in _ids(delta, "stories")

        state = ClientState()
        state.apply(before)
        state.apply(delta)
        assert state.collections() == view_of(
            await _full(client, kg_world.member, kg_world.legacy)
        )

    async def test_nothing_changed(self, client: AsyncClient, kg_world: World) -> None:
        before = await _full(client, kg_world.member, kg_world.legacy)
        delta = await _sync(client, kg_world.member, kg_world.legacy, before["cursor"])
        assert _empty_delta(delta)
        assert _present(delta) == _full_ids(before)
        assert delta["legacy"] == before["legacy"]
        assert delta["viewer"] == before["viewer"]

    async def test_review_mark_then_sync(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        before = await _full(client, kg_world.member, kg_world.legacy)
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.confirm_claim(db_session, family.id, kg_world.owner.id)

        delta = await _sync(client, kg_world.member, kg_world.legacy, before["cursor"])
        (claim,) = [c for c in delta["claims"] if c["id"] == str(family.id)]
        assert claim["status"] == "confirmed"
        assert str(kg_world.owner.id) in _ids(delta, "users")

    async def test_delta_is_recorded_in_telemetry(
        self,
        client: AsyncClient,
        kg_world: World,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        before = await _full(client, kg_world.member, kg_world.legacy)
        metric = WORLD_SNAPSHOT_DURATION.labels(mode="delta")
        count = metric._sum.get()  # type: ignore[attr-defined]
        with caplog.at_level(logging.INFO, logger="app.services.world_snapshot"):
            await _sync(client, kg_world.member, kg_world.legacy, before["cursor"])
        assert metric._sum.get() > count  # type: ignore[attr-defined]
        (record,) = [
            r for r in caplog.records if r.getMessage() == "world.snapshot.served"
        ]
        assert record.mode == "delta"  # type: ignore[attr-defined]

    async def test_delta_carries_the_etag_of_the_full_view(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        first = await _get(client, kg_world.member, kg_world.legacy)
        cursor = first.json()["cursor"]
        delta = await _get(client, kg_world.member, kg_world.legacy, f"?since={cursor}")
        assert delta.json()["mode"] == "delta"
        assert delta.headers["etag"] == first.headers["etag"]

    async def test_if_none_match_wins_over_since(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        first = await _get(client, kg_world.member, kg_world.legacy)
        cursor = first.json()["cursor"]
        same = await _get(
            client,
            kg_world.member,
            kg_world.legacy,
            f"?since={cursor}",
            etag=first.headers["etag"],
        )
        assert same.status_code == 304 and same.content == b""

        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.confirm_claim(db_session, family.id, kg_world.owner.id)
        changed = await _get(
            client,
            kg_world.member,
            kg_world.legacy,
            f"?since={cursor}",
            etag=first.headers["etag"],
        )
        assert changed.status_code == 200
        assert changed.json()["mode"] == "delta"
        assert changed.headers["etag"] != first.headers["etag"]


class TestEntityLeavesAndReturns:
    async def test_identity_claim_dispute_and_withdrawal_reach_sync(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        """Disputing an entity hides all its claims; un-disputing brings them back.

        Only the identity claim's marks change, so the other claims of the
        entity must be noted too (found by the equivalence test, seed 33).
        """
        full = await _full(client, kg_world.member, kg_world.legacy)
        state = ClientState()
        state.apply(full)
        identity = await find_claim(db_session, "is_a", "Aunt Rose")

        for vote in (k.VOTE_DISPUTE, k.VOTE_WITHDRAW):
            await k.set_claim_vote(
                db_session,
                claim_id=identity.id,
                user_id=kg_world.owner.id,
                vote=vote,
            )
            state.apply(
                await _sync(
                    client, kg_world.member, kg_world.legacy, state.cursor or ""
                )
            )
            assert state.missing == [] and unresolved_references(state) == []
            assert state.collections() == view_of(
                await _full(client, kg_world.member, kg_world.legacy)
            )
        assert state.collections() == view_of(full)


class TestFallbackToFull:
    async def _assert_full(
        self, body: dict[str, Any], expected: dict[str, Any]
    ) -> None:
        assert body["mode"] == "full"
        assert body["present"] is None
        assert view_of(body) == view_of(expected)

    async def test_unreadable_cursor(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        expected = await _full(client, kg_world.member, kg_world.legacy)
        for bad in ("garbage", "unissued", "gAAAAAB-not-a-token"):
            body = await _sync(client, kg_world.member, kg_world.legacy, bad)
            await self._assert_full(body, expected)

    async def test_cursor_of_another_user(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        owners = await _full(client, kg_world.owner, kg_world.legacy)
        expected = await _full(client, kg_world.member, kg_world.legacy)
        body = await _sync(client, kg_world.member, kg_world.legacy, owners["cursor"])
        await self._assert_full(body, expected)

    async def test_cursor_of_another_legacy(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        other = wc.encode_cursor(
            legacy_id=kg_world.other_legacy.id,
            user_id=kg_world.member.id,
            version=1,
            include_disputed=False,
        )
        expected = await _full(client, kg_world.member, kg_world.legacy)
        body = await _sync(client, kg_world.member, kg_world.legacy, other)
        await self._assert_full(body, expected)

    async def test_cursor_issued_with_a_different_include(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        plain = await _full(client, kg_world.member, kg_world.legacy)
        disputed = (
            await _get(client, kg_world.member, kg_world.legacy, "?include=disputed")
        ).json()
        expected = disputed
        body = await _sync(
            client,
            kg_world.member,
            kg_world.legacy,
            plain["cursor"],
            "&include=disputed",
        )
        await self._assert_full(body, expected)
        # The matching include is honored as a delta.
        again = await _sync(
            client,
            kg_world.member,
            kg_world.legacy,
            body["cursor"],
            "&include=disputed",
        )
        assert _empty_delta(again)

    async def test_cursor_older_than_the_log(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        legacy_id = kg_world.legacy.id
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        for vote in ("confirm", "withdraw", "dispute", "withdraw"):
            await k.set_claim_vote(
                db_session,
                claim_id=family.id,
                user_id=kg_world.owner.id,
                vote=vote,
            )
        head = await ws.read_head(db_session, legacy_id)
        assert head >= 6
        old = wc.encode_cursor(
            legacy_id=legacy_id,
            user_id=kg_world.member.id,
            version=1,
            include_disputed=False,
        )
        # Prune the log below version 5 (nothing prunes it yet; simulate it).
        await db_session.execute(
            delete(WorldChange).where(
                WorldChange.legacy_id == legacy_id, WorldChange.version < 5
            )
        )
        await db_session.commit()
        expected = await _full(client, kg_world.member, kg_world.legacy)

        body = await _sync(client, kg_world.member, kg_world.legacy, old)
        await self._assert_full(body, expected)

        # A cursor just before the oldest retained version has lost nothing.
        edge = wc.encode_cursor(
            legacy_id=legacy_id,
            user_id=kg_world.member.id,
            version=4,
            include_disputed=False,
        )
        body = await _sync(client, kg_world.member, kg_world.legacy, edge)
        assert body["mode"] == "delta"

    async def test_cursor_ahead_of_the_log(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        head = await ws.read_head(db_session, kg_world.legacy.id)
        ahead = wc.encode_cursor(
            legacy_id=kg_world.legacy.id,
            user_id=kg_world.member.id,
            version=head + 100,
            include_disputed=False,
        )
        expected = await _full(client, kg_world.member, kg_world.legacy)
        body = await _sync(client, kg_world.member, kg_world.legacy, ahead)
        await self._assert_full(body, expected)

    async def test_role_changed_since_the_cursor(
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
        assert before["viewer"]["role"] == "admirer"
        assert {c["status"] for c in before["claims"]} <= {"confirmed"}

        await member_service.change_member_role(
            db_session,
            kg_world.legacy.id,
            test_user_3.id,
            "advocate",
            kg_world.owner.id,
        )
        body = await _sync(client, test_user_3, kg_world.legacy, before["cursor"])
        assert body["mode"] == "full"
        assert body["viewer"] == {"role": "advocate", "can_review": True}
        assert "proposed" in {c["status"] for c in body["claims"]}
        assert view_of(body) == view_of(
            await _full(client, test_user_3, kg_world.legacy)
        )

        # The new cursor works again.
        again = await _sync(client, test_user_3, kg_world.legacy, body["cursor"])
        assert _empty_delta(again)

    async def test_another_members_role_change_does_not_force_full(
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
        before = await _full(client, kg_world.member, kg_world.legacy)
        await member_service.change_member_role(
            db_session,
            kg_world.legacy.id,
            test_user_3.id,
            "advocate",
            kg_world.owner.id,
        )
        body = await _sync(client, kg_world.member, kg_world.legacy, before["cursor"])
        assert _empty_delta(body)


class TestHiddenChanges:
    async def test_hidden_change_leaves_sync_empty_and_present_unchanged(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        before = await _full(client, kg_world.member, kg_world.legacy)
        head = await ws.read_head(db_session, kg_world.legacy.id)

        story = await make_story(
            db_session, kg_world.owner, kg_world.legacy, "Mine alone", "personal"
        )
        await k.replace_story_knowledge(
            db_session,
            story_id=story.id,
            legacy_id=kg_world.legacy.id,
            knowledge=StoryKnowledge(
                entities=[EntityMention("person", "Cousin Vera", role="about")],
                model_id="test-model",
            ),
        )
        assert await ws.read_head(db_session, kg_world.legacy.id) > head

        delta = await _sync(client, kg_world.member, kg_world.legacy, before["cursor"])
        assert _empty_delta(delta)
        assert _present(delta) == _full_ids(before)
        # Nothing about it in the response, whatever it holds.
        assert "Vera" not in json.dumps(delta)
