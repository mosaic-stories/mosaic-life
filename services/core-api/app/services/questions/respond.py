"""Writes behind a question: record a reply, or talk it through.

Both writes first look the question key up among the caller's open questions
(``find_open_question``), so a reply can only exist for a question the caller's
own view produces. One exception: a photo question closes the moment its photo
is attached to the story that answers it, so ``respondToQuestion`` also accepts
the key of a photo on the caller's own story (``story_tells_photo_question``). Neither note a world change: a reply changes nothing any
other member sees and no knowledge is touched. Callers own the transaction.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.ai import AIConversation, AIMessage
from ...models.associations import ConversationLegacy, StoryLegacy
from ...models.story import Story
from ...models.story_attachment import StoryAttachment
from .ids import gap_key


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


async def story_tells_photo_question(
    db: AsyncSession, *, legacy_id: UUID, story_id: UUID, question_id: str
) -> bool:
    """Whether ``question_id`` is the ``photo_untold`` key of a photo on the story.

    A photo question stops being open once its photo is attached to a story the
    caller can read, so a reply that follows the attach finds no open question.
    The key is a hash, so it is checked by hashing each attached photo's id for
    this legacy; the story's own-ness is checked by the caller. A key that
    matches no attached photo is not a photo question this story answers.
    """
    media_ids = await db.scalars(
        select(StoryAttachment.media_id).where(StoryAttachment.story_id == story_id)
    )
    return any(
        gap_key(legacy_id, "photo_untold", media_id) == question_id
        for media_id in media_ids
    )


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
