"""World snapshot: everything one member may see of a legacy's world.

Implements design D3 of the ``world-api-foundation`` change. The rules are the
knowledge read rules, applied to the whole legacy at once:

* a claim is visible when the caller can read at least one story that evidences
  it (``readable_story_filters``) and its status is allowed for the caller:
  members below ``advocate`` get ``confirmed`` only; ``disputed`` is left out
  unless the caller is a reviewer who asked for it;
* an entity whose identity claim is disputed leaves with its claims (unless
  disputed claims were asked for), so no returned claim names a missing entity;
* an entity is returned iff a visible claim names it as subject or object. Unlike
  ``/nodes`` this includes the legacy's own subject, because relationship claims
  point at it; ``legacy.subject_node_id`` is set only then;
* stories are every story the caller can read that belongs to this legacy, and
  evidence lists name only those stories;
* users are everyone any returned item refers to.

``compute_world_view`` is a fixed number of queries (seven) however large the
legacy is, and returns collections in a deterministic order. Later groups build
on it: the entity tag digests the view, and sync filters a freshly computed view
to the items named in the change log.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal, cast
from uuid import UUID

from opentelemetry import trace
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..models.associations import StoryLegacy
from ..models.knowledge_graph import (
    KgClaim,
    KgClaimEvidence,
    KgClaimVote,
    KgNode,
)
from ..models.legacy import Legacy
from ..models.story import Story
from ..models.user import User
from ..models.world import WorldChange, WorldHead
from ..observability.metrics import WORLD_SNAPSHOT_BYTES, WORLD_SNAPSHOT_DURATION
from ..schemas.knowledge import (
    ClaimSourceKind,
    ClaimStatus,
    EvidenceRole,
    MarkValue,
    NodeType,
)
from ..schemas.world import (
    MemberRole,
    StoryStatus,
    StoryVisibility,
    WorldClaim,
    WorldClaimSource,
    WorldEvidence,
    WorldLegacy,
    WorldNode,
    WorldPresent,
    WorldSnapshot,
    WorldStory,
    WorldUser,
    WorldView,
    WorldViewer,
)
from .knowledge import IDENTITY_PREDICATE, VOTE_CONFIRM
from .knowledge_read import (
    KnowledgeAccess,
    _readable_evidence,
    _statuses_in_scope,
    _visible_claims_where,
    readable_story_filters,
)
from .world_cursor import decode_cursor, encode_cursor

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.world")


def issue_cursor(
    access: KnowledgeAccess, *, include_disputed: bool, version: int
) -> str:
    """The cursor to hand the caller: their position at *version* of the log."""
    return encode_cursor(
        legacy_id=access.legacy_id,
        user_id=access.user_id,
        version=version,
        include_disputed=include_disputed,
    )


async def read_head(db: AsyncSession, legacy_id: UUID) -> int:
    """The legacy's change-log head (0 when nothing was ever noted).

    Read it BEFORE computing a view: a change that commits in between is then
    re-sent on the next sync rather than missed.
    """
    version = (
        await db.execute(
            select(WorldHead.version).where(WorldHead.legacy_id == legacy_id)
        )
    ).scalar_one_or_none()
    return int(version or 0)


def view_digest(view: WorldView, *, include_disputed: bool) -> str:
    """A stable digest of what the caller can see (design D5).

    Covers the legacy header, viewer and every collection, in their fixed
    order, plus the effective ``include`` setting. It excludes the cursor, the
    mode and ``present``, and does not depend on the change-log version, so a
    change the caller cannot see leaves it untouched. 22 characters of
    base64url (128 bits of SHA-256).
    """
    hasher = hashlib.sha256()
    hasher.update(b"world-view/v1\ninclude=%d\n" % int(include_disputed))
    hasher.update(view.model_dump_json(include=set(WorldView.model_fields)).encode())
    return base64.urlsafe_b64encode(hasher.digest()[:16]).rstrip(b"=").decode("ascii")


def etag_for(digest: str) -> str:
    """The weak entity tag for a view digest."""
    return f'W/"{digest}"'


def etag_matches(if_none_match: str | None, digest: str) -> bool:
    """Whether an ``If-None-Match`` header names this view (weak comparison)."""
    if not if_none_match:
        return False
    for candidate in if_none_match.split(","):
        candidate = candidate.strip()
        if candidate == "*":
            return True
        if candidate.removeprefix("W/") == f'"{digest}"':
            return True
    return False


@dataclass
class ChangedIds:
    """Identifiers named in the change log after a cursor, as the caller sees them.

    Only rows addressed to everyone, or to this caller, are collected.
    ``membership_changed`` is set when a row addressed to the caller says their
    own membership changed (their role, or joining or leaving).
    """

    nodes: set[UUID] = field(default_factory=set)
    claims: set[UUID] = field(default_factory=set)
    stories: set[UUID] = field(default_factory=set)
    users: set[UUID] = field(default_factory=set)
    membership_changed: bool = False


# Change-log ref types that name an item of the matching snapshot collection.
_COLLECTION_OF_REF = {
    "node": "nodes",
    "claim": "claims",
    "story": "stories",
    "user": "users",
}


async def oldest_retained_version(db: AsyncSession, legacy_id: UUID) -> int | None:
    """The lowest version still in the legacy's log (None when it is empty)."""
    return (
        await db.execute(
            select(func.min(WorldChange.version)).where(
                WorldChange.legacy_id == legacy_id
            )
        )
    ).scalar_one()


