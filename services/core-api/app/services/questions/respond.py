"""Writes behind a question: record a reply, or talk it through.

Both writes first look the question key up among the caller's open questions
(``find_open_question``), so a reply can only exist for a question the caller's
own view produces. Neither note a world change: a reply changes nothing any
other member sees and no knowledge is touched. Callers own the transaction.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.ai import AIConversation, AIMessage
from ...models.associations import ConversationLegacy, StoryLegacy
from ...models.story import Story


async def is_own_story_in_legacy(
    db: AsyncSession, *, user_id: UUID, legacy_id: UUID, story_id: UUID
) -> bool:
    """Whether the story is the member's own and belongs to the legacy."""
    found = await db.scalar(
        select(Story.id)
        .join(StoryLegacy, StoryLegacy.story_id == Story.id)
        .where(
            Story.id == story_id,
            Story.author_id == user_id,
            StoryLegacy.legacy_id == legacy_id,
        )
    )
    return found is not None


async def create_question_conversation(
    db: AsyncSession, *, user_id: UUID, legacy_id: UUID, text: str
) -> AIConversation:
    """A biographer conversation for the legacy whose first message is ``text``.

    The biographer's opening reply is produced later by the conversation seed
    path. Flushes only.
    """
    conversation = AIConversation(user_id=user_id, persona_id="biographer")
    db.add(conversation)
    await db.flush()
    db.add(
        ConversationLegacy(
            conversation_id=conversation.id,
            legacy_id=legacy_id,
            role="primary",
            position=0,
        )
    )
    db.add(AIMessage(conversation_id=conversation.id, role="user", content=text))
    await db.flush()
    return conversation
