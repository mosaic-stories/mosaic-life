"""Queue a job in the caller's transaction.

``enqueue`` never commits: the job exists only if the caller's change does. A
job with a ``dedupe_key`` is inserted with ``ON CONFLICT DO NOTHING`` against
the partial unique index, so two transactions racing on one key both get the
same job (the second waits for the first to commit). See the ``page-to-story``
OpenSpec change (D1).
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.job import DEDUPE_KEY_MAX_LENGTH, STATUS_QUEUED, Job
from .registry import check_priority, get_kind


class JobEnqueueError(ValueError):
    """The arguments do not fit the kind."""


def _validate_payload(
    model: type[BaseModel], payload: BaseModel | Mapping[str, Any]
) -> dict[str, Any]:
    """Validate with the kind's model; raises ``pydantic.ValidationError``."""
    data = payload.model_dump() if isinstance(payload, BaseModel) else dict(payload)
    return model.model_validate(data).model_dump(mode="json")


async def enqueue(
    db: AsyncSession,
    kind: str,
    payload: BaseModel | Mapping[str, Any],
    *,
    user_id: UUID | None,
    legacy_id: UUID | None = None,
    dedupe_key: str | None = None,
    run_after: datetime | None = None,
    priority: int | None = None,
) -> Job:
    """Queue a job of ``kind`` in ``db``'s transaction and return it.

    The payload is validated by the kind's payload model (a
    ``pydantic.ValidationError`` propagates). ``priority`` overrides the kind's.
    ``run_after`` defaults to the database's ``now()``. When ``dedupe_key`` is
    set and a job with that key exists, that job is returned unchanged.
    Periodic kinds take no user.
    """
    spec = get_kind(kind)
    if spec.periodic and user_id is not None:
        raise JobEnqueueError(f"periodic job {kind!r} takes no user")
    if dedupe_key is not None and not 0 < len(dedupe_key) <= DEDUPE_KEY_MAX_LENGTH:
        raise JobEnqueueError(
            f"dedupe_key must be 1 to {DEDUPE_KEY_MAX_LENGTH} characters"
        )
    if priority is not None:
        try:
            check_priority(priority)
        except ValueError as exc:
            raise JobEnqueueError(str(exc)) from exc

    values: dict[str, Any] = {
        "id": uuid4(),
        "kind": kind,
        "status": STATUS_QUEUED,
        "priority": spec.priority if priority is None else priority,
        "payload": _validate_payload(spec.payload_model, payload),
        "attempts": 0,
        "max_attempts": spec.max_attempts,
        "reschedules": 0,
        "user_id": user_id,
        "legacy_id": legacy_id,
        "dedupe_key": dedupe_key,
    }
    if run_after is not None:
        values["run_after"] = run_after

    if dedupe_key is None:
        job = Job(**values)
        db.add(job)
        return job

    existing = await _find_by_dedupe_key(db, dedupe_key)
    if existing is not None:
        return existing

    # Rows the caller added but has not flushed (the user or legacy this job
    # references) must reach the database before this statement does.
    await db.flush()
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = (
        insert(Job)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=["dedupe_key"],
            index_where=text("dedupe_key IS NOT NULL"),
        )
        .returning(Job.id)
    )
    inserted = (await db.execute(stmt)).scalar_one_or_none()
    job_or_none = (
        await db.get(Job, inserted)
        if inserted is not None
        else await _find_by_dedupe_key(db, dedupe_key)
    )
    if job_or_none is None:  # pragma: no cover - the conflicting row vanished
        raise RuntimeError(f"job with dedupe_key {dedupe_key!r} disappeared")
    return job_or_none


async def _find_by_dedupe_key(db: AsyncSession, dedupe_key: str) -> Job | None:
    result = await db.execute(select(Job).where(Job.dedupe_key == dedupe_key))
    return result.scalar_one_or_none()
