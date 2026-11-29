"""App state: JSON documents a registered app keeps per legacy.

A document is ``shared`` (every member reads it, role ``advocate`` and above
writes it) or ``me`` (private to its owner, who alone reads and writes it).
The server never interprets a value. Writes are optimistic: a document carries
a version that rises on every write, and a caller can state the version it
read. See the ``world-api-foundation`` OpenSpec change (D7).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from opentelemetry import trace
from sqlalchemy import ColumnElement, and_, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.app_state import AppRegistration, AppState
from ..observability.metrics import WORLD_STATE_WRITES
from .knowledge_read import KnowledgeAccess
from .legacy import ROLE_LEVELS
from .world_changes import note_change

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.app_state")

Scope = Literal["shared", "me"]

MAX_VALUE_BYTES = 64 * 1024
MAX_DOCUMENTS = 100
SHARED_WRITE_ROLE = "advocate"


class AppNotRegistered(LookupError):
    """The app id names no registered app."""


class StateNotFound(LookupError):
    """No document exists under the key."""


class SharedWriteForbidden(PermissionError):
    """The caller's role cannot write shared documents."""


class VersionConflict(Exception):
    """A precondition failed: stale version, or create-only on an existing key."""

    def __init__(self, current_version: int | None) -> None:
        super().__init__("Version precondition failed")
        self.current_version = current_version


class ValueTooLarge(ValueError):
    """The serialized value exceeds ``MAX_VALUE_BYTES``."""


class DocumentLimitReached(Exception):
    """The app already holds ``MAX_DOCUMENTS`` for this legacy and owner."""


@dataclass(frozen=True)
class StateMeta:
    scope: Scope
    key: str
    version: int
    updated_at: datetime


@dataclass(frozen=True)
class StateDocument:
    scope: Scope
    key: str
    value: Any
    version: int
    updated_at: datetime
    created: bool = False


def _owner(access: KnowledgeAccess, scope: Scope) -> UUID | None:
    return None if scope == "shared" else access.user_id


def _owner_clause(owner: UUID | None) -> ColumnElement[bool]:
    return AppState.user_id.is_(None) if owner is None else AppState.user_id == owner


def _match(
    access: KnowledgeAccess, app_id: str, scope: Scope, key: str
) -> ColumnElement[bool]:
    return and_(
        AppState.app_id == app_id,
        AppState.legacy_id == access.legacy_id,
        _owner_clause(_owner(access, scope)),
        AppState.key == key,
    )


def _scope_of(row: AppState) -> Scope:
    return "shared" if row.user_id is None else "me"


async def _require_app(db: AsyncSession, app_id: str) -> None:
    if await db.get(AppRegistration, app_id) is None:
        raise AppNotRegistered(app_id)


def _require_writable(access: KnowledgeAccess, scope: Scope) -> None:
    if (
        scope == "shared"
        and ROLE_LEVELS.get(access.role, 0) < ROLE_LEVELS[SHARED_WRITE_ROLE]
    ):
        raise SharedWriteForbidden(access.role)


def _note_state_change(
    db: AsyncSession, access: KnowledgeAccess, app_id: str, scope: Scope, key: str
) -> None:
    """Note ``state.updated`` for a write or removal; call it before the commit.

    ``ref_key`` is ``"{app_id}:{scope}:{key}"``. App ids and scopes hold no
    colon, so ``ref_key.split(":", 2)`` recovers all three (keys may contain
    colons). A private document is addressed to its owner alone; a shared one
    to every member.
    """
    note_change(
        db,
        access.legacy_id,
        "state.updated",
        "state",
        ref_key=f"{app_id}:{scope}:{key}",
        audience_user_id=_owner(access, scope),
    )


def _record(scope: Scope, outcome: str) -> None:
    WORLD_STATE_WRITES.labels(scope=scope, outcome=outcome).inc()


async def list_state(
    db: AsyncSession, access: KnowledgeAccess, app_id: str
) -> list[StateMeta]:
    """Every shared document and the caller's own private ones; no values."""
    with tracer.start_as_current_span("world.state.read") as span:
        span.set_attribute("app_id", app_id)
        span.set_attribute("scope", "all")
        await _require_app(db, app_id)
        rows = await db.execute(
            select(AppState)
            .where(
                AppState.app_id == app_id,
                AppState.legacy_id == access.legacy_id,
                (AppState.user_id.is_(None)) | (AppState.user_id == access.user_id),
            )
            .order_by(AppState.key, AppState.user_id.is_(None).desc())
        )
        items = [
            StateMeta(_scope_of(r), r.key, r.version, r.updated_at)
            for r in rows.scalars()
        ]
        span.set_attribute("outcome", "ok")
        return items


async def read_state(
    db: AsyncSession, access: KnowledgeAccess, app_id: str, scope: Scope, key: str
) -> StateDocument:
    """Return one document, or raise ``StateNotFound``."""
    with tracer.start_as_current_span("world.state.read") as span:
        span.set_attribute("app_id", app_id)
        span.set_attribute("scope", scope)
        await _require_app(db, app_id)
        row = await db.scalar(
            select(AppState).where(_match(access, app_id, scope, key))
        )
        if row is None:
            span.set_attribute("outcome", "not_found")
            raise StateNotFound(key)
        span.set_attribute("outcome", "ok")
        return StateDocument(scope, key, row.value, row.version, row.updated_at)


