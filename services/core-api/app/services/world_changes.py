"""World change log: note a change on a session, record it at commit.

Code that makes a change calls :func:`note_change` next to the write. When the
session commits, a hook advances the head of each affected legacy by one, in
legacy-id order, and writes the noted rows with that version, inside the same
transaction. The head row stays locked only from that statement to the commit,
so readers never see version N before every lower version, and a rollback
leaves nothing behind. See the ``world-api-foundation`` OpenSpec change (D1).

The hook listens on the sync ``Session`` class, which every ``AsyncSession``
(request, background and test sessions alike) runs on.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from collections import Counter as _Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from opentelemetry import trace
from sqlalchemy import event
from sqlalchemy import insert as sa_insert
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from ..models.world import REF_TYPES, WorldChange, WorldHead
from ..observability.metrics import WORLD_CHANGES

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.world_changes")

# Session.info keys.
_NOTED = "world_changes.noted"
_APPENDED = "world_changes.appended"


@dataclass(frozen=True)
class NotedChange:
    """A change waiting for its commit."""

    legacy_id: UUID
    kind: str
    ref_type: str
    ref_id: UUID | None = None
    ref_key: str | None = None
    audience_user_id: UUID | None = None


def note_change(
    session: AsyncSession | Session,
    legacy_id: UUID,
    kind: str,
    ref_type: str,
    ref_id: UUID | None = None,
    ref_key: str | None = None,
    audience_user_id: UUID | None = None,
) -> None:
    """Note that something changed in a legacy; recorded when *session* commits.

    ``kind`` names the change (``claim.confirmed``, ``story.updated``);
    ``ref_type`` and ``ref_id`` say which thing it was. Set ``audience_user_id``
    only for changes that one member alone may see. Noting the same change
    twice in one transaction records it once.
    """
    if ref_type not in REF_TYPES:
        raise ValueError(f"unknown world change ref_type: {ref_type!r}")
    noted: list[NotedChange] = session.info.setdefault(_NOTED, [])
    change = NotedChange(legacy_id, kind, ref_type, ref_id, ref_key, audience_user_id)
    if change not in noted:
        noted.append(change)


def noted_changes(session: AsyncSession | Session) -> list[NotedChange]:
    """The changes noted on *session* and not yet committed."""
    return list(session.info.get(_NOTED, ()))


def discard_noted_changes(
    session: AsyncSession | Session, legacy_ids: Iterable[UUID]
) -> None:
    """Drop the changes noted for legacies that are deleted in this transaction.

    A change noted for a legacy that no longer exists would fail the head
    upsert at commit (foreign key); the legacy's log goes with it anyway.
    """
    doomed = set(legacy_ids)
    if not doomed or _NOTED not in session.info:
        return
    session.info[_NOTED] = [
        c for c in session.info[_NOTED] if c.legacy_id not in doomed
    ]


async def note_story_fanout(
    session: AsyncSession,
    story_id: UUID,
    legacy_ids: Iterable[UUID],
    story_kind: str,
) -> None:
    """Note a story change and everything the story evidences (design D2).

    For each legacy in *legacy_ids* this notes ``story_kind`` for the story,
    then ``claim.updated`` and ``node.updated`` for the claims and entities the
    story evidences there (``knowledge.note_story_evidence_changed``). Call it
    BEFORE the evidence rows are deleted, with every legacy the change affects
    (old and new associations). Evidence written in the same transaction is only
    found once flushed.
    """
    # Imported here: knowledge.py imports this module.
    from .knowledge import note_story_evidence_changed

    legacies = sorted(set(legacy_ids), key=str)
    for legacy_id in legacies:
        note_change(session, legacy_id, story_kind, "story", story_id)
    if legacies:
        await note_story_evidence_changed(session, story_id, legacies)


def _advance_head(session: Session, legacy_id: UUID) -> int:
    """Increment a legacy's head (creating it at 1) and return the new version."""
    insert = (
        postgresql.insert
        if session.get_bind().dialect.name == "postgresql"
        else sqlite.insert
    )
    stmt = (
        insert(WorldHead)
        .values(legacy_id=legacy_id, version=1)
        .on_conflict_do_update(
            index_elements=[WorldHead.legacy_id],
            set_={"version": WorldHead.version + 1},
        )
        .returning(WorldHead.version)
    )
    return int(session.execute(stmt).scalar_one())


def _before_commit(session: Session) -> None:
    noted: list[NotedChange] = session.info.pop(_NOTED, [])
    if not noted:
        return
    # Pending objects may be the legacy or user the rows refer to.
    session.flush()
    by_legacy: dict[UUID, list[NotedChange]] = {}
    for change in noted:
        by_legacy.setdefault(change.legacy_id, []).append(change)
    now = datetime.now(timezone.utc)
    appended: list[tuple[UUID, int, _Counter[str]]] = session.info.setdefault(
        _APPENDED, []
    )
    for legacy_id in sorted(by_legacy):
        changes = by_legacy[legacy_id]
        with tracer.start_as_current_span("world.changes.append") as span:
            version = _advance_head(session, legacy_id)
            session.execute(
                sa_insert(WorldChange),
                [
                    {
                        "legacy_id": legacy_id,
                        "version": version,
                        "kind": c.kind,
                        "ref_type": c.ref_type,
                        "ref_id": c.ref_id,
                        "ref_key": c.ref_key,
                        "audience_user_id": c.audience_user_id,
                        "occurred_at": now,
                    }
                    for c in changes
                ],
            )
            span.set_attribute("legacy_id", str(legacy_id))
            span.set_attribute("rows", len(changes))
            span.set_attribute("version", version)
        appended.append((legacy_id, version, _Counter(c.kind for c in changes)))


def _after_commit(session: Session) -> None:
    appended: list[tuple[UUID, int, _Counter[str]]] = session.info.pop(_APPENDED, [])
    for legacy_id, version, kinds in appended:
        for kind, count in kinds.items():
            WORLD_CHANGES.labels(kind=kind).inc(count)
        logger.info(
            "world.changes.appended",
            extra={
                "legacy_id": str(legacy_id),
                "rows": sum(kinds.values()),
                "version": version,
                "kinds": sorted(kinds),
            },
        )


def _after_rollback(session: Session) -> None:
    session.info.pop(_NOTED, None)
    session.info.pop(_APPENDED, None)


_HOOKS: tuple[tuple[str, Any], ...] = (
    ("before_commit", _before_commit),
    ("after_commit", _after_commit),
    ("after_rollback", _after_rollback),
)


def install_hooks() -> None:
    """Attach the commit hook to every session. Safe to call more than once."""
    for name, fn in _HOOKS:
        if not event.contains(Session, name, fn):
            event.listen(Session, name, fn)
