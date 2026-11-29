"""Conditional requests and cursors (world-api-foundation, task group 8)."""

from __future__ import annotations

import logging
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import get_settings
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.user import User
from app.models.world import WorldHead
from app.observability.metrics import WORLD_SNAPSHOT_DURATION
from app.services import knowledge as k
from app.services import world_cursor as wc
from app.services import world_snapshot as ws
from app.services.knowledge import EntityMention, StoryKnowledge
from app.services.knowledge_read import KnowledgeAccess
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World, find_claim, make_story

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


def _access(user: User, legacy: Legacy, role: str = "advocate") -> KnowledgeAccess:
    return KnowledgeAccess(
        user_id=user.id,
        legacy_id=legacy.id,
        role=role,
        can_review=role in ("advocate", "admin", "creator"),
    )


async def _personal_story_with_new_person(
    db: AsyncSession, author: User, legacy: Legacy, name: str = "Uncle Bob"
) -> Story:
    story = await make_story(db, author, legacy, "Only for me", "personal")
    await k.replace_story_knowledge(
        db,
        story_id=story.id,
        legacy_id=legacy.id,
        knowledge=StoryKnowledge(
            entities=[EntityMention("person", name, role="about", confidence=0.9)],
            model_id="test-model",
        ),
    )
    return story


