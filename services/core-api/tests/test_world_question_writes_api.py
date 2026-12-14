"""Respond and talk-it-through writes (``world-questions`` spec, question-engine 5.1, 5.2)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIConversation, AIMessage
from app.models.ai_rate_limit import AIRateLimitEvent
from app.models.associations import ConversationLegacy
from app.models.legacy import Legacy, LegacyMember
from app.models.question_response import QuestionResponse
from app.models.user import User
from app.models.world import WorldChange
from app.services import world_snapshot as ws
from tests.conftest import create_auth_headers_for_user
from tests.kg_support import World, make_story
from tests.test_media_access import _attach, _media

pytestmark = pytest.mark.asyncio


def _base(legacy_id: UUID | Legacy) -> str:
    lid = legacy_id.id if isinstance(legacy_id, Legacy) else legacy_id
    return f"/api/world/v1/legacies/{lid}/questions"


async def _questions(client: AsyncClient, user: User, legacy: Legacy) -> list[Any]:
    response = await client.get(
        f"{_base(legacy)}?limit=20", headers=create_auth_headers_for_user(user)
    )
    assert response.status_code == 200
    questions: list[Any] = response.json()["questions"]
    return questions


async def _respond(
    client: AsyncClient,
    user: User,
    legacy: Legacy | UUID,
    question_id: str,
    body: dict[str, Any],
) -> Response:
    return await client.put(
        f"{_base(legacy)}/{question_id}/response",
        json=body,
        headers=create_auth_headers_for_user(user),
    )


async def _start(
    client: AsyncClient, user: User, legacy: Legacy | UUID, question_id: str
) -> Response:
    return await client.post(
        f"{_base(legacy)}/{question_id}/conversation",
        headers=create_auth_headers_for_user(user),
    )


async def _count(db: AsyncSession, model: Any) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _admirer(db: AsyncSession, legacy: Legacy, user: User) -> None:
    db.add(LegacyMember(legacy_id=legacy.id, user_id=user.id, role="admirer"))
    await db.commit()


class TestRespondRefusals:
    async def test_requires_a_session(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await client.put(
            f"{_base(kg_world.legacy)}/abc/response", json={"response": "answered"}
        )
        assert response.status_code == 401

    async def test_admirer_is_403_and_nothing_is_recorded(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        await _admirer(db_session, kg_world.legacy, test_user_3)

        response = await _respond(
            client, test_user_3, kg_world.legacy, top, {"response": "answered"}
        )

        assert response.status_code == 403
        assert await _count(db_session, QuestionResponse) == 0

    async def test_non_member_is_403(
        self, client: AsyncClient, kg_world: World, test_user_3: User
    ) -> None:
        response = await _respond(
            client, test_user_3, kg_world.legacy, "abc", {"response": "answered"}
        )
        assert response.status_code == 403

    async def test_unknown_key_is_404_and_nothing_is_recorded(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            "not-a-question",
            {"response": "put_away"},
        )

        assert response.status_code == 404
        assert await _count(db_session, QuestionResponse) == 0

    async def test_a_key_from_another_legacy_is_404(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=kg_world.other_legacy.id,
                user_id=kg_world.member.id,
                role="advocate",
            )
        )
        await db_session.commit()
        other = (await _questions(client, kg_world.member, kg_world.other_legacy))[0][
            "id"
        ]
        response = await _respond(
            client, kg_world.member, kg_world.legacy, other, {"response": "answered"}
        )
        assert response.status_code == 404
        assert await _count(db_session, QuestionResponse) == 0

    async def test_a_hidden_key_is_404(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        ok = await _respond(
            client, kg_world.member, kg_world.legacy, top, {"response": "answered"}
        )
        assert ok.status_code == 200

        again = await _respond(
            client, kg_world.member, kg_world.legacy, top, {"response": "put_away"}
        )
        assert again.status_code == 404

    async def test_someone_elses_story_is_422(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]

        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            top,
            {"response": "answered", "story_id": str(kg_world.chicago_story.id)},
        )

        assert response.status_code == 422
        assert await _count(db_session, QuestionResponse) == 0

    async def test_a_story_from_another_legacy_is_422(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        elsewhere = await make_story(
            db_session, kg_world.member, kg_world.other_legacy, "Elsewhere"
        )
        await db_session.commit()

        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            top,
            {"response": "answered", "story_id": str(elsewhere.id)},
        )

        assert response.status_code == 422
        assert await _count(db_session, QuestionResponse) == 0

    async def test_an_unknown_story_is_422(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            top,
            {"response": "answered", "story_id": str(uuid4())},
        )
        assert response.status_code == 422

    async def test_bad_body_is_422(self, client: AsyncClient, kg_world: World) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        response = await _respond(
            client, kg_world.member, kg_world.legacy, top, {"response": "maybe"}
        )
        assert response.status_code == 422


class TestRespond:
    async def test_answer_with_own_story_hides_it_for_me_only(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]

        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            top,
            {"response": "answered", "story_id": str(kg_world.member_story.id)},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["question_id"] == top
        assert body["response"] == "answered"
        assert body["story_id"] == str(kg_world.member_story.id)
        assert body["conversation_id"] is None
        row = await db_session.get(
            QuestionResponse, (kg_world.member.id, kg_world.legacy.id, top)
        )
        assert row is not None
        assert row.story_id == kg_world.member_story.id
        mine = {
            q["id"] for q in await _questions(client, kg_world.member, kg_world.legacy)
        }
        theirs = {
            q["id"] for q in await _questions(client, kg_world.owner, kg_world.legacy)
        }
        assert top not in mine
        assert top in theirs

    async def test_put_away_hides_it(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]

        response = await _respond(
            client, kg_world.member, kg_world.legacy, top, {"response": "put_away"}
        )

        assert response.status_code == 200
        assert response.json()["response"] == "put_away"
        assert top not in {
            q["id"] for q in await _questions(client, kg_world.member, kg_world.legacy)
        }

    async def test_latest_wins_put_away_then_answered(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        await _respond(
            client, kg_world.member, kg_world.legacy, top, {"response": "put_away"}
        )
        # A put-away question is hidden, so backdate it past the 30 day lapse; it
        # is then open again and the member can answer it.
        row = await db_session.get(
            QuestionResponse, (kg_world.member.id, kg_world.legacy.id, top)
        )
        assert row is not None
        row.updated_at = datetime.now(timezone.utc) - timedelta(days=31)
        await db_session.commit()

        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            top,
            {"response": "answered", "story_id": str(kg_world.member_story.id)},
        )

        assert response.status_code == 200
        assert await _count(db_session, QuestionResponse) == 1
        await db_session.refresh(row)
        assert row.response == "answered"
        assert row.story_id == kg_world.member_story.id
        assert top not in {
            q["id"] for q in await _questions(client, kg_world.member, kg_world.legacy)
        }

    async def test_writes_no_world_change(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        head = await ws.read_head(db_session, kg_world.legacy.id)
        changes = await _count(db_session, WorldChange)

        await _respond(
            client, kg_world.member, kg_world.legacy, top, {"response": "answered"}
        )

        assert await ws.read_head(db_session, kg_world.legacy.id) == head
        assert await _count(db_session, WorldChange) == changes

    async def test_owner_may_respond(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.owner, kg_world.legacy))[0]["id"]
        response = await _respond(
            client, kg_world.owner, kg_world.legacy, top, {"response": "put_away"}
        )
        assert response.status_code == 200

    async def test_counter_and_log(self, client: AsyncClient, kg_world: World) -> None:
        from app.observability.metrics import WORLD_QUESTION_RESPONSES

        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        before = WORLD_QUESTION_RESPONSES.labels(response="put_away")._value.get()

        await _respond(
            client, kg_world.member, kg_world.legacy, top, {"response": "put_away"}
        )

        after = WORLD_QUESTION_RESPONSES.labels(response="put_away")._value.get()
        assert after == before + 1


class TestRespondPhotoQuestion:
    """A photo question closes when its photo is attached, so the editor's
    reply, sent after the attach, still has to be recorded (photo-intake 14.5)."""

    async def _photo_question(
        self, client: AsyncClient, db: AsyncSession, kg_world: World
    ) -> tuple[Any, Any]:
        photo = await _media(db, kg_world.owner, galleries=(kg_world.legacy,))
        await db.commit()
        photo_questions = [
            q
            for q in await _questions(client, kg_world.member, kg_world.legacy)
            if (q.get("gap") or {}).get("media_id") == str(photo.id)
        ]
        assert len(photo_questions) == 1
        return photo, photo_questions[0]["id"]

    async def test_reply_after_the_attach_is_recorded(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        photo, key = await self._photo_question(client, db_session, kg_world)
        await _attach(
            db_session, kg_world.member_story, photo, added_by=kg_world.member
        )
        await db_session.commit()
        assert key not in {
            q["id"] for q in await _questions(client, kg_world.member, kg_world.legacy)
        }

        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            key,
            {"response": "answered", "story_id": str(kg_world.member_story.id)},
        )

        assert response.status_code == 200
        row = await db_session.get(
            QuestionResponse, (kg_world.member.id, kg_world.legacy.id, key)
        )
        assert row is not None
        assert row.response == "answered"
        assert row.story_id == kg_world.member_story.id

    async def test_a_photo_not_on_that_story_is_404(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        photo, key = await self._photo_question(client, db_session, kg_world)
        # The photo is on another of the member's stories, not on the one named.
        second = await make_story(
            db_session, kg_world.member, kg_world.legacy, title="Second"
        )
        await _attach(db_session, second, photo, added_by=kg_world.member)
        await db_session.commit()

        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            key,
            {"response": "answered", "story_id": str(kg_world.member_story.id)},
        )

        assert response.status_code == 404
        assert await _count(db_session, QuestionResponse) == 0

    async def test_someone_elses_story_is_404(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        photo, key = await self._photo_question(client, db_session, kg_world)
        await _attach(
            db_session, kg_world.chicago_story, photo, added_by=kg_world.owner
        )
        await db_session.commit()

        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            key,
            {"response": "answered", "story_id": str(kg_world.chicago_story.id)},
        )

        assert response.status_code == 404
        assert await _count(db_session, QuestionResponse) == 0

    async def test_put_away_after_the_attach_is_404(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        photo, key = await self._photo_question(client, db_session, kg_world)
        await _attach(
            db_session, kg_world.member_story, photo, added_by=kg_world.member
        )
        await db_session.commit()

        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            key,
            {"response": "put_away", "story_id": str(kg_world.member_story.id)},
        )

        assert response.status_code == 404

    async def test_a_made_up_key_with_an_attached_story_is_404(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        photo, _key = await self._photo_question(client, db_session, kg_world)
        await _attach(
            db_session, kg_world.member_story, photo, added_by=kg_world.member
        )
        await db_session.commit()

        response = await _respond(
            client,
            kg_world.member,
            kg_world.legacy,
            "q_" + "a" * 20,
            {"response": "answered", "story_id": str(kg_world.member_story.id)},
        )

        assert response.status_code == 404


class TestStartConversation:
    async def test_requires_a_session(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        response = await client.post(f"{_base(kg_world.legacy)}/abc/conversation")
        assert response.status_code == 401

    async def test_admirer_is_403_and_nothing_is_created(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
        test_user_3: User,
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        await _admirer(db_session, kg_world.legacy, test_user_3)

        response = await _start(client, test_user_3, kg_world.legacy, top)

        assert response.status_code == 403
        assert await _count(db_session, AIConversation) == 0
        assert await _count(db_session, QuestionResponse) == 0

    async def test_closed_question_creates_no_conversation(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        await _respond(
            client, kg_world.member, kg_world.legacy, top, {"response": "answered"}
        )

        closed = await _start(client, kg_world.member, kg_world.legacy, top)
        unknown = await _start(client, kg_world.member, kg_world.legacy, "nope")

        assert closed.status_code == 404
        assert unknown.status_code == 404
        assert await _count(db_session, AIConversation) == 0
        assert await _count(db_session, AIMessage) == 0
        assert await _count(db_session, ConversationLegacy) == 0

    async def test_creates_the_conversation_and_records_answered(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        questions = await _questions(client, kg_world.member, kg_world.legacy)
        top = questions[0]

        response = await _start(client, kg_world.member, kg_world.legacy, top["id"])

        assert response.status_code == 200
        conversation_id = UUID(response.json()["conversation_id"])
        conversation = await db_session.get(AIConversation, conversation_id)
        assert conversation is not None
        assert conversation.user_id == kg_world.member.id
        assert conversation.persona_id == "biographer"
        link = (
            await db_session.execute(
                select(ConversationLegacy).where(
                    ConversationLegacy.conversation_id == conversation_id
                )
            )
        ).scalar_one()
        assert link.legacy_id == kg_world.legacy.id
        assert link.role == "primary"
        messages = (
            (
                await db_session.execute(
                    select(AIMessage).where(
                        AIMessage.conversation_id == conversation_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert [(m.role, m.content) for m in messages] == [("user", top["text"])]
        row = await db_session.get(
            QuestionResponse,
            (kg_world.member.id, kg_world.legacy.id, top["id"]),
        )
        assert row is not None
        assert row.response == "answered"
        assert row.conversation_id == conversation_id
        assert top["id"] not in {
            q["id"] for q in await _questions(client, kg_world.member, kg_world.legacy)
        }

    async def test_other_members_still_get_the_question(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        await _start(client, kg_world.member, kg_world.legacy, top)
        assert top in {
            q["id"] for q in await _questions(client, kg_world.owner, kg_world.legacy)
        }

    async def test_writes_no_world_change(
        self, client: AsyncClient, db_session: AsyncSession, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]["id"]
        head = await ws.read_head(db_session, kg_world.legacy.id)
        changes = await _count(db_session, WorldChange)

        await _start(client, kg_world.member, kg_world.legacy, top)

        assert await ws.read_head(db_session, kg_world.legacy.id) == head
        assert await _count(db_session, WorldChange) == changes


class _FakeLLM:
    def __init__(self) -> None:
        self.calls = 0

    async def stream_generate(self, **_: Any) -> AsyncIterator[str]:
        self.calls += 1
        for chunk in ("What a ", "lovely memory."):
            yield chunk


class TestSeedQuestionMode:
    async def test_streams_an_opening_under_the_chat_message_bucket(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        kg_world: World,
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]
        started = await _start(client, kg_world.member, kg_world.legacy, top["id"])
        conversation_id = UUID(started.json()["conversation_id"])
        llm = _FakeLLM()
        registry = MagicMock()
        registry.get_llm_provider.return_value = llm

        with patch("app.routes.ai.get_provider_registry", return_value=registry):
            response = await client.post(
                f"/api/ai/conversations/{conversation_id}/seed",
                params={"seed_mode": "question"},
                headers={
                    **create_auth_headers_for_user(kg_world.member),
                    "Accept": "text/event-stream",
                },
            )

        assert response.status_code == 200
        assert "What a " in response.text
        assert "lovely memory." in response.text
        assert llm.calls == 1
        events = (
            (
                await db_session.execute(
                    select(AIRateLimitEvent).where(
                        AIRateLimitEvent.user_id == kg_world.member.id,
                        AIRateLimitEvent.bucket == "chat_message",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 1
        saved = (
            (
                await db_session.execute(
                    select(AIMessage)
                    .where(AIMessage.conversation_id == conversation_id)
                    .order_by(AIMessage.created_at.asc(), AIMessage.id.asc())
                )
            )
            .scalars()
            .all()
        )
        assert {(m.role, m.content) for m in saved} == {
            ("user", top["text"]),
            ("assistant", "What a lovely memory."),
        }

    async def test_a_second_seed_is_204(
        self, client: AsyncClient, kg_world: World
    ) -> None:
        top = (await _questions(client, kg_world.member, kg_world.legacy))[0]
        started = await _start(client, kg_world.member, kg_world.legacy, top["id"])
        conversation_id = started.json()["conversation_id"]
        registry = MagicMock()
        registry.get_llm_provider.return_value = _FakeLLM()
        headers = {
            **create_auth_headers_for_user(kg_world.member),
            "Accept": "text/event-stream",
        }

        with patch("app.routes.ai.get_provider_registry", return_value=registry):
            first = await client.post(
                f"/api/ai/conversations/{conversation_id}/seed",
                params={"seed_mode": "question"},
                headers=headers,
            )
            second = await client.post(
                f"/api/ai/conversations/{conversation_id}/seed",
                params={"seed_mode": "question"},
                headers=headers,
            )

        assert first.status_code == 200
        assert second.status_code == 204
