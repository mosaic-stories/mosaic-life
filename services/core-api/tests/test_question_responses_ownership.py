"""Question responses and the member's data (question-engine 3.3).

Covers the data export, account and legacy deletion, and story and
conversation deletion, with SQLite foreign keys on (as PostgreSQL) and off
(its default): the services clear and null explicitly, and the database's
``ON DELETE`` actions are a second guarantee.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIConversation
from app.models.legacy import Legacy, LegacyMember
from app.models.question_response import QuestionResponse
from app.models.story import Story
from app.models.user import User
from app.schemas.account import DeleteAccountRequest
from app.services import ai as ai_service
from app.services import legacy as legacy_service
from app.services import settings as settings_service
from app.services import story as story_service
from app.services.questions.responses import upsert_response

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture(params=["fk_on", "fk_off"])
async def fk_mode(db_session: AsyncSession, request: Any) -> AsyncGenerator[str, None]:
    if db_session.bind.dialect.name != "sqlite" or request.param == "fk_off":
        yield request.param
        return
    await db_session.commit()
    await db_session.execute(text("PRAGMA foreign_keys=ON"))
    yield request.param
    await db_session.rollback()
    await db_session.execute(text("PRAGMA foreign_keys=OFF"))


async def _respond(
    db: AsyncSession,
    user: User,
    legacy: Legacy,
    key: str,
    response: str = "answered",
    **refs: UUID | None,
) -> None:
    await upsert_response(
        db,
        user_id=user.id,
        legacy_id=legacy.id,
        question_key=key,
        response=response,  # type: ignore[arg-type]
        now=NOW,
        **refs,
    )
    await db.commit()


async def _rows(db: AsyncSession) -> list[QuestionResponse]:
    db.expire_all()
    return list(
        (
            await db.execute(
                select(QuestionResponse).order_by(QuestionResponse.question_key)
            )
        )
        .scalars()
        .all()
    )


async def _delete_account(db: AsyncSession, user_id: UUID) -> None:
    token, _ = settings_service.create_account_deletion_token(user_id)
    await settings_service.delete_user_account(
        db,
        user_id,
        DeleteAccountRequest(confirmation_token=token, confirmation_text="DELETE"),
    )


async def _conversation(db: AsyncSession, user: User) -> AIConversation:
    conversation = AIConversation(user_id=user.id, persona_id="biographer")
    db.add(conversation)
    await db.commit()
    return conversation


class TestExport:
    async def test_export_lists_the_members_responses(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        conversation = await _conversation(db_session, test_user)
        await _respond(
            db_session,
            test_user,
            test_legacy,
            "k-answered",
            "answered",
            story_id=test_story.id,
        )
        await _respond(
            db_session,
            test_user,
            test_legacy,
            "k-put-away",
            "put_away",
            conversation_id=conversation.id,
        )
        await _respond(db_session, test_user_2, test_legacy, "k-someone-else")

        token, _ = settings_service._create_export_token(test_user.id)
        data = await settings_service.get_user_data_export(
            db_session, test_user.id, token
        )

        by_key = {row["question_key"]: row for row in data["questions"]}
        assert set(by_key) == {"k-answered", "k-put-away"}
        answered = by_key["k-answered"]
        assert answered["response"] == "answered"
        assert answered["legacy_id"] == str(test_legacy.id)
        assert answered["story_id"] == str(test_story.id)
        assert answered["conversation_id"] is None
        assert answered["created_at"] and answered["updated_at"]
        assert by_key["k-put-away"]["response"] == "put_away"
        assert by_key["k-put-away"]["conversation_id"] == str(conversation.id)
        # Question text is not stored, so it is not exported.
        assert all("text" not in row for row in data["questions"])

    async def test_export_without_responses_has_an_empty_section(
        self, db_session: AsyncSession, test_user: User
    ) -> None:
        token, _ = settings_service._create_export_token(test_user.id)
        data = await settings_service.get_user_data_export(
            db_session, test_user.id, token
        )
        assert data["questions"] == []


class TestDeletion:
    async def test_account_deletion_removes_the_members_responses(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate"
            )
        )
        await db_session.commit()
        await _respond(db_session, test_user_2, test_legacy, "leaving")
        await _respond(db_session, test_user, test_legacy, "staying")

        await _delete_account(db_session, test_user_2.id)

        assert [r.question_key for r in await _rows(db_session)] == ["staying"]

    async def test_deleting_the_creator_removes_responses_in_their_legacies(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate"
            )
        )
        await db_session.commit()
        await _respond(db_session, test_user_2, test_legacy, "member")

        await _delete_account(db_session, test_user.id)

        assert await _rows(db_session) == []

    async def test_legacy_deletion_removes_all_responses_for_it(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_user_2: User,
        test_legacy: Legacy,
        test_legacy_2: Legacy,
    ) -> None:
        db_session.add(
            LegacyMember(
                legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate"
            )
        )
        await db_session.commit()
        await _respond(db_session, test_user, test_legacy, "creator")
        await _respond(db_session, test_user_2, test_legacy, "member")
        await _respond(db_session, test_user, test_legacy_2, "other-legacy")

        await legacy_service.delete_legacy(db_session, test_user.id, test_legacy.id)

        assert [r.question_key for r in await _rows(db_session)] == ["other-legacy"]

    async def test_story_deletion_keeps_the_response_without_the_story(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        await _respond(db_session, test_user, test_legacy, "k", story_id=test_story.id)

        await story_service.delete_story(db_session, test_user.id, test_story.id)

        rows = await _rows(db_session)
        assert [(r.question_key, r.response, r.story_id) for r in rows] == [
            ("k", "answered", None)
        ]

    async def test_conversation_deletion_keeps_the_response_without_it(
        self,
        fk_mode: str,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
    ) -> None:
        conversation = await _conversation(db_session, test_user)
        await _respond(
            db_session, test_user, test_legacy, "k", conversation_id=conversation.id
        )

        await ai_service.delete_conversation(db_session, conversation.id, test_user.id)

        rows = await _rows(db_session)
        assert [(r.question_key, r.response, r.conversation_id) for r in rows] == [
            ("k", "answered", None)
        ]