async def changes_since(
    db: AsyncSession, access: KnowledgeAccess, version: int
) -> ChangedIds:
    """What the log names after *version* that this caller may be told about."""
    rows = await db.execute(
        select(
            WorldChange.ref_type,
            WorldChange.ref_id,
            WorldChange.audience_user_id,
        ).where(
            WorldChange.legacy_id == access.legacy_id,
            WorldChange.version > version,
            or_(
                WorldChange.audience_user_id.is_(None),
                WorldChange.audience_user_id == access.user_id,
            ),
        )
    )
    changed = ChangedIds()
    for ref_type, ref_id, audience in rows.all():
        if ref_type == "member":
            if audience == access.user_id:
                changed.membership_changed = True
        elif ref_id is not None and ref_type in _COLLECTION_OF_REF:
            getattr(changed, _COLLECTION_OF_REF[ref_type]).add(ref_id)
        # legacy.updated needs no id (the header is always current); state
        # changes are not part of the snapshot.
    return changed


@dataclass(frozen=True)
class SyncPlan:
    """How to answer a ``since`` request: a delta from ``changed``, or full."""

    changed: ChangedIds | None
    fallback: str | None = None


async def plan_sync(
    db: AsyncSession,
    access: KnowledgeAccess,
    since: str,
    *,
    include_disputed: bool,
    head: int,
) -> SyncPlan:
    """Decide between a delta and a full snapshot for a ``since`` cursor.

    A full snapshot (``fallback`` names why, for telemetry only) is answered when
    the cursor is unusable (unreadable, tampered, another user's or legacy's),
    was issued with a different ``include``, is ahead of the log (a restored
    database), is older than the retained log, or predates a membership change
    addressed to the caller. ``include_disputed`` is the effective setting.
    """
    cursor = decode_cursor(since, legacy_id=access.legacy_id, user_id=access.user_id)
    if cursor is None:
        return SyncPlan(None, "unusable_cursor")
    if cursor.include_disputed != include_disputed:
        return SyncPlan(None, "include_changed")
    if cursor.version > head:
        return SyncPlan(None, "ahead_of_log")
    oldest = await oldest_retained_version(db, access.legacy_id)
    if oldest is not None and cursor.version < oldest - 1:
        return SyncPlan(None, "older_than_log")
    changed = await changes_since(db, access, cursor.version)
    if changed.membership_changed:
        return SyncPlan(None, "membership_changed")
    return SyncPlan(changed)


