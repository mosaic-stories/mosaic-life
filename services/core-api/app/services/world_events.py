"""World event stream: transport.

Implements design D6 of the ``world-api-foundation`` change. Two parts:

* :class:`WorldEventWatcher`, one per process. While at least one stream is open
  it reads ``world_heads`` for the subscribed legacies every poll interval, each
  read in its own short-lived session, and wakes the subscribers of a legacy
  whose head advanced. It starts with the first subscriber and stops with the
  last.
* :func:`stream_events`, the byte stream for one subscriber: a ``retry`` hint,
  keep-alive comments, events from :func:`on_wake`, and an end at the lifetime
  with a reconnect hint. It never holds a database session between wake-ups.

:func:`on_wake` decides what one subscriber is told after a wake-up (or on a
resume with ``Last-Event-ID``); see its docstring for the rules.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from opentelemetry import trace
from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..database import get_async_session_factory
from ..models.world import WorldChange, WorldHead
from ..observability.metrics import (
    WORLD_EVENT_STREAMS,
    WORLD_EVENTS_SENT,
    WORLD_STREAM_REFUSALS,
)
from .knowledge_read import KnowledgeAccess, require_knowledge_access
from .world_cursor import decode_cursor, encode_cursor
from .world_snapshot import (
    compute_world_view,
    effective_include_disputed,
    oldest_retained_version,
    read_head,
    view_digest,
)

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("core-api.world_events")

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]
RefusalReason = Literal["user_limit", "process_limit"]

# Reconnect delay suggested to EventSource clients, in milliseconds.
RETRY_MS = 3000


@dataclass(frozen=True)
class ServerSentEvent:
    """One event on the wire. ``id`` is the cursor a client resumes from."""

    event: str
    data: str = "{}"
    id: str | None = None

    def encode(self) -> str:
        lines = []
        if self.id is not None:
            lines.append(f"id: {self.id}")
        lines.append(f"event: {self.event}")
        lines.extend(f"data: {line}" for line in self.data.splitlines() or [""])
        return "\n".join(lines) + "\n\n"


@dataclass(eq=False)
class Subscriber:
    """One open stream's standing, carried to :func:`on_wake`.

    ``observed_version`` is the newest ``world_heads`` version the transport has
    seen for this subscriber: the head when it connected, then the head of the
    last wake-up. ``last_event_id`` is the ``Last-Event-ID`` the client sent, or
    ``None`` on a first connection.
    """

    user_id: UUID
    legacy_id: UUID
    role: str
    can_review: bool
    last_event_id: str | None
    observed_version: int
    # What the subscriber asked to follow: disputed claims (reviewers only).
    include_disputed: bool = False
    # Evaluation state, set by establish_baseline or the first on_wake: the view
    # digest and change-log version the subscriber is known to be current at.
    digest: str | None = None
    evaluated_version: int = 0
    # The media this subscriber could read at the last evaluation, or None when
    # unknown (a resume): a removed item is named only if it was known here.
    media_ids: frozenset[UUID] | None = None
    wake: asyncio.Event = field(default_factory=asyncio.Event)


class CloseStream(Exception):
    """Raised by :func:`on_wake` to end the stream, e.g. membership was revoked."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class WorldEventWatcher:
    """Polls ``world_heads`` for subscribed legacies, only while streams are open."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        poll_interval: float,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.session = session_factory
        self._poll_interval = poll_interval
        self._sleep = sleep
        self._by_legacy: dict[UUID, set[Subscriber]] = {}
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None

    def stream_count(self) -> int:
        return sum(len(subs) for subs in self._by_legacy.values())

    def user_stream_count(self, user_id: UUID) -> int:
        return sum(
            1
            for subs in self._by_legacy.values()
            for sub in subs
            if sub.user_id == user_id
        )

    def refusal_reason(
        self, user_id: UUID, *, per_user: int, per_process: int
    ) -> RefusalReason | None:
        """Why one more stream for ``user_id`` would be refused, if it would."""
        if self.stream_count() >= per_process:
            return "process_limit"
        if self.user_stream_count(user_id) >= per_user:
            return "user_limit"
        return None

    async def read_head(self, legacy_id: UUID) -> int:
        """The legacy's current head version (0 before its first change)."""
        async with self.session() as session:
            version = await session.scalar(
                select(WorldHead.version).where(WorldHead.legacy_id == legacy_id)
            )
        return int(version or 0)

    def subscribe(self, subscriber: Subscriber) -> None:
        """Register a subscriber; the first one starts the polling task."""
        self._by_legacy.setdefault(subscriber.legacy_id, set()).add(subscriber)
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run())

    def unsubscribe(self, subscriber: Subscriber) -> None:
        """Remove a subscriber (idempotent); the last one stops the polling task."""
        subs = self._by_legacy.get(subscriber.legacy_id)
        if subs is None:
            return
        subs.discard(subscriber)
        if not subs:
            del self._by_legacy[subscriber.legacy_id]
        if not self._by_legacy and self._task is not None:
            self._task.cancel()
            self._task = None

    async def poll_once(self) -> None:
        """Read the subscribed heads once and wake subscribers behind them."""
        legacy_ids = list(self._by_legacy)
        if not legacy_ids:
            return
        async with self.session() as session:
            rows = (
                await session.execute(
                    select(WorldHead.legacy_id, WorldHead.version).where(
                        WorldHead.legacy_id.in_(legacy_ids)
                    )
                )
            ).all()
        for legacy_id, version in rows:
            for sub in list(self._by_legacy.get(legacy_id, ())):
                if version > sub.observed_version:
                    sub.observed_version = version
                    sub.wake.set()

    async def _run(self) -> None:
        while True:
            try:
                await self.poll_once()
            except Exception:  # keep watching; the next poll may succeed
                logger.warning("world.events.poll_failed", exc_info=True)
            await self._sleep(self._poll_interval)


