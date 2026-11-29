"""Knowledge layer write service: entities, claims, evidence and review marks.

Implements design D1, D4 and D6 of the ``knowledge-layer-postgres`` change.
Every operation here runs in one transaction and commits at the end, so
callers get all-or-nothing behavior and need not commit afterwards.

Conventions:

* Entities are unique per ``(legacy, type, name_key)``; claims are unique per
  ``(legacy, claim_key)``. Both keys are deterministic, so extracting the same
  fact from several stories lands on one row with several evidence rows.
* Every entity other than the legacy's subject is introduced by an ``is_a``
  claim. The subject is declared by the app and has no ``is_a`` claim.
* Extraction never writes ``status``. Status is derived from review marks and
  recalculated whenever a mark changes (``recalculate_claim_status``).
"""

from __future__ import annotations

import hashlib
import logging
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from opentelemetry import trace
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.knowledge_graph import (
    CLAIM_SOURCE_KINDS,
    EVIDENCE_ROLES,
    NODE_TYPES,
    KgClaim,
    KgClaimEvidence,
    KgClaimVote,
    KgNode,
)
from ..models.legacy import Legacy
from ..models.story import Story
from ..observability.metrics import KNOWLEDGE_CLAIMS_UPSERTED, KNOWLEDGE_VOTES
from .graph_sync import categorize_relationship
from .world_changes import note_change

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.knowledge")

IDENTITY_PREDICATE = "is_a"
RELATIONSHIP_PREDICATES = ("family_of", "worked_with", "friends_with", "knew")
VOTE_CONFIRM = "confirm"
VOTE_DISPUTE = "dispute"
VOTE_WITHDRAW = "withdraw"

_NAME_MAX = 300
# Apostrophes are dropped (O'Brien -> obrien); other punctuation becomes a space.
_DROPPED_CHARS = frozenset("'’‘`´")
# When one story mentions an entity in several ways, keep the strongest role.
_ROLE_PRIORITY = {"about": 0, "set_at": 1, "references": 2, "mentions": 3}


class KnowledgeError(Exception):
    """Base class for knowledge service errors."""


class ClaimNotFound(KnowledgeError):
    """The claim does not exist."""


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def name_key(name: str) -> str:
    """Normalize a name so spelling-level variants resolve to one entity.

    Folds case and Unicode form, drops apostrophes, turns other punctuation
    into whitespace and collapses runs of whitespace, so "Aunt  Rose",
    "aunt rose" and "Aunt Rose." share a key.
    """
    folded = unicodedata.normalize("NFKC", name).casefold()
    chars: list[str] = []
    for ch in folded:
        if ch in _DROPPED_CHARS:
            continue
        chars.append(ch if ch.isalnum() else " ")
    return " ".join("".join(chars).split())[:_NAME_MAX]


def claim_key(
    subject_node_id: UUID,
    predicate: str,
    *,
    object_node_id: UUID | None = None,
    object_value: str | None = None,
) -> str:
    """Deterministic hash of a claim's subject, predicate and object.

    The qualifier is deliberately excluded: the same fact stated in different
    words by different stories is still one claim.
    """
    obj = (
        f"node:{object_node_id}"
        if object_node_id is not None
        else f"value:{name_key(object_value or '')}"
    )
    raw = f"{subject_node_id}|{predicate}|{obj}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def relationship_predicate(context: str | None) -> str:
    """Map extracted relationship text to a claim predicate.

    Reuses ``categorize_relationship``, lower-cased: one of ``family_of``,
    ``worked_with``, ``friends_with`` or ``knew``.
    """
    return categorize_relationship(context).lower()


def derive_status(votes: Iterable[str]) -> str:
    """D4: any dispute -> disputed; else any confirm -> confirmed; else proposed."""
    standing = set(votes)
    if VOTE_DISPUTE in standing:
        return "disputed"
    if VOTE_CONFIRM in standing:
        return "confirmed"
    return "proposed"


# ---------------------------------------------------------------------------
# Input types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RelationshipMention:
    """A relationship a story states between a person and the legacy's subject."""

    predicate: str  # one of RELATIONSHIP_PREDICATES
    qualifier: str | None = None  # extracted text, e.g. "mother's brother"