def build_delta(view: WorldView, changed: ChangedIds, *, cursor: str) -> WorldSnapshot:
    """The delta answer: items the log names that the caller can see now.

    *view* is the caller's current full view, so an item named in the log that
    the caller cannot see (deleted or hidden) is simply absent, and so is
    anything the log never named. Each included claim brings the entities,
    stories and users it refers to, and each included story its author, so a
    client that never held them can still resolve every reference. ``present``
    lists every identifier currently visible; the client drops what it holds
    that is not in it. The legacy header and viewer are always current.
    """
    claims = [c for c in view.claims if c.id in changed.claims]
    node_ids = set(changed.nodes)
    story_ids = set(changed.stories)
    user_ids = set(changed.users)
    for claim in claims:
        node_ids.add(claim.subject_node_id)
        if claim.object_node_id:
            node_ids.add(claim.object_node_id)
        story_ids.update(e.story_id for e in claim.evidence)
        user_ids.update(claim.confirmed_by)
        if claim.source.asserted_by:
            user_ids.add(claim.source.asserted_by)
    stories = [s for s in view.stories if s.id in story_ids]
    user_ids.update(s.author_id for s in stories)
    return WorldSnapshot(
        mode="delta",
        cursor=cursor,
        legacy=view.legacy,
        viewer=view.viewer,
        nodes=[n for n in view.nodes if n.id in node_ids],
        claims=claims,
        stories=stories,
        users=[u for u in view.users if u.id in user_ids],
        present=WorldPresent(
            nodes=[n.id for n in view.nodes],
            claims=[c.id for c in view.claims],
            stories=[s.id for s in view.stories],
            users=[u.id for u in view.users],
        ),
    )


@dataclass(frozen=True)
class WorldRead:
    """The outcome of a World read, ready for the route to send."""

    mode: Literal["full", "delta", "not_modified"]
    etag: str
    body: bytes  # empty when not modified
    snapshot: WorldSnapshot | None  # None when not modified


def effective_include_disputed(access: KnowledgeAccess, include_disputed: bool) -> bool:
    """Disputed claims are returned only to reviewers who ask for them."""
    return include_disputed and access.can_review


