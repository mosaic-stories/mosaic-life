"""Ordering, lens filtering, phrasing and paging of questions (design D5, D9).

Order: gap questions first by rule priority (``RULE_NAMES``); within a rule the
entity gathered (or photo added) most recently first, then name, then id;
starters follow,
sorted by ``sha256(user_id|date|starter_id)`` so each member sees a fresh,
different order each day with nothing stored. Phrasing for an entity is chosen
by hashing the question key, so it is stable.

``order_questions`` returns every open question; ``rank_questions`` pages it
with ``limit`` and reports ``has_more`` (never a count).
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Final, Literal
from uuid import UUID

from .catalog import RULE_NAMES, QuestionCatalog, get_catalog, render_text
from .ids import HOUSE_LENS, gap_key, starter_key
from .rules import GapCandidate

ANSWER_WITH: Final[tuple[str, ...]] = ("story", "conversation", "recording")
"""How a question can be answered, unless ``RULE_ANSWERS`` says otherwise."""

RULE_ANSWERS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        # The biographer cannot see the photo, so no conversation (photo-intake
        # D8). A change that brings images into chat can add it here.
        "photo_untold": ("story", "recording"),
    }
)
"""Answer types for rules that differ from ``ANSWER_WITH``; starters never do."""

QuestionKind = Literal["gap", "starter"]


@dataclass(frozen=True)
class RankedGap:
    """Why a gap question was asked.

    ``node_id`` is the entity it concerns and ``media_id`` the photo, each only
    for rules that concern one.
    """

    rule: str
    node_id: UUID | None
    reason: str
    media_id: UUID | None = None


@dataclass(frozen=True)
class RankedQuestion:
    """A question ready for the response."""

    id: str
    lens: str | None
    kind: QuestionKind
    text: str
    gap: RankedGap | None
    answer_with: tuple[str, ...] = ANSWER_WITH


@dataclass(frozen=True)
class RankedPage:
    """One page of questions; ``has_more`` says another exists, not how many."""

    questions: list[RankedQuestion]
    has_more: bool


def _pick(key: str, count: int) -> int:
    """A stable index in ``range(count)`` derived from a question key."""
    return int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big") % (
        count
    )


def _gap_sort_key(c: GapCandidate) -> tuple[int, float, str, str]:
    gathered = c.gathered_at.timestamp() if c.gathered_at is not None else 0.0
    return (
        RULE_NAMES.index(c.rule),
        -gathered,
        c.entity or "",
        str(c.subject) if c.subject else "",
    )


def order_questions(
    *,
    legacy_id: UUID,
    legacy_name: str,
    user_id: UUID,
    on: date,
    candidates: Sequence[GapCandidate],
    lens: str | None = None,
    hidden: Collection[str] = frozenset(),
    catalog: QuestionCatalog | None = None,
) -> list[RankedQuestion]:
    """Every open question for the member on a day, in order.

    ``lens`` is None (house rules plus every starter) or ``"house"`` (house
    rules plus house starters); anything else raises ``ValueError``. Questions
    whose key is in ``hidden`` are removed (answered or put away).
    """
    if lens is not None and lens != HOUSE_LENS:
        raise ValueError(f"unknown lens: {lens!r}")
    catalog = catalog or get_catalog()

    questions: list[RankedQuestion] = []
    for cand in sorted(candidates, key=_gap_sort_key):
        key = gap_key(legacy_id, cand.rule, cand.subject)
        if key in hidden:
            continue
        entry = catalog.rule(cand.rule)
        phrasing = entry.phrasings[_pick(key, len(entry.phrasings))]
        questions.append(
            RankedQuestion(
                id=key,
                lens=HOUSE_LENS,
                kind="gap",
                text=render_text(phrasing, legacy_name, cand.entity),
                gap=RankedGap(cand.rule, cand.node_id, entry.reason, cand.media_id),
                answer_with=RULE_ANSWERS.get(cand.rule, ANSWER_WITH),
            )
        )

    starters = [s for s in catalog.starters if lens is None or s.lens == lens]
    starters.sort(
        key=lambda s: (
            hashlib.sha256(f"{user_id}|{on.isoformat()}|{s.id}".encode()).digest().hex()
        )
    )
    for starter in starters:
        key = starter_key(legacy_id, starter.id, starter.lens)
        if key in hidden:
            continue
        questions.append(
            RankedQuestion(
                id=key,
                lens=starter.lens,
                kind="starter",
                text=render_text(starter.text, legacy_name),
                gap=None,
            )
        )
    return questions


def rank_questions(
    *,
    legacy_id: UUID,
    legacy_name: str,
    user_id: UUID,
    on: date,
    candidates: Sequence[GapCandidate],
    limit: int,
    lens: str | None = None,
    hidden: Collection[str] = frozenset(),
    catalog: QuestionCatalog | None = None,
) -> RankedPage:
    """The first ``limit`` open questions, and whether more follow."""
    ordered = order_questions(
        legacy_id=legacy_id,
        legacy_name=legacy_name,
        user_id=user_id,
        on=on,
        candidates=candidates,
        lens=lens,
        hidden=hidden,
        catalog=catalog,
    )
    return RankedPage(questions=ordered[:limit], has_more=len(ordered) > limit)