@dataclass(frozen=True)
class EntityMention:
    """One entity a story names.

    ``role`` is the evidence role of the story for the entity's identity claim
    (about, mentions, set_at, references). ``relationship`` is only meaningful
    for people and yields a claim from this person to the legacy's subject.
    """

    type: str  # person | place | event | object
    name: str
    role: str = "mentions"
    confidence: float | None = None
    attrs: Mapping[str, Any] = field(default_factory=dict)
    relationship: RelationshipMention | None = None


@dataclass(frozen=True)
class StoryKnowledge:
    """Everything extraction found in one story (possibly nothing)."""

    entities: Sequence[EntityMention] = ()
    model_id: str | None = None
    source_kind: str = "extraction"


@dataclass
class ReplaceResult:
    """Counts reported by ``replace_story_knowledge``."""

    claims_upserted: int = 0
    claims_created: int = 0
    entities_created: int = 0
    evidence_rows: int = 0
    claims_orphaned: int = 0
    claims_deleted: int = 0
    entities_deleted: int = 0


# ---------------------------------------------------------------------------
# Per-story replace (D6)
# ---------------------------------------------------------------------------


@dataclass
class _Desired:
    """A claim a story supports, resolved to node ids but not yet persisted."""

    subject_node_id: UUID
    predicate: str
    object_node_id: UUID | None
    qualifier: str | None
    role: str
    confidence: float | None


def _validate(knowledge: StoryKnowledge) -> None:
    if knowledge.source_kind not in CLAIM_SOURCE_KINDS:
        raise ValueError(f"invalid source_kind: {knowledge.source_kind}")
    for m in knowledge.entities:
        if m.type not in NODE_TYPES:
            raise ValueError(f"invalid entity type: {m.type}")
        if m.role not in EVIDENCE_ROLES:
            raise ValueError(f"invalid evidence role: {m.role}")
        if m.relationship and m.relationship.predicate not in RELATIONSHIP_PREDICATES:
            raise ValueError(f"invalid predicate: {m.relationship.predicate}")


def _merge_confidence(a: float | None, b: float | None) -> float | None:
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


async def _ensure_subject_node(db: AsyncSession, legacy: Legacy) -> KgNode:
    """Return the legacy's subject entity, creating or adopting it as needed."""
    node = (
        await db.execute(
            select(KgNode).where(
                KgNode.legacy_id == legacy.id,
                KgNode.person_id == legacy.person_id,
                KgNode.merged_into_id.is_(None),
            )
        )
    ).scalar_one_or_none()
    if node is not None:
        return node

    key = name_key(legacy.name)
    node = (
        await db.execute(
            select(KgNode).where(
                KgNode.legacy_id == legacy.id,
                KgNode.type == "person",
                KgNode.name_key == key,
                KgNode.merged_into_id.is_(None),
            )
        )
    ).scalar_one_or_none()
    if node is not None:
        # Extraction met the subject by name before the subject was declared.
        node.person_id = legacy.person_id
        note_change(db, legacy.id, "node.updated", "node", node.id)
        return node

    node = KgNode(
        id=uuid4(),
        legacy_id=legacy.id,
        type="person",
        name=legacy.name[:_NAME_MAX],
        name_key=key,
        person_id=legacy.person_id,
    )
    db.add(node)
    note_change(db, legacy.id, "node.created", "node", node.id)
    await db.flush()
    return node


async def _resolve_nodes(
    db: AsyncSession,
    legacy_id: UUID,
    mentions: dict[tuple[str, str], EntityMention],
) -> tuple[dict[tuple[str, str], KgNode], set[UUID]]:
    """Find or create one node per (type, name_key). Returns nodes and new ids."""
    keys = {k for _, k in mentions}
    existing = (
        (
            await db.execute(
                select(KgNode).where(
                    KgNode.legacy_id == legacy_id, KgNode.name_key.in_(keys)
                )
            )
        )
        .scalars()
        .all()
    )
    by_key: dict[tuple[str, str], KgNode] = {}
    for row in existing:
        slot = (row.type, row.name_key)
        # Prefer a live node over a merged-away alias of the same name.
        if slot not in by_key or row.merged_into_id is None:
            by_key[slot] = row

    resolved: dict[tuple[str, str], KgNode] = {}
    created: set[UUID] = set()
    for slot, mention in mentions.items():
        found: KgNode | None = by_key.get(slot)
        # Follow merge redirects so aliases keep resolving to the survivor.
        hops = 0
        while found is not None and found.merged_into_id is not None and hops < 5:
            found = await db.get(KgNode, found.merged_into_id)
            hops += 1
        node: KgNode
        if found is None:
            node = KgNode(
                id=uuid4(),
                legacy_id=legacy_id,
                type=mention.type,
                name=" ".join(mention.name.split())[:_NAME_MAX],
                name_key=slot[1],
                attrs={k: v for k, v in mention.attrs.items() if v},
            )
            db.add(node)
            created.add(node.id)
            note_change(db, legacy_id, "node.created", "node", node.id)
        else:
            node = found
            new_attrs = {
                k: v for k, v in mention.attrs.items() if v and k not in node.attrs
            }
            if new_attrs:
                node.attrs = {**node.attrs, **new_attrs}
                note_change(db, legacy_id, "node.updated", "node", node.id)
        resolved[slot] = node
    return resolved, created