class TestEtag:
    async def test_response_carries_a_weak_etag_and_private_no_cache(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await _get(client, kg_world.member, kg_world.legacy)
        assert response.status_code == 200
        etag = response.headers["etag"]
        assert etag.startswith('W/"') and etag.endswith('"')
        assert response.headers["cache-control"] == "private, no-cache"

    async def test_unchanged_view_returns_the_same_tag(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        first = await _get(client, kg_world.member, kg_world.legacy)
        second = await _get(client, kg_world.member, kg_world.legacy)
        assert first.headers["etag"] == second.headers["etag"]
        # The cursor differs per response; the tag does not depend on it.
        assert first.json()["cursor"] != second.json()["cursor"]

    async def test_tag_depends_on_the_effective_include_setting(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        plain = await _get(client, kg_world.member, kg_world.legacy)
        disputed = await _get(
            client, kg_world.member, kg_world.legacy, "?include=disputed"
        )
        assert plain.headers["etag"] != disputed.headers["etag"]

    async def test_non_reviewer_include_is_ignored_so_tags_match(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        from app.models.legacy import LegacyMember

        db_session.add(
            LegacyMember(
                legacy_id=kg_world.legacy.id, user_id=test_user_3.id, role="admirer"
            )
        )
        await db_session.commit()
        plain = await _get(client, test_user_3, kg_world.legacy)
        asked = await _get(client, test_user_3, kg_world.legacy, "?include=disputed")
        assert plain.headers["etag"] == asked.headers["etag"]

    async def test_digest_helpers(self) -> None:
        assert ws.etag_for("abc") == 'W/"abc"'
        assert ws.etag_matches('W/"abc"', "abc")
        assert ws.etag_matches('"abc"', "abc")
        assert ws.etag_matches('W/"zzz", W/"abc"', "abc")
        assert ws.etag_matches("*", "abc")
        assert not ws.etag_matches('W/"abd"', "abc")
        assert not ws.etag_matches(None, "abc")


class TestNotModified:
    async def test_unchanged_view_answers_304_without_a_body(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        first = await _get(client, kg_world.member, kg_world.legacy)
        before = WORLD_SNAPSHOT_DURATION.labels(mode="not_modified")
        count = before._sum.get()  # type: ignore[attr-defined]
        second = await _get(
            client, kg_world.member, kg_world.legacy, etag=first.headers["etag"]
        )
        assert second.status_code == 304
        assert second.content == b""
        assert second.headers["etag"] == first.headers["etag"]
        assert second.headers["cache-control"] == "private, no-cache"
        assert before._sum.get() > count  # type: ignore[attr-defined]

    async def test_not_modified_is_logged_with_its_mode(
        self,
        client: AsyncClient,
        kg_world: World,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        first = await _get(client, kg_world.member, kg_world.legacy)
        with caplog.at_level(logging.INFO, logger="app.services.world_snapshot"):
            await _get(
                client, kg_world.member, kg_world.legacy, etag=first.headers["etag"]
            )
        (record,) = [
            r for r in caplog.records if r.getMessage() == "world.snapshot.served"
        ]
        assert record.mode == "not_modified"  # type: ignore[attr-defined]

    async def test_visible_change_answers_200_with_a_new_tag(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        first = await _get(client, kg_world.member, kg_world.legacy)
        family = await find_claim(db_session, "family_of", "Aunt Rose")
        await k.confirm_claim(db_session, family.id, kg_world.owner.id)

        second = await _get(
            client, kg_world.member, kg_world.legacy, etag=first.headers["etag"]
        )
        assert second.status_code == 200
        assert second.headers["etag"] != first.headers["etag"]
        confirmed = next(
            c for c in second.json()["claims"] if c["id"] == str(family.id)
        )
        assert confirmed["status"] == "confirmed"

    async def test_other_users_tag_does_not_match(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        owners = await _get(client, kg_world.owner, kg_world.legacy)
        members = await _get(
            client, kg_world.member, kg_world.legacy, etag=owners.headers["etag"]
        )
        assert members.status_code == 200


class TestHiddenChange:
    async def test_personal_story_by_another_member_answers_304(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        first = await _get(client, kg_world.member, kg_world.legacy)
        head_before = await ws.read_head(db_session, kg_world.legacy.id)

        await _personal_story_with_new_person(
            db_session, kg_world.owner, kg_world.legacy
        )
        # The write is in the log (so something did happen)...
        assert await ws.read_head(db_session, kg_world.legacy.id) > head_before
        # ...but the member cannot tell.
        second = await _get(
            client, kg_world.member, kg_world.legacy, etag=first.headers["etag"]
        )
        assert second.status_code == 304
        assert second.headers["etag"] == first.headers["etag"]


class TestCursor:
    async def test_round_trip(self, db_session: AsyncSession, kg_world: World) -> None:
        access = _access(kg_world.member, kg_world.legacy)
        token = ws.issue_cursor(access, include_disputed=True, version=7)
        cursor = wc.decode_cursor(
            token, legacy_id=access.legacy_id, user_id=access.user_id
        )
        assert cursor == wc.WorldCursor(access.legacy_id, access.user_id, 7, True)

    async def test_snapshot_cursor_carries_the_head_version(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        head = await ws.read_head(db_session, kg_world.legacy.id)
        assert head > 0
        body = (await _get(client, kg_world.member, kg_world.legacy)).json()
        cursor = wc.decode_cursor(
            body["cursor"], legacy_id=kg_world.legacy.id, user_id=kg_world.member.id
        )
        assert cursor is not None and cursor.version == head

    async def test_legacy_without_a_head_row_issues_version_zero(
        self, db_session: AsyncSession, test_user: User, test_legacy: Legacy
    ) -> None:
        head_row = (
            await db_session.execute(
                select(WorldHead).where(WorldHead.legacy_id == test_legacy.id)
            )
        ).scalar_one_or_none()
        assert head_row is None
        assert await ws.read_head(db_session, test_legacy.id) == 0

    async def test_tampered_cursor_is_unusable(self, kg_world: World) -> None:
        access = _access(kg_world.member, kg_world.legacy)
        token = ws.issue_cursor(access, include_disputed=False, version=3)
        mid = len(token) // 2
        flipped = token[:mid] + ("A" if token[mid] != "A" else "B") + token[mid + 1 :]
        for bad in (flipped, token[:-8], "", "garbage", "unissued", "é"):
            assert (
                wc.decode_cursor(
                    bad, legacy_id=access.legacy_id, user_id=access.user_id
                )
                is None
            )

    async def test_another_users_cursor_is_unusable(self, kg_world: World) -> None:
        mine = _access(kg_world.member, kg_world.legacy)
        token = ws.issue_cursor(mine, include_disputed=False, version=3)
        assert (
            wc.decode_cursor(token, legacy_id=mine.legacy_id, user_id=kg_world.owner.id)
            is None
        )

    async def test_another_legacys_cursor_is_unusable(self, kg_world: World) -> None:
        mine = _access(kg_world.member, kg_world.legacy)
        token = ws.issue_cursor(mine, include_disputed=False, version=3)
        assert (
            wc.decode_cursor(
                token, legacy_id=kg_world.other_legacy.id, user_id=mine.user_id
            )
            is None
        )

    async def test_cursor_from_another_secret_is_unusable(
        self, kg_world: World
    ) -> None:
        access = _access(kg_world.member, kg_world.legacy)
        foreign = Fernet(Fernet.generate_key()).encrypt(b"{}").decode()
        assert (
            wc.decode_cursor(
                foreign, legacy_id=access.legacy_id, user_id=access.user_id
            )
            is None
        )
        # A valid cursor stops working when the session secret rotates.
        token = ws.issue_cursor(access, include_disputed=False, version=1)
        settings = get_settings()
        original = settings.session_secret_key
        try:
            settings.session_secret_key = "rotated-" + uuid4().hex
            assert (
                wc.decode_cursor(
                    token, legacy_id=access.legacy_id, user_id=access.user_id
                )
                is None
            )
        finally:
            settings.session_secret_key = original

    async def test_cursor_length_does_not_reveal_the_counter(
        self, kg_world: World
    ) -> None:
        access = _access(kg_world.member, kg_world.legacy)
        lengths = {
            len(ws.issue_cursor(access, include_disputed=False, version=v))
            for v in (0, 9, 10, 12345, 10**9)
        }
        assert len(lengths) == 1

    async def test_payload_is_not_readable(self, kg_world: World) -> None:
        access = _access(kg_world.member, kg_world.legacy)
        token = ws.issue_cursor(access, include_disputed=False, version=424242)
        assert str(access.legacy_id) not in token
        assert "424242" not in token
