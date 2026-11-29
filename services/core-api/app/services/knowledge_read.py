"""Knowledge layer read service: what a member may see about a legacy.

Implements design D3 and D5 of the ``knowledge-layer-postgres`` change:

* Access: only active legacy members; members below ``advocate`` receive
  ``confirmed`` claims only; ``can_review`` mirrors the ``advocate`` rule.
* Visibility: a claim is returned only when the caller can read at least one
  story that evidences it, decided at read time by ``visible_stories_criteria``
  (drafts by other authors are excluded, as on the story list). Evidence lists
  contain only readable stories and no count of hidden ones is ever returned.
* Lifecycle: disputed claims are left out of default listings; an entity whose
  identity claim is disputed is left out together with its claims. Reviewers
  reach them with ``status=disputed``.

Writes (review marks) live in ``app/services/knowledge.py``. The helpers here
(``require_knowledge_access``, ``get_visible_claim``) are what the review routes
use to answer "cannot see" exactly like "does not exist".
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

from opentelemetry import trace
from sqlalchemy import Select, and_, case, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from ..models.associations import StoryLegacy
from ..models.knowledge_graph import (
    CLAIM_STATUSES,
    KgClaim,
    KgClaimEvidence,
    KgClaimVote,
    KgNode,
)
from ..models.story import Story
from ..models.user import User
from ..observability.metrics import KNOWLEDGE_READ_DURATION
from ..schemas.knowledge import (
    ClaimResponse,
    ClaimSource,
    ClaimSourceKind,
    ClaimStatus,
    EvidenceStory,
    MemberRef,
    NodeListResponse,
    NodeResponse,
    NodeType,
    ObjectNodeRef,
)
from .knowledge import IDENTITY_PREDICATE, VOTE_CONFIRM
from .legacy import ROLE_LEVELS, check_legacy_access
from .story_access import visible_stories_criteria

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.knowledge")

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
# Statuses reviewers see in default listings (disputed is opt-in).
_DEFAULT_REVIEWER_STATUSES = ("proposed", "confirmed")


class InvalidCursor(ValueError):
    """The pagination cursor could not be decoded."""


@dataclass(frozen=True)
class KnowledgeAccess:
    """A caller's standing for one legacy's knowledge."""

    user_id: UUID
    legacy_id: UUID
    role: str
    can_review: bool


async def require_knowledge_access(
    db: AsyncSession, *, legacy_id: UUID, user_id: UUID
) -> KnowledgeAccess:
    """Return the caller's standing, or raise 403 unless they are an active member.

    A legacy that does not exist answers like a legacy the caller is not a member
    of, so existence is not disclosed.
    """
    member = await check_legacy_access(db, user_id, legacy_id, required_role="admirer")
    return KnowledgeAccess(
        user_id=user_id,
        legacy_id=legacy_id,
        role=member.role,
        can_review=ROLE_LEVELS.get(member.role, 0) >= ROLE_LEVELS["advocate"],
    )


# ---------------------------------------------------------------------------
# Cursor
# ---------------------------------------------------------------------------


def encode_cursor(name_key: str, node_id: UUID) -> str:
    raw = json.dumps({"k": name_key, "i": str(node_id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(cursor: str) -> tuple[str, UUID]:
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
        return str(data["k"]), UUID(str(data["i"]))
    except (ValueError, KeyError, TypeError, binascii.Error) as exc:
        raise InvalidCursor(cursor) from exc


# ---------------------------------------------------------------------------
# Visibility building blocks
# ---------------------------------------------------------------------------


def _statuses_in_scope(
    access: KnowledgeAccess, status: str | None, *, detail: bool
) -> list[str]:
    """Claim statuses the caller may receive for this request."""
    if not access.can_review:
        # Members below advocate: confirmed only, whatever they ask for.
        return ["confirmed"] if status in (None, "confirmed") else []
    if status is not None:
        return [status] if status in CLAIM_STATUSES else []
    # A reviewer fetching one entity by id may see every status; listings
    # leave disputed claims out unless asked.
    return list(CLAIM_STATUSES if detail else _DEFAULT_REVIEWER_STATUSES)


def readable_story_filters(access: KnowledgeAccess) -> list[ColumnElement[bool]]:
    """Conditions for a ``Story`` joined to this legacy's ``StoryLegacy`` row.

    The one definition of "a story the caller can read in this legacy": used for
    evidence here and for the World snapshot's story list, so the two never
    disagree.
    """
    return [
        visible_stories_criteria(
            access.user_id,
            legacy_id=access.legacy_id,
            membership_role=access.role,
            link_filters=[],
        ),
        # Only the author sees a draft.
        or_(Story.status == "published", Story.author_id == access.user_id),
    ]


def _readable_evidence(access: KnowledgeAccess, *columns: Any) -> Select[Any]:
    """Evidence rows joined to stories the caller can read in this legacy."""
    return (
        select(*columns)
        .select_from(KgClaimEvidence)
        .join(Story, Story.id == KgClaimEvidence.story_id)
        .join(
            StoryLegacy,
            and_(
                StoryLegacy.story_id == Story.id,
                StoryLegacy.legacy_id == access.legacy_id,
            ),
        )
        .where(*readable_story_filters(access))
    )


def _claim_is_visible(access: KnowledgeAccess) -> ColumnElement[bool]:
    """Correlated predicate: the claim has at least one readable evidence story."""
    return (
        _readable_evidence(access, KgClaimEvidence.id)
        .where(KgClaimEvidence.claim_id == KgClaim.id)
        .correlate(KgClaim)
        .exists()
    )


def _visible_claims_where(
    access: KnowledgeAccess, statuses: Sequence[str]
) -> list[ColumnElement[bool]]:
    return [
        KgClaim.legacy_id == access.legacy_id,
        KgClaim.status.in_(list(statuses)),
        _claim_is_visible(access),
    ]


# ---------------------------------------------------------------------------
# Response building
# ---------------------------------------------------------------------------


async def _build_claims(
    db: AsyncSession, access: KnowledgeAccess, claims: Sequence[KgClaim]
) -> dict[UUID, ClaimResponse]:
    """Turn visible claims into responses (evidence, marks, provenance)."""
    if not claims:
        return {}
    claim_ids = [c.id for c in claims]

    evidence: dict[UUID, list[EvidenceStory]] = defaultdict(list)
    evidence_rows = await db.execute(
        _readable_evidence(
            access,
            KgClaimEvidence.claim_id,
            Story.id,
            Story.title,
            KgClaimEvidence.role,
        )
        .where(KgClaimEvidence.claim_id.in_(claim_ids))
        .order_by(Story.created_at.desc(), Story.id)
    )
    for claim_id, story_id, title, role in evidence_rows.all():
        evidence[claim_id].append(
            EvidenceStory(story_id=story_id, title=title, role=role)
        )

    # Only the caller's own mark is exposed per claim.
    own_marks = {
        claim_id: vote
        for claim_id, vote in (
            await db.execute(
                select(KgClaimVote.claim_id, KgClaimVote.vote).where(
                    KgClaimVote.claim_id.in_(claim_ids),
                    KgClaimVote.user_id == access.user_id,
                )
            )
        ).all()
    }

    # Confirmers are named only on confirmed claims (a standing dispute would
    # make the claim disputed, so these are the only marks on such a claim).
    confirmed_ids = [c.id for c in claims if c.status == "confirmed"]
    confirmers: dict[UUID, list[MemberRef]] = defaultdict(list)
    if confirmed_ids:
        for claim_id, user_id, name in (
            await db.execute(
                select(KgClaimVote.claim_id, User.id, User.name)
                .join(User, User.id == KgClaimVote.user_id)
                .where(
                    KgClaimVote.claim_id.in_(confirmed_ids),
                    KgClaimVote.vote == VOTE_CONFIRM,
                )
                .order_by(KgClaimVote.created_at, User.id)
            )
        ).all():
            confirmers[claim_id].append(MemberRef(user_id=user_id, name=name))

    object_ids = {c.object_node_id for c in claims if c.object_node_id}
    objects: dict[UUID, KgNode] = {}
    if object_ids:
        objects = {
            n.id: n
            for n in (await db.execute(select(KgNode).where(KgNode.id.in_(object_ids))))
            .scalars()
            .all()
        }

    asserter_ids = {c.asserted_by_user_id for c in claims if c.asserted_by_user_id}
    asserters: dict[UUID, MemberRef] = {}
    if asserter_ids:
        asserters = {
            uid: MemberRef(user_id=uid, name=name)
            for uid, name in (
                await db.execute(
                    select(User.id, User.name).where(User.id.in_(asserter_ids))
                )
            ).all()
        }

    out: dict[UUID, ClaimResponse] = {}
    for claim in claims:
        obj = objects.get(claim.object_node_id) if claim.object_node_id else None
        out[claim.id] = ClaimResponse(
            id=claim.id,
            predicate=claim.predicate,
            qualifier=claim.qualifier,
            object_node=(
                ObjectNodeRef(id=obj.id, type=cast(NodeType, obj.type), name=obj.name)
                if obj
                else None
            ),
            object_value=claim.object_value,
            status=cast(ClaimStatus, claim.status),
            source=ClaimSource(
                kind=cast(ClaimSourceKind, claim.source_kind),
                model_id=claim.model_id,
                confidence=claim.confidence,
                asserted_at=claim.created_at,
                asserted_by=(
                    asserters.get(claim.asserted_by_user_id)
                    if claim.asserted_by_user_id
                    else None
                ),
            ),
            evidence=evidence.get(claim.id, []),
            confirmed_by=confirmers.get(claim.id, []),
            my_mark=own_marks.get(claim.id),
        )
    return out


async def _build_nodes(
    db: AsyncSession,
    access: KnowledgeAccess,
    nodes: Sequence[KgNode],
    statuses: Sequence[str],
) -> list[NodeResponse]:
    """Attach each node's visible claims (identity claim first)."""
    if not nodes:
        return []
    claims = (
        (
            await db.execute(
                select(KgClaim)
                .where(
                    KgClaim.subject_node_id.in_([n.id for n in nodes]),
                    *_visible_claims_where(access, statuses),
                )
                .order_by(
                    case((KgClaim.predicate == IDENTITY_PREDICATE, 0), else_=1),
                    KgClaim.created_at,
                    KgClaim.id,
                )
            )
        )
        .scalars()
        .all()
    )
    responses = await _build_claims(db, access, claims)
    by_node: dict[UUID, list[ClaimResponse]] = defaultdict(list)
    for claim in claims:
        by_node[claim.subject_node_id].append(responses[claim.id])
    return [
        NodeResponse(
            id=n.id,
            legacy_id=n.legacy_id,
            type=cast(NodeType, n.type),
            name=n.name,
            claims=by_node[n.id],
            can_review=access.can_review,
        )
        for n in nodes
        # Defensive: a node is only returned with at least one visible claim.
        if by_node.get(n.id)
    ]


