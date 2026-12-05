"""A member's replies to questions: record one, and read which are hidden.

``answered`` hides a question from that member for good. ``put_away`` hides it
for ``PUT_AWAY_DAYS`` from the reply's ``updated_at``. The latest reply for a
question wins. Nothing here is knowledge or app state, so no world change is
noted (``question-engine`` design D7). The clock is a parameter so tests can
fix it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.question_response import (
    RESPONSE_ANSWERED,
    RESPONSE_PUT_AWAY,
    QuestionResponse,
)

PUT_AWAY_DAYS = 30

ResponseKind = Literal["answered", "put_away"]


def _as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; treat them as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


async def upsert_response(
    db: AsyncSession,
    *,
    user_id: UUID,
    legacy_id: UUID,
    question_key: str,
    response: ResponseKind,
    story_id: UUID | None = None,
    conversation_id: UUID | None = None,
    now: datetime | None = None,
) -> QuestionResponse:
    """Record the member's reply; the latest one wins.

    Flushes but does not commit: the caller owns the transaction. A replacing
    reply sets ``story_id`` and ``conversation_id`` to what it carries.
    """
    moment = now if now is not None else datetime.now(timezone.utc)
    values = {
        "user_id": user_id,
        "legacy_id": legacy_id,
        "question_key": question_key,
        "response": response,
        "story_id": story_id,
        "conversation_id": conversation_id,
        "created_at": moment,
        "updated_at": moment,
    }
    # One native upsert, so two devices replying first at the same moment both
    # succeed and the later write wins, instead of one hitting the primary key.
    insert_fn = (
        pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    )
    stmt = insert_fn(QuestionResponse).values(**values)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["user_id", "legacy_id", "question_key"],
            set_={
                "response": response,
                "story_id": story_id,
                "conversation_id": conversation_id,
                "updated_at": moment,
            },
        )
    )
    row = await db.get(
        QuestionResponse,
        (user_id, legacy_id, question_key),
        populate_existing=True,
    )
    if row is None:  # pragma: no cover - the upsert above just wrote it
        raise RuntimeError("question response missing after upsert")
    return row


async def load_hidden_keys(
    db: AsyncSession,
    user_id: UUID,
    legacy_id: UUID,
    now: datetime | None = None,
) -> set[str]:
    """Question keys hidden from the member in the legacy at ``now``."""
    moment = now if now is not None else datetime.now(timezone.utc)
    cutoff = moment - timedelta(days=PUT_AWAY_DAYS)
    rows = (
        await db.execute(
            select(
                QuestionResponse.question_key,
                QuestionResponse.response,
                QuestionResponse.updated_at,
            ).where(
                QuestionResponse.user_id == user_id,
                QuestionResponse.legacy_id == legacy_id,
            )
        )
    ).all()
    hidden: set[str] = set()
    for key, response, updated_at in rows:
        if response == RESPONSE_ANSWERED:
            hidden.add(key)
        elif response == RESPONSE_PUT_AWAY and _as_utc(updated_at) > cutoff:
            hidden.add(key)
    return hidden