async def write_state(
    db: AsyncSession,
    access: KnowledgeAccess,
    app_id: str,
    scope: Scope,
    key: str,
    value: Any,
    *,
    if_match: int | None = None,
    create_only: bool = False,
) -> StateDocument:
    """Create or replace a document and commit.

    ``if_match`` is the version the caller read; a different stored version, or
    no document, raises ``VersionConflict``. ``create_only`` raises it when the
    key already exists. Two writers at the same version cannot both succeed: the
    replace is a compare-and-set on the version.
    """
    with tracer.start_as_current_span("world.state.write") as span:
        span.set_attribute("app_id", app_id)
        span.set_attribute("scope", scope)
        outcome = "error"
        try:
            outcome, doc = await _write(
                db, access, app_id, scope, key, value, if_match, create_only
            )
        except AppNotRegistered:
            outcome = "unknown_app"
            raise
        except SharedWriteForbidden:
            outcome = "forbidden"
            raise
        except VersionConflict:
            outcome = "conflict"
            raise
        except ValueTooLarge:
            outcome = "too_large"
            raise
        except DocumentLimitReached:
            outcome = "limit_reached"
            raise
        finally:
            span.set_attribute("outcome", outcome)
            _record(scope, outcome)
        logger.info(
            "world.state.written",
            extra={
                "legacy_id": str(access.legacy_id),
                "user_id": str(access.user_id),
                "app_id": app_id,
                "scope": scope,
                "key": key,
                "version": doc.version,
                "outcome": outcome,
            },
        )
        return doc


async def _write(
    db: AsyncSession,
    access: KnowledgeAccess,
    app_id: str,
    scope: Scope,
    key: str,
    value: Any,
    if_match: int | None,
    create_only: bool,
) -> tuple[str, StateDocument]:
    await _require_app(db, app_id)
    _require_writable(access, scope)
    size = len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())
    if size > MAX_VALUE_BYTES:
        raise ValueTooLarge(size)

    owner = _owner(access, scope)
    now = datetime.now(timezone.utc)
    existing = await db.scalar(
        select(AppState).where(_match(access, app_id, scope, key))
    )

    if existing is None:
        if if_match is not None:
            raise VersionConflict(None)
        held = await db.scalar(
            select(func.count())
            .select_from(AppState)
            .where(
                AppState.app_id == app_id,
                AppState.legacy_id == access.legacy_id,
                _owner_clause(owner),
            )
        )
        if (held or 0) >= MAX_DOCUMENTS:
            raise DocumentLimitReached()
        row = AppState(
            app_id=app_id,
            legacy_id=access.legacy_id,
            user_id=owner,
            key=key,
            value=value,
            version=1,
            updated_by_user_id=access.user_id,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        _note_state_change(db, access, app_id, scope, key)
        try:
            await db.commit()
        except IntegrityError:
            # A concurrent writer created the key first.
            await db.rollback()
            raise VersionConflict(None) from None
        return "created", StateDocument(scope, key, value, 1, now, created=True)

    current = existing.version
    if create_only or (if_match is not None and if_match != current):
        raise VersionConflict(current)
    result = await db.execute(
        update(AppState)
        .where(AppState.id == existing.id, AppState.version == current)
        .values(
            value=value,
            version=current + 1,
            updated_by_user_id=access.user_id,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        await db.rollback()
        raise VersionConflict(None)
    _note_state_change(db, access, app_id, scope, key)
    await db.commit()
    db.expire(existing)  # the UPDATE bypassed the identity map
    return "replaced", StateDocument(scope, key, value, current + 1, now)


async def remove_state(
    db: AsyncSession, access: KnowledgeAccess, app_id: str, scope: Scope, key: str
) -> None:
    """Delete a document and commit, or raise ``StateNotFound``."""
    with tracer.start_as_current_span("world.state.write") as span:
        span.set_attribute("app_id", app_id)
        span.set_attribute("scope", scope)
        outcome = "error"
        try:
            await _require_app(db, app_id)
            _require_writable(access, scope)
            result = await db.execute(
                delete(AppState)
                .where(_match(access, app_id, scope, key))
                .execution_options(synchronize_session=False)
            )
            if result.rowcount == 0:  # type: ignore[attr-defined]
                await db.rollback()
                outcome = "not_found"
                raise StateNotFound(key)
            _note_state_change(db, access, app_id, scope, key)
            await db.commit()
            outcome = "removed"
        except AppNotRegistered:
            outcome = "unknown_app"
            raise
        except SharedWriteForbidden:
            outcome = "forbidden"
            raise
        finally:
            span.set_attribute("outcome", outcome)
            _record(scope, outcome)
        logger.info(
            "world.state.written",
            extra={
                "legacy_id": str(access.legacy_id),
                "user_id": str(access.user_id),
                "app_id": app_id,
                "scope": scope,
                "key": key,
                "outcome": outcome,
            },
        )