_watcher: WorldEventWatcher | None = None


def get_watcher() -> WorldEventWatcher:
    """The process-wide watcher, created on first use."""
    global _watcher
    if _watcher is None:
        _watcher = WorldEventWatcher(
            get_async_session_factory(),
            poll_interval=get_settings().world_events_poll_interval_seconds,
        )
    return _watcher


def set_watcher(watcher: WorldEventWatcher | None) -> None:
    """Replace the process-wide watcher (tests)."""
    global _watcher
    _watcher = watcher


# More typed events than this collapse into one ``sync``.
MAX_TYPED_EVENTS = 20

_CLAIM_EVENTS = {"claim.proposed", "claim.confirmed", "claim.disputed"}
_MEDIA_EVENTS = {"media.created", "media.updated", "media.removed"}


def _cursor_for(
    sub: Subscriber, *, version: int, include_disputed: bool, digest: str
) -> str:
    return encode_cursor(
        legacy_id=sub.legacy_id,
        user_id=sub.user_id,
        version=version,
        include_disputed=include_disputed,
        digest=digest,
    )


def _event(name: str, cursor: str, ref: dict[str, str]) -> ServerSentEvent:
    return ServerSentEvent(name, sse_data({"ref": ref}), id=cursor)


async def _access(sub: Subscriber, db: AsyncSession) -> KnowledgeAccess:
    """The subscriber's standing now; raises CloseStream once they are removed."""
    try:
        return await require_knowledge_access(
            db, legacy_id=sub.legacy_id, user_id=sub.user_id
        )
    except HTTPException as refused:
        if refused.status_code == 403:
            raise CloseStream("membership_removed") from refused
        raise


async def establish_baseline(sub: Subscriber) -> None:
    """Record the view a first connection starts from (no ``Last-Event-ID``).

    Later wake-ups are compared with it, so a change the subscriber cannot see
    is never announced.
    """
    async with get_watcher().session() as db:
        access = await _access(sub, db)
        head = await read_head(db, sub.legacy_id)  # before the view, see read_head
        include = effective_include_disputed(access, sub.include_disputed)
        view = await compute_world_view(db, access, include_disputed=include)
    sub.digest = view_digest(view, include_disputed=include)
    sub.evaluated_version = head
    sub.media_ids = frozenset(m.id for m in view.media)
    sub.role, sub.can_review = access.role, access.can_review


async def _resume_point(
    sub: Subscriber, db: AsyncSession, include: bool, head: int
) -> bool:
    """Take the baseline from ``Last-Event-ID``; False when it cannot be used.

    The id is a cursor carrying the digest of the view the client last heard of
    (D5), so "did my view change while I was away" is an exact comparison. It is
    unusable when it is unreadable, another member's, issued for another
    ``include``, from an old stream without a digest, ahead of the log, or older
    than the retained log.
    """
    cursor = (
        decode_cursor(sub.last_event_id, legacy_id=sub.legacy_id, user_id=sub.user_id)
        if sub.last_event_id
        else None
    )
    if (
        cursor is None
        or cursor.digest is None
        or cursor.include_disputed != include
        or cursor.version > head
    ):
        return False
    oldest = await oldest_retained_version(db, sub.legacy_id)
    if oldest is not None and cursor.version < oldest - 1:
        return False
    sub.digest, sub.evaluated_version = cursor.digest, cursor.version
    return True