def _listable_nodes_where(access: KnowledgeAccess) -> list[ColumnElement[bool]]:
    """Entities in the legacy that can be listed (not the subject, not merged)."""
    return [
        KgNode.legacy_id == access.legacy_id,
        KgNode.merged_into_id.is_(None),
        # The legacy's own subject entity is the legacy itself, not a detail.
        KgNode.person_id.is_(None),
    ]


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


async def list_nodes(
    db: AsyncSession,
    access: KnowledgeAccess,
    *,
    node_type: str | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
) -> NodeListResponse:
    """List entities with at least one visible claim, ordered by name.

    Raises ``InvalidCursor`` for a cursor that cannot be decoded.
    """
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    started = time.perf_counter()
    with tracer.start_as_current_span("knowledge.nodes.list") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("user_id", str(access.user_id))
        span.set_attribute("role", access.role)
        span.set_attribute("type", node_type or "")
        span.set_attribute("status", status or "")
        try:
            statuses = _statuses_in_scope(access, status, detail=False)
            if not statuses:
                return NodeListResponse(
                    items=[],
                    next_cursor=None,
                    has_more=False,
                    can_review=access.can_review,
                )

            has_visible_claim = (
                select(KgClaim.id)
                .where(
                    KgClaim.subject_node_id == KgNode.id,
                    *_visible_claims_where(access, statuses),
                )
                .correlate(KgNode)
                .exists()
            )
            query = (
                select(KgNode)
                .where(*_listable_nodes_where(access), has_visible_claim)
                .order_by(KgNode.name_key, KgNode.id)
                .limit(limit + 1)
            )
            if node_type is not None:
                query = query.where(KgNode.type == node_type)
            if status != "disputed":
                # A disputed identity claim removes the entity with its claims.
                identity = aliased(KgClaim)
                query = query.where(
                    ~(
                        select(identity.id)
                        .where(
                            identity.subject_node_id == KgNode.id,
                            identity.predicate == IDENTITY_PREDICATE,
                            identity.status == "disputed",
                        )
                        .correlate(KgNode)
                        .exists()
                    )
                )
            if cursor:
                after_key, after_id = decode_cursor(cursor)
                query = query.where(
                    or_(
                        KgNode.name_key > after_key,
                        and_(KgNode.name_key == after_key, KgNode.id > after_id),
                    )
                )

            rows = list((await db.execute(query)).scalars().all())
            has_more = len(rows) > limit
            page = rows[:limit]
            items = await _build_nodes(db, access, page, statuses)
            next_cursor = (
                encode_cursor(page[-1].name_key, page[-1].id)
                if has_more and page
                else None
            )
            span.set_attribute("items", len(items))
            return NodeListResponse(
                items=items,
                next_cursor=next_cursor,
                has_more=has_more,
                can_review=access.can_review,
            )
        finally:
            KNOWLEDGE_READ_DURATION.labels(operation="nodes.list").observe(
                time.perf_counter() - started
            )