async def replace_story_knowledge(
    db: AsyncSession,
    *,
    story_id: UUID,
    legacy_id: UUID,
    knowledge: StoryKnowledge,
) -> ReplaceResult:
    """Make the knowledge layer reflect what ``story_id`` says about a legacy.

    In one transaction: ensure the legacy's subject entity; upsert entities
    and claims by key (never touching ``status`` of an existing claim); sync
    the story's evidence rows for this legacy; remove claims left without
    evidence unless they carry review marks, and entities left without claims;
    stamp ``stories.knowledge_extracted_at`` (also when nothing was found).

    Scoped to one legacy because a story can belong to several and claims are
    legacy-scoped; call once per legacy. Idempotent: replaying the same input
    changes nothing observable. Commits on success; on error the caller's
    session is rolled back and the error re-raised.
    """
    _validate(knowledge)
    with tracer.start_as_current_span("knowledge.story.replace") as span:
        span.set_attribute("story_id", str(story_id))
        span.set_attribute("legacy_id", str(legacy_id))
        try:
            result = await _replace(db, story_id, legacy_id, knowledge)
            await db.commit()
        except Exception:
            await db.rollback()
            raise

        span.set_attribute("claims_upserted", result.claims_upserted)
        span.set_attribute("evidence_rows", result.evidence_rows)
        span.set_attribute("claims_orphaned", result.claims_orphaned)
        logger.info(
            "knowledge.story.replaced",
            extra={
                "story_id": str(story_id),
                "legacy_id": str(legacy_id),
                "claims_upserted": result.claims_upserted,
                "claims_created": result.claims_created,
                "entities_created": result.entities_created,
                "evidence_rows": result.evidence_rows,
                "claims_orphaned": result.claims_orphaned,
                "claims_deleted": result.claims_deleted,
                "entities_deleted": result.entities_deleted,
            },
        )
        return result


async def _lock_legacy(db: AsyncSession, legacy_id: UUID) -> None:
    """Serialize knowledge writers within a legacy (PostgreSQL only).

    Concurrent stories naming the same person would otherwise race on the
    unique name and claim keys.
    """
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(str(legacy_id), 0)))
        )


