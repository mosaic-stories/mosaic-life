"""Tests for the retained StoryEvolutionSession model lifecycle."""

import pytest_asyncio
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AIConversation
from app.models.story import Story
from app.models.story_evolution import StoryEvolutionSession
from app.models.user import User


@pytest_asyncio.fixture
async def evolution_conversation(
    db_session: AsyncSession, test_user: User
) -> AIConversation:
    conv = AIConversation(
        user_id=test_user.id,
        persona_id="biographer",
        title="Evolution conversation",
    )
    db_session.add(conv)
    await db_session.flush()
    return conv


@pytest_asyncio.fixture
async def evolution_session(
    db_session: AsyncSession,
    test_user: User,
    test_story: Story,
    evolution_conversation: AIConversation,
) -> StoryEvolutionSession:
    session = StoryEvolutionSession(
        story_id=test_story.id,
        base_version_number=1,
        conversation_id=evolution_conversation.id,
        phase="elicitation",
        created_by=test_user.id,
    )
    db_session.add(session)
    await db_session.commit()
    await db_session.refresh(session)
    return session


class TestStoryEvolutionSession:
    @pytest.mark.asyncio
    async def test_session_starts_active(
        self, evolution_session: StoryEvolutionSession
    ) -> None:
        assert evolution_session.phase == "elicitation"
        assert evolution_session.draft_version_id is None