async def compute_world_view(
    db: AsyncSession, access: KnowledgeAccess, *, include_disputed: bool = False
) -> WorldView:
    """The caller's current view of the legacy: all collections, in fixed order.

    ``include_disputed`` is honored for reviewers only (see
    ``effective_include_disputed``), so a caller cannot widen their own view.
    """
    include_disputed = effective_include_disputed(access, include_disputed)
    legacy_id = access.legacy_id
    statuses = _statuses_in_scope(access, None, detail=include_disputed)

    # 1. The legacy header.
    legacy_name = (
        await db.execute(select(Legacy.name).where(Legacy.id == legacy_id))
    ).scalar_one()

    # 2. Visible claims, oldest first.
    claim_query = (
        select(KgClaim)
        .where(*_visible_claims_where(access, statuses))
        .order_by(KgClaim.created_at, KgClaim.id)
    )
    if not include_disputed:
        # An entity whose existence is disputed leaves with its claims, whether
        # it is the subject or the object (so no reference is left dangling).
        for node_column in (KgClaim.subject_node_id, KgClaim.object_node_id):
            disputed_identity = aliased(KgClaim)
            claim_query = claim_query.where(
                ~(
                    select(disputed_identity.id)
                    .where(
                        disputed_identity.subject_node_id == node_column,
                        disputed_identity.predicate == IDENTITY_PREDICATE,
                        disputed_identity.status == "disputed",
                    )
                    .exists()
                )
            )
    claims = list((await db.execute(claim_query)).scalars().all())

    # 3. Readable evidence for those claims (story id order within a claim).
    evidence: dict[UUID, list[WorldEvidence]] = defaultdict(list)
    for claim_id, story_id, role in (
        await db.execute(
            _readable_evidence(
                access,
                KgClaimEvidence.claim_id,
                KgClaimEvidence.story_id,
                KgClaimEvidence.role,
            )
            .join(KgClaim, KgClaim.id == KgClaimEvidence.claim_id)
            .where(KgClaim.legacy_id == legacy_id, KgClaim.status.in_(statuses))
            .order_by(KgClaimEvidence.claim_id, KgClaimEvidence.story_id)
        )
    ).all():
        evidence[claim_id].append(
            WorldEvidence(story_id=story_id, role=cast(EvidenceRole, role))
        )
    # A claim whose evidence vanished between the two queries is not visible.
    claims = [c for c in claims if evidence.get(c.id)]
    status_of = {c.id: c.status for c in claims}

    # 4. Readable stories of this legacy.
    stories = [
        WorldStory(
            id=row.id,
            title=row.title,
            author_id=row.author_id,
            visibility=cast(StoryVisibility, row.visibility),
            status=cast(StoryStatus, row.status),
            created_at=row.created_at,
        )
        for row in (
            await db.execute(
                select(
                    Story.id,
                    Story.title,
                    Story.author_id,
                    Story.visibility,
                    Story.status,
                    Story.created_at,
                )
                .join(
                    StoryLegacy,
                    and_(
                        StoryLegacy.story_id == Story.id,
                        StoryLegacy.legacy_id == legacy_id,
                    ),
                )
                .where(*readable_story_filters(access))
                .order_by(Story.created_at, Story.id)
            )
        ).all()
    ]

    # 5. Entities named by a returned claim (this legacy's rows, filtered here).
    referenced = {c.subject_node_id for c in claims} | {
        c.object_node_id for c in claims if c.object_node_id
    }
    node_rows = [
        n
        for n in (
            await db.execute(
                select(KgNode)
                .where(KgNode.legacy_id == legacy_id)
                .order_by(KgNode.name_key, KgNode.id)
            )
        )
        .scalars()
        .all()
        if n.id in referenced
    ]
    subject_node_id = next((n.id for n in node_rows if n.person_id is not None), None)

    # 6. The caller's own marks and the confirming members.
    my_marks: dict[UUID, MarkValue] = {}
    confirmers: dict[UUID, list[UUID]] = defaultdict(list)
    for claim_id, user_id, vote in (
        await db.execute(
            select(KgClaimVote.claim_id, KgClaimVote.user_id, KgClaimVote.vote)
            .join(KgClaim, KgClaim.id == KgClaimVote.claim_id)
            .where(
                KgClaim.legacy_id == legacy_id,
                or_(
                    KgClaimVote.user_id == access.user_id,
                    and_(
                        KgClaimVote.vote == VOTE_CONFIRM,
                        KgClaim.status == "confirmed",
                    ),
                ),
            )
            .order_by(KgClaimVote.claim_id, KgClaimVote.created_at, KgClaimVote.user_id)
        )
    ).all():
        if claim_id not in status_of:
            continue
        if user_id == access.user_id:
            my_marks[claim_id] = cast(MarkValue, vote)
        if vote == VOTE_CONFIRM and status_of[claim_id] == "confirmed":
            confirmers[claim_id].append(user_id)

    world_claims = [
        WorldClaim(
            id=c.id,
            subject_node_id=c.subject_node_id,
            predicate=c.predicate,
            object_node_id=c.object_node_id,
            object_value=c.object_value,
            qualifier=c.qualifier,
            status=cast(ClaimStatus, c.status),
            source=WorldClaimSource(
                kind=cast(ClaimSourceKind, c.source_kind),
                model_id=c.model_id,
                confidence=c.confidence,
                asserted_at=c.created_at,
                asserted_by=c.asserted_by_user_id,
            ),
            evidence=evidence[c.id],
            confirmed_by=confirmers.get(c.id, []),
            my_mark=my_marks.get(c.id),
        )
        for c in claims
    ]

    # 7. Every user any returned item refers to.
    user_ids = {s.author_id for s in stories}
    for c in world_claims:
        user_ids.update(c.confirmed_by)
        if c.source.asserted_by:
            user_ids.add(c.source.asserted_by)
    users = [
        WorldUser(id=uid, name=name)
        for uid, name in (
            await db.execute(
                select(User.id, User.name)
                .where(User.id.in_(user_ids))
                .order_by(User.name, User.id)
            )
        ).all()
    ]

    return WorldView(
        legacy=WorldLegacy(
            id=legacy_id, name=legacy_name, subject_node_id=subject_node_id
        ),
        viewer=WorldViewer(
            role=cast(MemberRole, access.role), can_review=access.can_review
        ),
        nodes=[
            WorldNode(
                id=n.id,
                type=cast(NodeType, n.type),
                name=n.name,
                created_at=n.created_at,
            )
            for n in node_rows
        ],
        claims=world_claims,
        stories=stories,
        users=users,
    )