async def _replace(
    db: AsyncSession, story_id: UUID, legacy_id: UUID, knowledge: StoryKnowledge
) -> ReplaceResult:
    result = ReplaceResult()

    await _lock_legacy(db, legacy_id)

    legacy = await db.get(Legacy, legacy_id)
    story = await db.get(Story, story_id)
    if legacy is None or story is None:
        raise KnowledgeError("story or legacy not found")

    subject = await _ensure_subject_node(db, legacy)

    # Collapse repeated mentions of one entity within the story.
    mentions: dict[tuple[str, str], EntityMention] = {}
    roles: dict[tuple[str, str], str] = {}
    confidences: dict[tuple[str, str], float | None] = {}
    relationships: dict[tuple[str, str], dict[str, RelationshipMention]] = {}
    for m in knowledge.entities:
        key = name_key(m.name)
        if not key:
            continue
        slot = (m.type, key)
        if slot not in mentions:
            mentions[slot] = m
            roles[slot] = m.role
            confidences[slot] = m.confidence
        else:
            if _ROLE_PRIORITY[m.role] < _ROLE_PRIORITY[roles[slot]]:
                roles[slot] = m.role
            confidences[slot] = _merge_confidence(confidences[slot], m.confidence)
        if m.relationship and m.type == "person":
            relationships.setdefault(slot, {}).setdefault(
                m.relationship.predicate, m.relationship
            )

    nodes, created_node_ids = await _resolve_nodes(db, legacy_id, mentions)
    result.entities_created = len(created_node_ids)

    # Build the claims this story supports.
    desired: dict[str, _Desired] = {}

    def want(d: _Desired) -> None:
        k = claim_key(d.subject_node_id, d.predicate, object_node_id=d.object_node_id)
        prior = desired.get(k)
        if prior is None:
            desired[k] = d
        else:
            prior.confidence = _merge_confidence(prior.confidence, d.confidence)

    for slot, node in nodes.items():
        if node.id == subject.id:
            continue  # the subject is declared, not extracted
        want(
            _Desired(
                subject_node_id=node.id,
                predicate=IDENTITY_PREDICATE,
                object_node_id=None,
                qualifier=None,
                role=roles[slot],
                confidence=confidences[slot],
            )
        )
        for rel in relationships.get(slot, {}).values():
            want(
                _Desired(
                    subject_node_id=node.id,
                    predicate=rel.predicate,
                    object_node_id=subject.id,
                    qualifier=(rel.qualifier or "").strip() or None,
                    role="mentions",
                    confidence=confidences[slot],
                )
            )

    await db.flush()  # nodes need rows before claims reference them

    # Upsert claims by key. Existing claims keep status, provenance and votes.
    existing_claims: dict[str, KgClaim] = {}
    if desired:
        rows = (
            (
                await db.execute(
                    select(KgClaim).where(
                        KgClaim.legacy_id == legacy_id,
                        KgClaim.claim_key.in_(desired.keys()),
                    )
                )
            )
            .scalars()
            .all()
        )
        existing_claims = {c.claim_key: c for c in rows}

    claim_by_key: dict[str, KgClaim] = {}
    changed_claim_ids: set[UUID] = set()
    created_claim_ids: set[UUID] = set()
    for k, d in desired.items():
        claim = existing_claims.get(k)
        if claim is None:
            claim = KgClaim(
                id=uuid4(),
                legacy_id=legacy_id,
                subject_node_id=d.subject_node_id,
                predicate=d.predicate,
                object_node_id=d.object_node_id,
                qualifier=d.qualifier,
                source_kind=knowledge.source_kind,
                model_id=knowledge.model_id,
                confidence=d.confidence,
                status="proposed",
                claim_key=k,
            )
            db.add(claim)
            result.claims_created += 1
            created_claim_ids.add(claim.id)
            note_change(db, legacy_id, "claim.proposed", "claim", claim.id)
        else:
            if claim.qualifier is None and d.qualifier:
                claim.qualifier = d.qualifier
                changed_claim_ids.add(claim.id)
            merged = _merge_confidence(claim.confidence, d.confidence)
            if merged != claim.confidence:
                claim.confidence = merged
                changed_claim_ids.add(claim.id)
        claim_by_key[k] = claim
        result.claims_upserted += 1
        KNOWLEDGE_CLAIMS_UPSERTED.labels(
            predicate=d.predicate, source=knowledge.source_kind
        ).inc()
    await db.flush()

    # Sync this story's evidence rows within the legacy.
    old_evidence = {
        e.claim_id: e
        for e in (
            await db.execute(
                select(KgClaimEvidence)
                .join(KgClaim, KgClaim.id == KgClaimEvidence.claim_id)
                .where(
                    KgClaimEvidence.story_id == story_id,
                    KgClaim.legacy_id == legacy_id,
                )
            )
        )
        .scalars()
        .all()
    }
    kept_claim_ids: set[UUID] = set()
    for k, d in desired.items():
        claim = claim_by_key[k]
        kept_claim_ids.add(claim.id)
        row = old_evidence.get(claim.id)
        if row is None:
            changed_claim_ids.add(claim.id)  # the evidence set grew
            db.add(
                KgClaimEvidence(
                    claim_id=claim.id,
                    story_id=story_id,
                    role=d.role,
                    confidence=d.confidence,
                )
            )
        else:
            if row.role != d.role:
                row.role = d.role
                changed_claim_ids.add(claim.id)
            if row.confidence != d.confidence:
                row.confidence = d.confidence
    result.evidence_rows = len(kept_claim_ids)
    # A claim created in this call was noted as proposed; the rest changed.
    for claim_id in changed_claim_ids - created_claim_ids:
        note_change(db, legacy_id, "claim.updated", "claim", claim_id)

    dropped_claim_ids = [cid for cid in old_evidence if cid not in kept_claim_ids]
    for cid in dropped_claim_ids:
        await db.delete(old_evidence[cid])
    await db.flush()

    # D4 orphan rule: no evidence left -> delete unless the claim has marks.
    if dropped_claim_ids:
        await _sweep_orphans(db, legacy_id, dropped_claim_ids, subject.id, result)

    story.knowledge_extracted_at = datetime.now(timezone.utc)
    await db.flush()
    return result