async def _log_between(
    db: AsyncSession, sub: Subscriber, low: int, high: int
) -> list[tuple[str, str, UUID | None, str | None, UUID | None]]:
    """Log rows in ``(low, high]`` addressed to everyone or to this subscriber."""
    rows = await db.execute(
        select(
            WorldChange.kind,
            WorldChange.ref_type,
            WorldChange.ref_id,
            WorldChange.ref_key,
            WorldChange.audience_user_id,
        )
        .where(
            WorldChange.legacy_id == sub.legacy_id,
            WorldChange.version > low,
            WorldChange.version <= high,
            or_(
                WorldChange.audience_user_id.is_(None),
                WorldChange.audience_user_id == sub.user_id,
            ),
        )
        .order_by(WorldChange.version, WorldChange.id)
    )
    return [(r[0], r[1], r[2], r[3], r[4]) for r in rows.all()]


async def on_wake(subscriber: Subscriber) -> list[ServerSentEvent]:
    """Decide what ``subscriber`` is told (design D5, D6).

    Called after each wake-up and, with ``Last-Event-ID``, once at connect. In
    one short-lived session it re-checks membership (a removed member closes the
    stream), refreshes role and review right, and compares the subscriber's view
    digest, computed with the ``include`` their snapshot uses, with the last one
    evaluated. Two kinds of events come out:

    * knowledge events, only when the digest changed: a typed event for each
      story, claim or media change since the last evaluation that is in the
      view now (story and media ``created`` win over ``updated``; a claim keeps
      its latest status event). ``media.removed`` names an item that is gone
      from the view, so it is typed only when the subscriber was known to read
      it at the last evaluation (never after a resume, which knows no media).
      Otherwise, one ``sync`` when the member's role or membership changed, when
      no typed event describes the change (something left the view, or only
      ``claim.updated``), or when there are more than 20;
    * ``state.updated`` for each app-state document change addressed to the
      subscriber, whatever the digest (app state is outside the view). A private
      document's rows are addressed to its owner, so other members' never reach
      this query.

    More than 20 state events collapse to one ``sync``. Every event carries the
    same id: a cursor at the version just evaluated, with the digest. The
    evaluated version and digest advance on every call, so a change the
    subscriber cannot see is never examined twice and never announced.
    """
    sub = subscriber
    async with get_watcher().session() as db:
        access = await _access(sub, db)
        head = await read_head(db, sub.legacy_id)
        include = effective_include_disputed(access, sub.include_disputed)
        usable = sub.digest is not None or await _resume_point(sub, db, include, head)
        # evaluated_version is read after _resume_point sets it from the cursor.
        rows = (
            await _log_between(db, sub, sub.evaluated_version, head) if usable else []
        )
        view = await compute_world_view(db, access, include_disputed=include)
    digest = view_digest(view, include_disputed=include)
    changed = digest != sub.digest
    role_changed = access.role != sub.role
    sub.role, sub.can_review = access.role, access.can_review
    known_media = sub.media_ids
    sub.media_ids = frozenset(m.id for m in view.media)
    sub.digest, sub.evaluated_version = digest, max(head, sub.evaluated_version)
    cursor = _cursor_for(sub, version=head, include_disputed=include, digest=digest)
    sync = ServerSentEvent("sync", id=cursor)
    if not usable:
        return [sync]

    needs_sync = changed and (
        role_changed or any(r[1] == "member" and r[4] == sub.user_id for r in rows)
    )
    typed: dict[tuple[str, UUID], str] = {}
    state: dict[str, dict[str, str]] = {}
    if changed and not needs_sync:
        story_ids = {s.id for s in view.stories}
        claim_ids = {c.id for c in view.claims}
        media_ids = sub.media_ids or frozenset()
        for kind, ref_type, ref_id, _key, _aud in rows:
            if ref_id is None:
                continue
            if ref_type == "story" and ref_id in story_ids:
                if kind == "story.created":
                    typed[("story", ref_id)] = "story.created"
                elif kind == "story.updated":
                    typed.setdefault(("story", ref_id), "story.updated")
            elif ref_type == "claim" and ref_id in claim_ids and kind in _CLAIM_EVENTS:
                typed[("claim", ref_id)] = kind
            elif ref_type == "media" and kind in _MEDIA_EVENTS:
                if kind == "media.removed":
                    if ref_id in (known_media or ()) and ref_id not in media_ids:
                        typed[("media", ref_id)] = kind
                    else:
                        typed.pop(("media", ref_id), None)
                elif ref_id in media_ids:
                    if kind == "media.created":
                        typed[("media", ref_id)] = kind
                    else:
                        typed.setdefault(("media", ref_id), kind)
        needs_sync = not typed
    for _kind, ref_type, _ref_id, ref_key, _aud in rows:
        parts = (ref_key or "").split(":", 2)
        if ref_type == "state" and len(parts) == 3:
            app, scope, key = parts
            ref = {"type": "state", "app": app, "scope": scope, "key": key}
            state[ref_key or ""] = ref
    if len(state) > MAX_TYPED_EVENTS:
        return [sync]
    if len(typed) > MAX_TYPED_EVENTS:
        needs_sync = True
    events = (
        [sync]
        if needs_sync
        else [
            _event(n, cursor, {"type": t, "id": str(i)}) for (t, i), n in typed.items()
        ]
    )
    return events + [_event("state.updated", cursor, ref) for ref in state.values()]


