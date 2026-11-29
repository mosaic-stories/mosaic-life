"""World event stream transport (``world-api-foundation`` group 10).

Covers the watcher (starts with the first subscriber, stops with the last, wakes
only the right legacy), the byte stream (heartbeat, lifetime, disconnect, slot
release), the refusal order and limits, and the metrics. What each subscriber is
told is covered in ``test_world_event_delivery.py``; here the seam is replaced.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.models.legacy import Legacy, LegacyMember
from app.models.user import User
from app.models.world import WorldHead
from app.observability.metrics import WORLD_EVENT_STREAMS, WORLD_STREAM_REFUSALS
from app.services import world_events as svc
from app.services.world_events import (
    CloseStream,
    ServerSentEvent,
    StreamConfig,
    StreamSession,
    Subscriber,
    WorldEventWatcher,
)
from tests.conftest import create_auth_headers_for_user


def _gauge() -> float:
    return WORLD_EVENT_STREAMS._value.get()


def _refusals(reason: str) -> float:
    return WORLD_STREAM_REFUSALS.labels(reason=reason)._value.get()


class FakeSleep:
    """A sleep that waits for the test to release it, and counts its calls."""

    def __init__(self) -> None:
        self.calls = 0
        self._gate = asyncio.Event()

    async def __call__(self, seconds: float) -> None:
        self.calls += 1
        await self._gate.wait()
        self._gate.clear()

    def tick(self) -> None:
        self._gate.set()


@pytest_asyncio.fixture
async def sleeper() -> FakeSleep:
    return FakeSleep()


@pytest_asyncio.fixture
async def watcher(
    db_engine: Any, sleeper: FakeSleep
) -> AsyncGenerator[WorldEventWatcher, None]:
    w = WorldEventWatcher(
        async_sessionmaker(db_engine, expire_on_commit=False),
        poll_interval=2,
        sleep=sleeper,
    )
    svc.set_watcher(w)
    yield w
    svc.set_watcher(None)


def _subscriber(legacy_id: UUID, user_id: UUID | None = None, **kw: Any) -> Subscriber:
    return Subscriber(
        user_id=user_id or uuid4(),
        legacy_id=legacy_id,
        role="creator",
        can_review=True,
        last_event_id=kw.get("last_event_id"),
        observed_version=kw.get("observed_version", 0),
    )


async def _set_head(db: AsyncSession, legacy_id: UUID, version: int) -> None:
    head = await db.get(WorldHead, legacy_id)
    if head is None:
        db.add(WorldHead(legacy_id=legacy_id, version=version))
    else:
        head.version = version
    await db.commit()


async def _until(condition: Callable[[], bool]) -> None:
    """Let the event loop run until ``condition`` holds."""
    for _ in range(200):
        if condition():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("condition not reached")


# --- watcher ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_watcher_starts_with_first_subscriber_and_stops_with_last(
    watcher: WorldEventWatcher, sleeper: FakeSleep, test_legacy: Legacy
) -> None:
    assert not watcher.running
    first = _subscriber(test_legacy.id)
    second = _subscriber(test_legacy.id)

    watcher.subscribe(first)
    assert watcher.running
    await _until(lambda: sleeper.calls == 1)  # polled once, waiting out the interval
    task = watcher._task
    assert task is not None

    watcher.subscribe(second)
    watcher.unsubscribe(first)
    assert watcher.running  # one stream is still open

    sleeper.tick()
    await _until(lambda: sleeper.calls == 2)  # keeps polling every interval

    watcher.unsubscribe(second)
    assert not watcher.running
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert task.cancelled()
    sleeper.tick()
    await asyncio.sleep(0.05)
    assert sleeper.calls == 2  # no further polls once the last stream closed


@pytest.mark.asyncio
async def test_unsubscribe_is_idempotent(
    watcher: WorldEventWatcher, test_legacy: Legacy
) -> None:
    sub = _subscriber(test_legacy.id)
    watcher.subscribe(sub)
    watcher.unsubscribe(sub)
    watcher.unsubscribe(sub)
    assert watcher.stream_count() == 0 and not watcher.running


@pytest.mark.asyncio
async def test_poll_wakes_only_subscribers_of_the_advanced_legacy(
    watcher: WorldEventWatcher,
    db_session: AsyncSession,
    test_legacy: Legacy,
    test_legacy_2: Legacy,
) -> None:
    a1, a2 = _subscriber(test_legacy.id), _subscriber(test_legacy.id)
    b = _subscriber(test_legacy_2.id)
    for sub in (a1, a2, b):
        watcher.subscribe(sub)

    await watcher.poll_once()
    assert not (a1.wake.is_set() or a2.wake.is_set() or b.wake.is_set())

    await _set_head(db_session, test_legacy.id, 3)
    await watcher.poll_once()
    assert a1.wake.is_set() and a2.wake.is_set()
    assert not b.wake.is_set()
    assert a1.observed_version == 3

    a1.wake.clear()
    await watcher.poll_once()
    assert not a1.wake.is_set()  # same head, nothing new

    await _set_head(db_session, test_legacy_2.id, 1)
    await watcher.poll_once()
    assert b.wake.is_set() and not a1.wake.is_set()
    for sub in (a1, a2, b):
        watcher.unsubscribe(sub)


@pytest.mark.asyncio
async def test_poll_only_reads_subscribed_legacies(
    watcher: WorldEventWatcher, db_session: AsyncSession, test_legacy: Legacy
) -> None:
    await _set_head(db_session, test_legacy.id, 5)
    reads = 0
    real = watcher.session

    def counting() -> Any:
        nonlocal reads
        reads += 1
        return real()

    watcher.session = counting  # type: ignore[assignment]
    await watcher.poll_once()
    assert reads == 0  # no subscriber, no read


@pytest.mark.asyncio
async def test_subscriber_behind_the_head_is_woken_on_first_poll(
    watcher: WorldEventWatcher, db_session: AsyncSession, test_legacy: Legacy
) -> None:
    """A change committed between the baseline read and registering is not lost."""
    await _set_head(db_session, test_legacy.id, 2)
    sub = _subscriber(test_legacy.id, observed_version=1)
    watcher.subscribe(sub)
    await watcher.poll_once()
    assert sub.wake.is_set()
    watcher.unsubscribe(sub)


@pytest.mark.asyncio
async def test_poll_failure_does_not_stop_the_watcher(
    sleeper: FakeSleep, test_legacy: Legacy
) -> None:
    attempts = 0

    class Boom:
        async def __aenter__(self) -> None:
            nonlocal attempts
            attempts += 1
            raise RuntimeError("db down")

        async def __aexit__(self, *exc: object) -> None:
            return None

    w = WorldEventWatcher(lambda: Boom(), poll_interval=2, sleep=sleeper)  # type: ignore[arg-type,return-value]
    sub = _subscriber(test_legacy.id)
    w.subscribe(sub)
    await _until(lambda: attempts == 1)
    sleeper.tick()
    await _until(lambda: attempts == 2)
    assert w.running
    w.unsubscribe(sub)


@pytest.mark.asyncio
async def test_refusal_reason(watcher: WorldEventWatcher, test_legacy: Legacy) -> None:
    user = uuid4()
    subs = [_subscriber(test_legacy.id, user) for _ in range(2)]
    other = _subscriber(test_legacy.id)
    for sub in (*subs, other):
        watcher.subscribe(sub)
    assert watcher.refusal_reason(user, per_user=3, per_process=10) is None
    assert watcher.refusal_reason(user, per_user=2, per_process=10) == "user_limit"
    assert watcher.refusal_reason(user, per_user=9, per_process=3) == "process_limit"
    for sub in (*subs, other):
        watcher.unsubscribe(sub)


# --- the byte stream --------------------------------------------------------


async def _never() -> bool:
    return False


def _open(
    watcher: WorldEventWatcher, legacy_id: UUID, **kw: Any
) -> tuple[StreamSession, Subscriber]:
    sub = _subscriber(legacy_id, **kw)
    watcher.subscribe(sub)
    return StreamSession(watcher, sub), sub


async def _collect(stream: AsyncIterator[str]) -> list[str]:
    return [chunk async for chunk in stream]


def _closed_reasons(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        getattr(r, "close_reason")
        for r in caplog.records
        if r.getMessage() == "world.events.closed"
    ]


@pytest.mark.asyncio
async def test_idle_stream_sends_keepalives_then_ends_at_its_lifetime(
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    before = _gauge()
    stream, _ = _open(watcher, test_legacy.id)
    assert _gauge() == before + 1

    chunks = await _collect(
        svc.stream_events(
            stream, StreamConfig(heartbeat_seconds=0.05, lifetime_seconds=0.3), _never
        )
    )

    assert chunks[0] == f"retry: {svc.RETRY_MS}\n\n"
    assert chunks.count(": keepalive\n\n") >= 3
    assert ": reconnect" in chunks[-1] and "retry:" in chunks[-1]
    assert not any(c.startswith("event:") or c.startswith("id:") for c in chunks)
    assert _gauge() == before  # slot released
    assert watcher.stream_count() == 0 and not watcher.running
    assert _closed_reasons(caplog) == ["lifetime"]
    assert stream.events_sent == 0


@pytest.mark.asyncio
async def test_wake_up_sends_what_on_wake_returns(
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def placeholder_seam(sub: Subscriber) -> list[ServerSentEvent]:
        return [ServerSentEvent("sync", id=f"{sub.legacy_id}.{sub.observed_version}")]

    monkeypatch.setattr(svc, "on_wake", placeholder_seam)
    stream, sub = _open(watcher, test_legacy.id, observed_version=4)
    sub.wake.set()
    chunks = await _collect(
        svc.stream_events(
            stream, StreamConfig(heartbeat_seconds=10, lifetime_seconds=0.2), _never
        )
    )
    placeholder = f"id: {test_legacy.id}.4\nevent: sync\ndata: {{}}\n\n"
    assert placeholder in chunks
    assert stream.events_sent == 1


@pytest.mark.asyncio
async def test_a_wake_up_that_yields_nothing_sends_nothing(
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def silent(sub: Subscriber) -> list[ServerSentEvent]:
        return []

    monkeypatch.setattr(svc, "on_wake", silent)
    stream, sub = _open(watcher, test_legacy.id)
    sub.wake.set()
    chunks = await _collect(
        svc.stream_events(
            stream, StreamConfig(heartbeat_seconds=10, lifetime_seconds=0.1), _never
        )
    )
    assert all(c.startswith(("retry:", ": reconnect")) or "retry:" in c for c in chunks)
    assert stream.events_sent == 0


@pytest.mark.asyncio
async def test_last_event_id_reaches_the_seam_at_connect(
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Subscriber] = []

    async def record(sub: Subscriber) -> list[ServerSentEvent]:
        seen.append(sub)
        return [ServerSentEvent("sync", id="x")]

    monkeypatch.setattr(svc, "on_wake", record)
    stream, sub = _open(watcher, test_legacy.id, last_event_id="abc.2")
    chunks = await _collect(
        svc.stream_events(
            stream, StreamConfig(heartbeat_seconds=10, lifetime_seconds=0.05), _never
        )
    )
    assert seen == [sub] and seen[0].last_event_id == "abc.2"
    assert chunks[1] == "id: x\nevent: sync\ndata: {}\n\n"


@pytest.mark.asyncio
async def test_a_first_connection_does_not_call_the_seam(
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail(sub: Subscriber) -> list[ServerSentEvent]:
        raise AssertionError("called")

    monkeypatch.setattr(svc, "on_wake", fail)
    stream, _ = _open(watcher, test_legacy.id)
    await _collect(
        svc.stream_events(
            stream, StreamConfig(heartbeat_seconds=10, lifetime_seconds=0.05), _never
        )
    )


@pytest.mark.asyncio
async def test_close_stream_from_the_seam_ends_the_stream(
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)

    async def revoked(sub: Subscriber) -> list[ServerSentEvent]:
        raise CloseStream("membership_removed")

    monkeypatch.setattr(svc, "on_wake", revoked)
    stream, sub = _open(watcher, test_legacy.id)
    sub.wake.set()
    chunks = await _collect(
        svc.stream_events(
            stream, StreamConfig(heartbeat_seconds=10, lifetime_seconds=5), _never
        )
    )
    assert chunks == [f"retry: {svc.RETRY_MS}\n\n"]
    assert _closed_reasons(caplog) == ["membership_removed"]
    assert watcher.stream_count() == 0


@pytest.mark.asyncio
async def test_seam_failure_closes_the_stream_with_error(
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)

    async def boom(sub: Subscriber) -> list[ServerSentEvent]:
        raise RuntimeError("bad")

    monkeypatch.setattr(svc, "on_wake", boom)
    stream, sub = _open(watcher, test_legacy.id)
    sub.wake.set()
    await _collect(
        svc.stream_events(
            stream, StreamConfig(heartbeat_seconds=10, lifetime_seconds=5), _never
        )
    )
    assert _closed_reasons(caplog) == ["error"]


@pytest.mark.asyncio
async def test_client_disconnect_is_noticed_at_the_next_heartbeat_and_frees_the_slot(
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    before = _gauge()
    stream, _ = _open(watcher, test_legacy.id)
    checks = 0

    async def gone_after_two() -> bool:
        nonlocal checks
        checks += 1
        return checks > 2

    chunks = await _collect(
        svc.stream_events(
            stream,
            StreamConfig(heartbeat_seconds=0.05, lifetime_seconds=30),
            gone_after_two,
        )
    )
    assert chunks.count(": keepalive\n\n") == 2
    assert _gauge() == before
    assert watcher.stream_count() == 0 and not watcher.running
    assert _closed_reasons(caplog) == ["disconnected"]


@pytest.mark.asyncio
async def test_cancelling_the_body_frees_the_slot(
    watcher: WorldEventWatcher, test_legacy: Legacy
) -> None:
    before = _gauge()
    stream, _ = _open(watcher, test_legacy.id)

    async def drain() -> None:
        async for _ in svc.stream_events(
            stream, StreamConfig(heartbeat_seconds=10, lifetime_seconds=30), _never
        ):
            pass

    task = asyncio.create_task(drain())
    await asyncio.sleep(0.05)
    assert _gauge() == before + 1
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert _gauge() == before
    assert watcher.stream_count() == 0


@pytest.mark.asyncio
async def test_close_is_idempotent(
    watcher: WorldEventWatcher, test_legacy: Legacy
) -> None:
    before = _gauge()
    stream, _ = _open(watcher, test_legacy.id)
    stream.close("a")
    stream.close("b")
    assert _gauge() == before


def test_event_encoding() -> None:
    assert (
        ServerSentEvent("sync", '{"a":1}', id="7").encode()
        == 'id: 7\nevent: sync\ndata: {"a":1}\n\n'
    )
    assert ServerSentEvent("x", "a\nb").encode() == "event: x\ndata: a\ndata: b\n\n"


# --- the route --------------------------------------------------------------


def _url(legacy_id: UUID) -> str:
    return f"/api/world/v1/legacies/{legacy_id}/events"


@pytest.fixture
def configure(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def apply(**overrides: Any) -> None:
        settings = get_settings().model_copy(update=overrides)
        monkeypatch.setattr("app.routes.world_events.get_settings", lambda: settings)

    return apply


@pytest.mark.asyncio
async def test_member_receives_an_event_stream(
    client: AsyncClient,
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    test_user: User,
    configure: Callable[..., None],
) -> None:
    configure(world_events_heartbeat_seconds=0.05, world_events_lifetime_seconds=0.2)
    before = _gauge()

    response = await client.get(
        _url(test_legacy.id), headers=create_auth_headers_for_user(test_user)
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.text.startswith(f"retry: {svc.RETRY_MS}\n\n")
    assert ": keepalive" in response.text and ": reconnect" in response.text
    assert _gauge() == before  # the gauge returns to zero after a stream closes
    assert watcher.stream_count() == 0 and not watcher.running


@pytest.mark.asyncio
async def test_last_event_id_header_is_passed_to_the_seam(
    client: AsyncClient,
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    test_user: User,
    configure: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(world_events_heartbeat_seconds=10, world_events_lifetime_seconds=0.05)
    seen: list[str | None] = []

    async def record(sub: Subscriber) -> list[ServerSentEvent]:
        seen.append(sub.last_event_id)
        return []

    monkeypatch.setattr(svc, "on_wake", record)
    headers = {**create_auth_headers_for_user(test_user), "Last-Event-ID": "p.9"}
    response = await client.get(_url(test_legacy.id), headers=headers)
    assert response.status_code == 200
    assert seen == ["p.9"]


@pytest.mark.asyncio
async def test_db_session_is_released_before_streaming_begins(
    client: AsyncClient,
    db_session: AsyncSession,
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    test_user: User,
    configure: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(world_events_heartbeat_seconds=10, world_events_lifetime_seconds=0.05)
    order: list[str] = []
    real_close = db_session.close
    real_subscribe = watcher.subscribe

    async def close() -> None:
        order.append("close")
        await real_close()

    def subscribe(sub: Subscriber) -> None:
        order.append("subscribe")
        real_subscribe(sub)

    monkeypatch.setattr(db_session, "close", close)
    monkeypatch.setattr(watcher, "subscribe", subscribe)

    await client.get(
        _url(test_legacy.id), headers=create_auth_headers_for_user(test_user)
    )
    assert order == ["close", "subscribe"]


@pytest.mark.asyncio
async def test_disabled_answers_503_and_leaves_other_operations_alone(
    client: AsyncClient,
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    test_user: User,
    configure: Callable[..., None],
) -> None:
    configure(world_events_enabled=False)
    headers = create_auth_headers_for_user(test_user)
    before = _refusals("disabled")

    refused = await client.get(_url(test_legacy.id), headers=headers)
    other = await client.get(
        f"/api/world/v1/legacies/{test_legacy.id}/nodes", headers=headers
    )

    assert refused.status_code == 503
    assert other.status_code == 200
    assert _refusals("disabled") == before + 1
    assert watcher.stream_count() == 0


@pytest.mark.asyncio
async def test_access_is_decided_before_the_flag(
    client: AsyncClient,
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    test_user_2: User,
    configure: Callable[..., None],
) -> None:
    """A caller who is not a member never learns whether streams are on."""
    configure(world_events_enabled=False)
    unauthenticated = await client.get(_url(test_legacy.id))
    non_member = await client.get(
        _url(test_legacy.id), headers=create_auth_headers_for_user(test_user_2)
    )
    assert unauthenticated.status_code == 401
    assert non_member.status_code == 403


@pytest.mark.asyncio
async def test_user_limit_refuses_with_429_and_existing_streams_continue(
    client: AsyncClient,
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    test_user: User,
    configure: Callable[..., None],
) -> None:
    configure(world_events_max_streams_per_user=2)
    held = [_subscriber(test_legacy.id, test_user.id) for _ in range(2)]
    for sub in held:
        watcher.subscribe(sub)
    before = _refusals("user_limit")

    response = await client.get(
        _url(test_legacy.id), headers=create_auth_headers_for_user(test_user)
    )

    assert response.status_code == 429
    assert "retry-after" in response.headers
    assert _refusals("user_limit") == before + 1
    assert watcher.stream_count() == 2 and watcher.running
    await watcher.poll_once()
    assert not any(sub.wake.is_set() for sub in held)  # untouched
    for sub in held:
        watcher.unsubscribe(sub)


@pytest.mark.asyncio
async def test_other_users_are_not_affected_by_a_users_limit(
    client: AsyncClient,
    db_session: AsyncSession,
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    test_user: User,
    test_user_2: User,
    configure: Callable[..., None],
) -> None:
    configure(
        world_events_max_streams_per_user=1,
        world_events_heartbeat_seconds=10,
        world_events_lifetime_seconds=0.05,
    )
    db_session.add(
        LegacyMember(legacy_id=test_legacy.id, user_id=test_user_2.id, role="advocate")
    )
    await db_session.commit()
    held = _subscriber(test_legacy.id, test_user.id)
    watcher.subscribe(held)

    response = await client.get(
        _url(test_legacy.id), headers=create_auth_headers_for_user(test_user_2)
    )

    assert response.status_code == 200
    assert watcher.stream_count() == 1  # the held stream is still registered
    watcher.unsubscribe(held)


@pytest.mark.asyncio
async def test_process_limit_refuses_with_429(
    client: AsyncClient,
    watcher: WorldEventWatcher,
    test_legacy: Legacy,
    test_user: User,
    configure: Callable[..., None],
) -> None:
    configure(world_events_max_streams_per_process=1)
    held = _subscriber(test_legacy.id)
    watcher.subscribe(held)
    before = _refusals("process_limit")

    response = await client.get(
        _url(test_legacy.id), headers=create_auth_headers_for_user(test_user)
    )

    assert response.status_code == 429
    assert _refusals("process_limit") == before + 1
    assert watcher.stream_count() == 1
    watcher.unsubscribe(held)


def test_settings_defaults() -> None:
    settings = get_settings()
    assert settings.world_events_enabled is True
    assert settings.world_events_poll_interval_seconds == 2
    assert settings.world_events_heartbeat_seconds == 25
    assert settings.world_events_lifetime_seconds == 600
    assert settings.world_events_max_streams_per_user == 4
    assert settings.world_events_max_streams_per_process == 200