async def _sweep_orphans(
    db: AsyncSession,
    legacy_id: UUID,
    candidate_claim_ids: Sequence[UUID],
    subject_node_id: UUID | None,
    result: ReplaceResult,
) -> None:
    has_evidence = (
        select(KgClaimEvidence.id)
        .where(KgClaimEvidence.claim_id == KgClaim.id)
        .exists()
    )
    has_votes = (
        select(KgClaimVote.claim_id).where(KgClaimVote.claim_id == KgClaim.id).exists()
    )
    orphans = (
        (
            await db.execute(
                select(KgClaim).where(
                    KgClaim.id.in_(candidate_claim_ids), ~has_evidence
                )
            )
        )
        .scalars()
        .all()
    )
    result.claims_orphaned += len(orphans)
    # Claims with review marks are kept (and simply not returned by reads).
    deletable = list(
        (
            await db.execute(
                select(KgClaim).where(
                    KgClaim.id.in_([c.id for c in orphans]), ~has_votes
                )
            )
        )
        .scalars()
        .all()
    )
    # Every candidate lost evidence: deleted claims are removed, the rest changed.
    deleted_ids = {c.id for c in deletable}
    for claim_id in candidate_claim_ids:
        kind = "claim.removed" if claim_id in deleted_ids else "claim.updated"
        note_change(db, legacy_id, kind, "claim", claim_id)
    if not deletable:
        return

    node_ids = {c.subject_node_id for c in deletable} | {
        c.object_node_id for c in deletable if c.object_node_id is not None
    }
    await db.execute(delete(KgClaim).where(KgClaim.id.in_([c.id for c in deletable])))
    result.claims_deleted += len(deletable)
    await db.flush()

    # Entities with no remaining claims go too; the subject and merge targets stay.
    for node_id in node_ids - {subject_node_id}:
        node = await db.get(KgNode, node_id)
        if node is None or node.person_id is not None:
            continue
        referenced = (
            await db.execute(
                select(func.count())
                .select_from(KgClaim)
                .where(
                    KgClaim.legacy_id == legacy_id,
                    (KgClaim.subject_node_id == node_id)
                    | (KgClaim.object_node_id == node_id),
                )
            )
        ).scalar_one()
        merge_target = (
            await db.execute(
                select(func.count())
                .select_from(KgNode)
                .where(KgNode.merged_into_id == node_id)
            )
        ).scalar_one()
        if referenced == 0 and merge_target == 0:
            await db.delete(node)
            result.entities_deleted += 1
            note_change(db, legacy_id, "node.removed", "node", node_id)
    await db.flush()


async def remove_story_knowledge(db: AsyncSession, story_id: UUID) -> ReplaceResult:
    """Withdraw a story from the knowledge layer ahead of its deletion (D4).

    Deletes the story's evidence rows in every legacy, then applies the orphan
    rule: claims left without evidence are deleted unless they carry review
    marks, and entities left without claims go with them. Deleting the rows
    explicitly (rather than relying on the foreign-key cascade) makes the
    candidate claims known and works on databases that do not enforce foreign
    keys.

    Does NOT commit: the caller deletes the story in the same transaction so
    the whole removal is atomic. Safe to call for a story with no evidence.
    """
    result = ReplaceResult()
    rows = (
        await db.execute(
            select(KgClaimEvidence.claim_id, KgClaim.legacy_id)
            .join(KgClaim, KgClaim.id == KgClaimEvidence.claim_id)
            .where(KgClaimEvidence.story_id == story_id)
        )
    ).all()
    if not rows:
        return result

    by_legacy: dict[UUID, list[UUID]] = {}
    for claim_id, legacy_id in rows:
        by_legacy.setdefault(legacy_id, []).append(claim_id)

    for legacy_id in sorted(by_legacy, key=str):  # stable lock order
        await _lock_legacy(db, legacy_id)

    await db.execute(
        delete(KgClaimEvidence).where(KgClaimEvidence.story_id == story_id)
    )
    await db.flush()
    for legacy_id, claim_ids in by_legacy.items():
        await _sweep_orphans(db, legacy_id, claim_ids, None, result)
    logger.info(
        "knowledge.story.removed",
        extra={
            "story_id": str(story_id),
            "claims_orphaned": result.claims_orphaned,
            "claims_deleted": result.claims_deleted,
            "entities_deleted": result.entities_deleted,
        },
    )
    return result