@dataclass(frozen=True)
class StreamConfig:
    heartbeat_seconds: float
    lifetime_seconds: float


class StreamSession:
    """Bookkeeping for one open stream. ``close`` is idempotent."""

    def __init__(self, watcher: WorldEventWatcher, subscriber: Subscriber) -> None:
        self.watcher = watcher
        self.subscriber = subscriber
        self.events_sent = 0
        self.closed = False
        self._started = time.monotonic()
        self._span = tracer.start_span("world.events.stream")
        WORLD_EVENT_STREAMS.inc()
        logger.info(
            "world.events.opened",
            extra={
                "legacy_id": str(subscriber.legacy_id),
                "user_id": str(subscriber.user_id),
                "resumed": subscriber.last_event_id is not None,
            },
        )

    def close(self, reason: str) -> None:
        if self.closed:
            return
        self.closed = True
        self.watcher.unsubscribe(self.subscriber)
        WORLD_EVENT_STREAMS.dec()
        duration = time.monotonic() - self._started
        sub = self.subscriber
        self._span.set_attribute("legacy_id", str(sub.legacy_id))
        self._span.set_attribute("duration_s", round(duration, 3))
        self._span.set_attribute("events_sent", self.events_sent)
        self._span.set_attribute("close_reason", reason)
        self._span.end()
        logger.info(
            "world.events.closed",
            extra={
                "legacy_id": str(sub.legacy_id),
                "user_id": str(sub.user_id),
                "close_reason": reason,
                "duration_s": round(duration, 3),
                "events_sent": self.events_sent,
            },
        )


def refuse(reason: str) -> None:
    WORLD_STREAM_REFUSALS.labels(reason=reason).inc()


async def stream_events(
    stream: StreamSession,
    config: StreamConfig,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> AsyncIterator[str]:
    """Yield the wire text for one stream; releases the slot however it ends.

    Close reasons: ``lifetime``, ``disconnected``, ``error`` or whatever
    :class:`CloseStream` carries.
    """
    sub = stream.subscriber
    reason = "disconnected"
    try:
        yield f"retry: {RETRY_MS}\n\n"
        if sub.last_event_id is not None:
            for event in await on_wake(sub):
                stream.events_sent += 1
                WORLD_EVENTS_SENT.labels(event=event.event).inc()
                yield event.encode()
        started = time.monotonic()
        last_sent = started
        while True:
            now = time.monotonic()
            remaining = config.lifetime_seconds - (now - started)
            if remaining <= 0:
                reason = "lifetime"
                yield f"retry: {RETRY_MS}\n: reconnect\n\n"
                return
            until_beat = config.heartbeat_seconds - (now - last_sent)
            try:
                await asyncio.wait_for(
                    sub.wake.wait(), timeout=max(0.0, min(remaining, until_beat))
                )
            except asyncio.TimeoutError:
                pass
            if await is_disconnected():
                return
            if sub.wake.is_set():
                sub.wake.clear()
                try:
                    events = await on_wake(sub)
                except CloseStream as closing:
                    reason = closing.reason
                    return
                except Exception:
                    logger.exception("world.events.on_wake_failed")
                    reason = "error"
                    return
                for event in events:
                    stream.events_sent += 1
                    WORLD_EVENTS_SENT.labels(event=event.event).inc()
                    yield event.encode()
                if events:
                    last_sent = time.monotonic()
            elif time.monotonic() - last_sent >= config.heartbeat_seconds:
                last_sent = time.monotonic()
                yield ": keepalive\n\n"
    finally:
        stream.close(reason)


def sse_data(payload: object) -> str:
    """Compact JSON for an event's ``data`` line."""
    return json.dumps(payload, separators=(",", ":"))