async def get_node(
    db: AsyncSession,
    access: KnowledgeAccess,
    node_id: UUID,
    *,
    status: str | None = None,
) -> NodeResponse | None:
    """One entity with its visible claims, or ``None`` if the caller can't see it.

    ``None`` covers every reason (missing, another legacy, the legacy's own
    subject, no readable evidence, status not permitted) so the route answers
    all of them identically. Without ``status`` a reviewer receives claims of
    every status, so a detail page can show a disputed claim for withdrawal.
    """
    started = time.perf_counter()
    with tracer.start_as_current_span("knowledge.nodes.get") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        span.set_attribute("node_id", str(node_id))
        try:
            statuses = _statuses_in_scope(access, status, detail=True)
            if not statuses:
                return None
            node = (
                await db.execute(
                    select(KgNode).where(
                        KgNode.id == node_id, *_listable_nodes_where(access)
                    )
                )
            ).scalar_one_or_none()
            if node is None:
                return None
            built = await _build_nodes(db, access, [node], statuses)
            return built[0] if built else None
        finally:
            KNOWLEDGE_READ_DURATION.labels(operation="nodes.get").observe(
                time.perf_counter() - started
            )


async def get_visible_claim(
    db: AsyncSession, access: KnowledgeAccess, claim_id: UUID
) -> ClaimResponse | None:
    """One claim as the caller sees it, or ``None`` if they cannot see it.

    For the review routes: a claim the caller cannot read evidence for, in
    another legacy, or (for non-reviewers) not yet confirmed answers ``None``,
    which the route turns into the same 404 as a claim that does not exist.
    """
    statuses = _statuses_in_scope(access, None, detail=True)
    if not statuses:
        return None
    claim = (
        await db.execute(
            select(KgClaim).where(
                KgClaim.id == claim_id, *_visible_claims_where(access, statuses)
            )
        )
    ).scalar_one_or_none()
    if claim is None:
        return None
    return (await _build_claims(db, access, [claim])).get(claim.id)