# ---------------------------------------------------------------------------
# Review marks (D4)
# ---------------------------------------------------------------------------


_STATUS_KINDS = {"confirmed": "claim.confirmed", "disputed": "claim.disputed"}


def note_claim_review_change(db: AsyncSession, claim: KgClaim) -> None:
    """Note a change to a claim's marks, named for the status it now has."""
    kind = _STATUS_KINDS.get(claim.status, "claim.updated")
    note_change(db, claim.legacy_id, kind, "claim", claim.id)


async def recalculate_claim_status(
    db: AsyncSession, claim_id: UUID, *, note: bool = False
) -> str:
    """Recompute and store a claim's status from its standing marks.

    Does not commit; callers that change marks (vote operations, account
    deletion) call it inside their own transaction. ``note=True`` also notes
    the claim's change in the world log, for callers whose marks changed.
    """
    claim = (
        await db.execute(
            select(KgClaim).where(KgClaim.id == claim_id).with_for_update()
        )
    ).scalar_one_or_none()
    if claim is None:
        raise ClaimNotFound(str(claim_id))
    votes = (
        (
            await db.execute(
                select(KgClaimVote.vote).where(KgClaimVote.claim_id == claim_id)
            )
        )
        .scalars()
        .all()
    )
    status = derive_status(votes)
    previous = claim.status
    if claim.status != status:
        claim.status = status
        claim.updated_at = datetime.now(timezone.utc)
    if note:
        note_claim_review_change(db, claim)
        if claim.predicate == IDENTITY_PREDICATE and (previous == "disputed") != (
            status == "disputed"
        ):
            await _note_entity_visibility_flipped(db, claim)
    return status


async def _note_entity_visibility_flipped(db: AsyncSession, identity: KgClaim) -> None:
    """Note every claim and entity that left or joined views with this entity.

    An entity whose identity claim is disputed leaves the default view with all
    its claims (and the entities those claims name); un-disputing brings them
    back. Those claims' own marks did not change, so they need their own notes
    (the D2 fan-out rule, applied to the entity instead of a story).
    """
    node_id = identity.subject_node_id
    rows = (
        await db.execute(
            select(KgClaim.id, KgClaim.subject_node_id, KgClaim.object_node_id).where(
                KgClaim.legacy_id == identity.legacy_id,
                or_(
                    KgClaim.subject_node_id == node_id,
                    KgClaim.object_node_id == node_id,
                ),
            )
        )
    ).all()
    node_ids = {node_id}
    for claim_id, subject_id, object_id in rows:
        if claim_id != identity.id:  # its own change is noted by the caller
            note_change(db, identity.legacy_id, "claim.updated", "claim", claim_id)
        node_ids.add(subject_id)
        if object_id is not None:
            node_ids.add(object_id)
    for other_id in node_ids:
        note_change(db, identity.legacy_id, "node.updated", "node", other_id)


