"""Tests for the retained story evolution session API."""

import uuid
from unittest.mock import AsyncMock, patch
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.story import Story
from app.models.story_evolution import StoryEvolutionSession
from app.models.user import User
from tests.conftest import create_auth_headers_for_user


class TestCreateEvolutionSession:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("trigger", ["chat", "context", "rewrite", "manual_save"])
    async def test_session_creation_never_generates_chat_opening(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        test_story: Story,
        trigger: str,
    ) -> None:
        with patch(
            "app.services.story_evolution.generate_opening_message",
            new_callable=AsyncMock,
        ) as opening:
            response = await client.post(
                f"/api/stories/{test_story.id}/evolution",
                json={"persona_id": "biographer", "trigger": trigger},
                headers=auth_headers,
            )
        assert response.status_code == 201
        opening.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_start_session_success(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        test_story: Story,
    ) -> None:
        response = await client.post(
            f"/api/stories/{test_story.id}/evolution",
            json={"persona_id": "biographer"},
            headers=auth_headers,
        )

        assert response.status_code == 201
        assert response.json()["phase"] == "elicitation"
        assert response.json()["conversation_id"] is not None

    @pytest.mark.asyncio
    async def test_start_session_requires_auth(
        self,
        client: AsyncClient,
        test_story: Story,
    ) -> None:
        response = await client.post(
            f"/api/stories/{test_story.id}/evolution",
            json={"persona_id": "biographer"},
        )
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_non_author_cannot_start_session(
        self,
        client: AsyncClient,
        test_story: Story,
        test_user_2: User,
    ) -> None:
        headers = create_auth_headers_for_user(test_user_2)
        response = await client.post(
            f"/api/stories/{test_story.id}/evolution",
            json={"persona_id": "biographer"},
            headers=headers,
        )
        assert response.status_code == 403


class TestRetainedEvolutionRoutes:
    @pytest.mark.asyncio
    async def test_get_active_session(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        test_story: Story,
    ) -> None:
        create_response = await client.post(
            f"/api/stories/{test_story.id}/evolution",
            json={"persona_id": "biographer"},
            headers=auth_headers,
        )
        assert create_response.status_code == 201

        response = await client.get(
            f"/api/stories/{test_story.id}/evolution/active",
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["phase"] == "elicitation"

    @pytest.mark.asyncio
    async def test_get_active_session_normalizes_legacy_review_phase(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        test_story: Story,
    ) -> None:
        create_response = await client.post(
            f"/api/stories/{test_story.id}/evolution",
            json={"persona_id": "biographer"},
            headers=auth_headers,
        )
        assert create_response.status_code == 201

        session_id = uuid.UUID(create_response.json()["id"])
        result = await db_session.execute(
            select(StoryEvolutionSession).where(StoryEvolutionSession.id == session_id)
        )
        session = result.scalar_one()
        session.phase = "review"
        await db_session.commit()

        response = await client.get(
            f"/api/stories/{test_story.id}/evolution/active",
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["phase"] == "elicitation"

    @pytest.mark.asyncio
    async def test_legacy_phase_route_is_not_exposed(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        test_story: Story,
    ) -> None:
        create_response = await client.post(
            f"/api/stories/{test_story.id}/evolution",
            json={"persona_id": "biographer"},
            headers=auth_headers,
        )
        session_id = create_response.json()["id"]

        response = await client.patch(
            f"/api/stories/{test_story.id}/evolution/{session_id}/phase",
            json={"phase": "summary"},
            headers=auth_headers,
        )
        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_save_manual_draft(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        test_story: Story,
    ) -> None:
        create_response = await client.post(
            f"/api/stories/{test_story.id}/evolution",
            json={"persona_id": "biographer"},
            headers=auth_headers,
        )
        assert create_response.status_code == 201

        response = await client.post(
            f"/api/stories/{test_story.id}/evolution/save-draft",
            json={"title": "Saved title", "content": "Saved content"},
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["content"] == "Saved content"