async def read_world(
    db: AsyncSession,
    access: KnowledgeAccess,
    *,
    include_disputed: bool = False,
    since: str | None = None,
    if_none_match: str | None = None,
) -> WorldRead:
    """Answer a World read: 304, a delta from ``since``, or a full snapshot.

    The entity tag is always the digest of the caller's full current view, also
    on a delta (a client that applied it holds exactly that view). A matching
    ``If-None-Match`` answers 304 whether or not ``since`` is given; without a
    match, ``since`` selects the delta unless ``plan_sync`` falls back to full.
    """
    started = time.perf_counter()
    with tracer.start_as_current_span("world.snapshot.read") as span:
        span.set_attribute("legacy_id", str(access.legacy_id))
        include_disputed = effective_include_disputed(access, include_disputed)
        # Head first, then the view: see read_head.
        head = await read_head(db, access.legacy_id)
        view = await compute_world_view(db, access, include_disputed=include_disputed)
        digest = view_digest(view, include_disputed=include_disputed)
        etag = etag_for(digest)
        cursor = issue_cursor(access, include_disputed=include_disputed, version=head)

        fallback: str | None = None
        snapshot: WorldSnapshot | None = None
        if etag_matches(if_none_match, digest):
            result = WorldRead("not_modified", etag, b"", None)
        else:
            if since is not None:
                plan = await plan_sync(
                    db, access, since, include_disputed=include_disputed, head=head
                )
                fallback = plan.fallback
                if plan.changed is not None:
                    snapshot = build_delta(view, plan.changed, cursor=cursor)
            if snapshot is None:
                snapshot = WorldSnapshot(mode="full", cursor=cursor, **dict(view))
            result = WorldRead(
                snapshot.mode,
                etag,
                snapshot.model_dump_json().encode("utf-8"),
                snapshot,
            )
        if fallback:
            span.set_attribute("fallback", fallback)
        _record(span, access, result, started, view, fallback=fallback)
    return result


def _record(
    span: trace.Span,
    access: KnowledgeAccess,
    result: WorldRead,
    started: float,
    view: WorldView,
    *,
    fallback: str | None = None,
) -> None:
    """Span attributes, metrics and the ``world.snapshot.served`` log event."""
    snapshot = result.snapshot
    counts = {
        "nodes": len((snapshot or view).nodes),
        "claims": len((snapshot or view).claims),
        "stories": len((snapshot or view).stories),
        "users": len((snapshot or view).users),
    }
    span.set_attribute("mode", result.mode)
    for name, count in counts.items():
        span.set_attribute(f"items.{name}", count)
    span.set_attribute("bytes", len(result.body))
    WORLD_SNAPSHOT_DURATION.labels(mode=result.mode).observe(
        time.perf_counter() - started
    )
    if result.mode != "not_modified":
        WORLD_SNAPSHOT_BYTES.observe(len(result.body))
    logger.info(
        "world.snapshot.served",
        extra={
            "legacy_id": str(access.legacy_id),
            "user_id": str(access.user_id),
            "mode": result.mode,
            "fallback": fallback,
            "bytes": len(result.body),
            **{f"{k}_count": v for k, v in counts.items()},
        },
    )