async def set_claim_vote(
    db: AsyncSession, *, claim_id: UUID, user_id: UUID, vote: str
) -> KgClaim:
    """Apply a member's mark (``confirm``, ``dispute`` or ``withdraw``).

    Idempotent; a new mark replaces the member's earlier one. The claim's
    status is recalculated in the same transaction. Authorization (membership,
    role, story visibility) is the caller's job. Raises ``ClaimNotFound``.
    """
    if vote not in (VOTE_CONFIRM, VOTE_DISPUTE, VOTE_WITHDRAW):
        raise ValueError(f"invalid vote: {vote}")
    with tracer.start_as_current_span("knowledge.claim.vote") as span:
        span.set_attribute("claim_id", str(claim_id))
        span.set_attribute("user_id", str(user_id))
        span.set_attribute("vote", vote)
        try:
            claim = (
                await db.execute(
                    select(KgClaim).where(KgClaim.id == claim_id).with_for_update()
                )
            ).scalar_one_or_none()
            if claim is None:
                raise ClaimNotFound(str(claim_id))
            span.set_attribute("legacy_id", str(claim.legacy_id))

            mark = await db.get(KgClaimVote, (claim_id, user_id))
            changed = False
            if vote == VOTE_WITHDRAW:
                if mark is not None:
                    await db.delete(mark)
                    changed = True
            elif mark is None:
                db.add(KgClaimVote(claim_id=claim_id, user_id=user_id, vote=vote))
                changed = True
            elif mark.vote != vote:
                mark.vote = vote
                mark.updated_at = datetime.now(timezone.utc)
                changed = True

            await db.flush()
            previous = claim.status
            await recalculate_claim_status(db, claim_id, note=changed)
            await db.commit()
        except Exception:
            await db.rollback()
            raise

        span.set_attribute("changed", changed)
        if changed:
            KNOWLEDGE_VOTES.labels(vote=vote).inc()
            logger.info(
                "knowledge.claim.voted",
                extra={
                    "claim_id": str(claim_id),
                    "legacy_id": str(claim.legacy_id),
                    "user_id": str(user_id),
                    "vote": vote,
                    "status_before": previous,
                    "status_after": claim.status,
                },
            )
        return claim


async def confirm_claim(db: AsyncSession, claim_id: UUID, user_id: UUID) -> KgClaim:
    """Mark a claim as confirmed by ``user_id`` (idempotent)."""
    return await set_claim_vote(
        db, claim_id=claim_id, user_id=user_id, vote=VOTE_CONFIRM
    )


async def dispute_claim(db: AsyncSession, claim_id: UUID, user_id: UUID) -> KgClaim:
    """Mark a claim as disputed by ``user_id`` (idempotent)."""
    return await set_claim_vote(
        db, claim_id=claim_id, user_id=user_id, vote=VOTE_DISPUTE
    )


async def withdraw_claim_vote(
    db: AsyncSession, claim_id: UUID, user_id: UUID
) -> KgClaim:
    """Remove ``user_id``'s mark from a claim (idempotent)."""
    return await set_claim_vote(
        db, claim_id=claim_id, user_id=user_id, vote=VOTE_WITHDRAW
    )


# ---------------------------------------------------------------------------
# Helpers for writers that change what a story evidences
# ---------------------------------------------------------------------------


async def story_evidenced_refs(
    db: AsyncSession, story_id: UUID, legacy_ids: Iterable[UUID] | None = None
) -> dict[UUID, tuple[set[UUID], set[UUID]]]:
    """Claims and entities a story evidences, per legacy.

    Returns ``{legacy_id: (claim_ids, node_ids)}``; the nodes are the subjects
    and objects of the claims. ``legacy_ids`` limits the legacies.
    """
    stmt = (
        select(
            KgClaim.legacy_id,
            KgClaim.id,
            KgClaim.subject_node_id,
            KgClaim.object_node_id,
        )
        .join(KgClaimEvidence, KgClaimEvidence.claim_id == KgClaim.id)
        .where(KgClaimEvidence.story_id == story_id)
    )
    if legacy_ids is not None:
        stmt = stmt.where(KgClaim.legacy_id.in_(list(legacy_ids)))
    refs: dict[UUID, tuple[set[UUID], set[UUID]]] = {}
    for legacy_id, claim_id, subject_id, object_id in (await db.execute(stmt)).all():
        claims, nodes = refs.setdefault(legacy_id, (set(), set()))
        claims.add(claim_id)
        nodes.add(subject_id)
        if object_id is not None:
            nodes.add(object_id)
    return refs


async def note_story_evidence_changed(
    db: AsyncSession, story_id: UUID, legacy_ids: Iterable[UUID] | None = None
) -> None:
    """Note ``claim.updated`` and ``node.updated`` for what a story evidences.

    For a story whose visibility, status or legacy associations change, or
    that is deleted: those claims and entities may have just become visible or
    hidden to members (design D2). Call it before the evidence rows go.
    """
    for legacy_id, (claim_ids, node_ids) in (
        await story_evidenced_refs(db, story_id, legacy_ids)
    ).items():
        for claim_id in claim_ids:
            note_change(db, legacy_id, "claim.updated", "claim", claim_id)
        for node_id in node_ids:
            note_change(db, legacy_id, "node.updated", "node", node_id)
