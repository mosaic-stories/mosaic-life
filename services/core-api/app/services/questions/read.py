"""The questions read: the caller's open questions for one legacy.

Implements D2 of the ``question-engine`` change. The caller's own view (default
status scope) comes from ``compute_world_view``; one more query loads ``attrs``
for the view's place and object nodes (``WorldNode`` carries none). The house
rules, starters and the caller's responses then give the ranked page. Because
the rules only see the caller's view, a question can never name or depend on
anything the caller cannot see.

The read writes nothing, notes no world change and calls no model. Members
below ``advocate`` get an empty list and the rules never run. Question text and
entity names are never logged.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Literal, cast
from uuid import UUID

from opentelemetry import trace
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.knowledge_graph import KgNode
from ...observability.metrics import WORLD_QUESTIONS_DURATION
from ...schemas.world import (
    MemberRole,
    WorldQuestion,
    WorldQuestionGap,
    WorldQuestions,
    WorldView,
    WorldViewer,
)
from ..knowledge_read import KnowledgeAccess
from ..world_snapshot import compute_world_view, view_digest
from .rank import RankedQuestion, order_questions
from .responses import load_hidden_keys
from .rules import gap_candidates

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.world")


@dataclass(frozen=True)
class QuestionsRead:
    """The answer and the digest its entity tag is built from."""

    body: WorldQuestions
    digest: str


def _question(q: RankedQuestion) -> WorldQuestion:
    return WorldQuestion(
        id=q.id,
        lens=cast("Literal['house'] | None", q.lens),
        kind=q.kind,
        text=q.text,
        gap=(
            WorldQuestionGap(
                rule=q.gap.rule,
                node_id=q.gap.node_id,
                media_id=q.gap.media_id,
                reason=q.gap.reason,
            )
            if q.gap is not None
            else None
        ),
        answer_with=cast(
            "list[Literal['story', 'conversation', 'recording']]", list(q.answer_with)
        ),
    )


def _digest(*parts: str) -> str:
    """22 characters of base64url over the parts (128 bits of SHA-256)."""
    hasher = hashlib.sha256(b"world-questions/v1")
    for part in parts:
        hasher.update(b"\n" + part.encode("utf-8"))
    return base64.urlsafe_b64encode(hasher.digest()[:16]).rstrip(b"=").decode("ascii")


async def _attrs_of(
    db: AsyncSession, node_ids: list[UUID]
) -> dict[UUID, dict[str, Any]]:
    """``attrs`` of the given nodes in one query."""
    if not node_ids:
        return {}
    rows = await db.execute(
        select(KgNode.id, KgNode.attrs).where(KgNode.id.in_(node_ids))
    )
    return {node_id: dict(attrs or {}) for node_id, attrs in rows.all()}


@dataclass(frozen=True)
class OpenQuestions:
    """Every open question for a contributor, in order, plus what it came from."""

    ordered: list[RankedQuestion]
    view: WorldView
    hidden: set[str]
    today: date


async def compute_open_questions(
    db: AsyncSession,
    access: KnowledgeAccess,
    *,
    lens: str | None,
    moment: datetime,
) -> OpenQuestions:
    """The caller's whole ordered list of open questions (``access.can_review``).

    The one candidate computation: the read pages it, and the respond and
    conversation writes look a question key up in it, so a response can only
    exist for a question the caller's own view produces.
    """
    today: date = moment.astimezone(timezone.utc).date()
    view = await compute_world_view(db, access)
    attrs = await _attrs_of(
        db, [n.id for n in view.nodes if n.type in ("place", "object")]
    )
    hidden = await load_hidden_keys(db, access.user_id, access.legacy_id, moment)
    ordered = order_questions(
        legacy_id=access.legacy_id,
        legacy_name=view.legacy.name,
        user_id=access.user_id,
        on=today,
        candidates=gap_candidates(view, attrs),
        lens=lens,
        hidden=hidden,
    )
    return OpenQuestions(ordered=ordered, view=view, hidden=hidden, today=today)


async def find_open_question(
    db: AsyncSession,
    access: KnowledgeAccess,
    question_id: str,
    *,
    now: datetime | None = None,
) -> RankedQuestion | None:
    """The caller's open question with this key, or None.

    None also covers a caller below ``advocate`` (no question is open for them,
    and the rules never run), an answered or put-away key, and a key that no
    rule or starter of the caller's view produces.
    """
    if not access.can_review:
        return None
    moment = now if now is not None else datetime.now(timezone.utc)
    opened = await compute_open_questions(db, access, lens=None, moment=moment)
    return next((q for q in opened.ordered if q.id == question_id), None)


async def read_questions(
    db: AsyncSession,
    access: KnowledgeAccess,
    *,
    lens: str | None = None,
    limit: int = 3,
    now: datetime | None = None,
) -> QuestionsRead:
    """The caller's open questions for ``access.legacy_id``.

    ``lens`` is None or ``"house"`` (validate before calling: any other value
    raises ``ValueError`` in ranking). ``now`` fixes the clock for tests.
    """
    started = time.perf_counter()
    moment = now if now is not None else datetime.now(timezone.utc)
    viewer = WorldViewer(
        role=cast(MemberRole, access.role), can_review=access.can_review
    )
    with tracer.start_as_current_span("world.questions.read") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("lens", lens or "")
        questions: list[WorldQuestion] = []
        has_more = False
        if access.can_review:
            opened = await compute_open_questions(db, access, lens=lens, moment=moment)
            questions = [_question(q) for q in opened.ordered[:limit]]
            has_more = len(opened.ordered) > limit
            digest = _digest(
                view_digest(opened.view, include_disputed=False),
                ",".join(sorted(opened.hidden)),
                opened.today.isoformat(),
                lens or "",
                str(limit),
            )
        else:
            digest = _digest("closed", access.role, lens or "", str(limit))

        rules = [q.gap.rule for q in questions if q.gap is not None]
        span.set_attribute("count", len(questions))
        span.set_attribute("gap_count", len(rules))
        WORLD_QUESTIONS_DURATION.observe(time.perf_counter() - started)
        # Question text and entity names are never logged.
        logger.info(
            "world.questions.served",
            extra={
                "legacy_id": str(access.legacy_id),
                "user_id": str(access.user_id),
                "lens": lens,
                "count": len(questions),
                "rules": rules,
            },
        )
    return QuestionsRead(
        body=WorldQuestions(viewer=viewer, questions=questions, has_more=has_more),
        digest=digest,
    )
