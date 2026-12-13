"""Route call sites (chat, seed, rewrite) record their model use in the ledger.

The scope opens inside the streaming generator, so these drive the full SSE
response. See ``tests/services/test_ai_usage_call_sites.py`` for the services.
"""

from collections.abc import AsyncGenerator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIMessage
from app.models.ai_usage import AIUsageEvent
from app.models.legacy import Legacy
from app.models.story import Story
from app.models.user import User
from app.observability.metrics import AI_USAGE_WRITE_FAILURES
from app.services import ai as ai_service
from app.services.ai_usage import report_usage, wait_for_pending_usage_writes


async def _create_conversation(
    client: AsyncClient, auth_headers: dict[str, str], legacy: Legacy
) -> UUID:
    response = await client.post(
        "/api/ai/conversations",
        json={
            "persona_id": "biographer",
            "legacies": [
                {"legacy_id": str(legacy.id), "role": "primary", "position": 0}
            ],
        },
        headers=auth_headers,
    )
    return UUID(response.json()["id"])


async def _usage_rows(db: AsyncSession) -> list[AIUsageEvent]:
    await wait_for_pending_usage_writes()
    result = await db.execute(
        select(AIUsageEvent)
        .order_by(AIUsageEvent.id)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


async def _assistant_messages(db: AsyncSession, conversation_id: UUID) -> list[Any]:
    result = await db.execute(
        select(AIMessage)
        .where(
            AIMessage.conversation_id == conversation_id,
            AIMessage.role == "assistant",
        )
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


class _FakeAgent:
    """A storytelling agent whose stream reports usage like a provider adapter."""

    async def prepare_turn(self, **_: Any) -> Any:
        # Intent analysis and embeddings run here; they have their own scopes.
        report_usage("fake", "prep-model", 1, 1)
        return SimpleNamespace(chunks_count=0, graph_context_metadata=None)

    async def stream_response(self, **_: Any) -> AsyncGenerator[str, None]:
        yield "Hello "
        yield "there."
        report_usage("fake", "chat-model", 40, 17)

    async def save_assistant_message(
        self,
        db: AsyncSession,
        conversation_id: UUID,
        content: str,
        token_count: int | None = None,
    ) -> Any:
        return await ai_service.save_message(
            db=db,
            conversation_id=conversation_id,
            role="assistant",
            content=content,
            token_count=token_count,
        )


def _chat_patches() -> Any:
    registry = MagicMock()
    registry.get_storytelling_agent.return_value = _FakeAgent()
    return (
        patch("app.routes.ai.get_provider_registry", return_value=registry),
        patch("app.routes.ai._extract_context_from_conversation", AsyncMock()),
        patch("app.routes.ai.memory_service.maybe_summarize", AsyncMock()),
    )


class TestChatMessage:
    @pytest.mark.asyncio
    async def test_chat_message_records_usage_and_fills_token_count(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        test_user: User,
        test_legacy: Legacy,
    ) -> None:
        conversation_id = await _create_conversation(client, auth_headers, test_legacy)

        p1, p2, p3 = _chat_patches()
        with p1, p2, p3:
            response = await client.post(
                f"/api/ai/conversations/{conversation_id}/messages",
                json={"content": "Tell me about her."},
                headers=auth_headers,
            )

        assert response.status_code == 200
        assert '"type":"done"' in response.text
        rows = await _usage_rows(db_session)
        assert [r.operation for r in rows] == ["chat.message"]
        assert rows[0].user_id == test_user.id
        assert rows[0].legacy_id == test_legacy.id
        assert (rows[0].input_tokens, rows[0].output_tokens) == (40, 17)

        [message] = await _assistant_messages(db_session, conversation_id)
        assert message.content == "Hello there."
        assert message.token_count == 17

    @pytest.mark.asyncio
    async def test_ledger_failure_does_not_fail_the_reply(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        test_legacy: Legacy,
    ) -> None:
        conversation_id = await _create_conversation(client, auth_headers, test_legacy)

        async def broken_session() -> AsyncGenerator[AsyncSession, None]:
            raise RuntimeError("ledger database is down")
            yield  # pragma: no cover - makes this an async generator

        failures_before = AI_USAGE_WRITE_FAILURES._value.get()
        p1, p2, p3 = _chat_patches()
        with (
            p1,
            p2,
            p3,
            patch("app.services.ai_usage.get_db_for_background", broken_session),
        ):
            response = await client.post(
                f"/api/ai/conversations/{conversation_id}/messages",
                json={"content": "Tell me about her."},
                headers=auth_headers,
            )
            await wait_for_pending_usage_writes()

        assert response.status_code == 200
        assert '"type":"done"' in response.text
        assert '"type":"error"' not in response.text
        assert AI_USAGE_WRITE_FAILURES._value.get() == failures_before + 1

        [message] = await _assistant_messages(db_session, conversation_id)
        assert message.content == "Hello there."
        assert message.token_count == 17


class TestSeed:
    @pytest.mark.asyncio
    async def test_seed_records_usage_and_fills_token_count(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        test_user: User,
        test_legacy: Legacy,
        test_story: Story,
    ) -> None:
        conversation_id = await _create_conversation(client, auth_headers, test_legacy)

        async def stream_generate(**_: Any) -> AsyncGenerator[str, None]:
            yield "Welcome."
            report_usage("fake", "seed-model", 30, 9)

        llm = MagicMock()
        llm.stream_generate = stream_generate
        registry = MagicMock()
        registry.get_llm_provider.return_value = llm
        registry.get_graph_context_service.return_value = None

        with patch("app.routes.ai.get_provider_registry", return_value=registry):
            response = await client.post(
                f"/api/ai/conversations/{conversation_id}/seed",
                params={"story_id": str(test_story.id)},
                headers=auth_headers,
            )

        assert response.status_code == 200
        assert '"type":"done"' in response.text
        rows = await _usage_rows(db_session)
        assert [r.operation for r in rows] == ["chat.seed"]
        assert rows[0].user_id == test_user.id
        assert rows[0].legacy_id == test_legacy.id
        assert (rows[0].input_tokens, rows[0].output_tokens) == (30, 9)

        [message] = await _assistant_messages(db_session, conversation_id)
        assert message.token_count == 9


class TestRewrite:
    @pytest.mark.asyncio
    async def test_rewrite_records_usage(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        test_user: User,
        test_legacy: Legacy,
        test_story_public: Story,
    ) -> None:
        async def stream_generate(**_: Any) -> AsyncGenerator[str, None]:
            yield "Once upon a time."
            report_usage("fake", "rewrite-model", 120, 33)

        provider = MagicMock()
        provider.stream_generate = stream_generate
        registry = MagicMock()
        registry.get_llm_provider.return_value = provider
        registry.get_graph_context_service.return_value = None

        with patch("app.routes.rewrite.get_provider_registry", return_value=registry):
            response = await client.post(
                f"/api/stories/{test_story_public.id}/rewrite",
                json={"content": test_story_public.content},
                headers=auth_headers,
            )

        assert response.status_code == 200
        assert '"type":"done"' in response.text
        rows = await _usage_rows(db_session)
        assert [r.operation for r in rows] == ["story.rewrite"]
        assert rows[0].user_id == test_user.id
        assert rows[0].legacy_id == test_legacy.id
        assert (rows[0].input_tokens, rows[0].output_tokens) == (120, 33)
