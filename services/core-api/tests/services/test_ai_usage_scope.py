"""Tests for usage scopes and ``report_usage`` (design D8, option a)."""

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractContextManager
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.ai_usage import AIUsageEvent
from app.models.legacy import Legacy
from app.models.user import User
from app.observability.metrics import AI_USAGE_WRITE_FAILURES
from app.services import ai_usage
from app.services.ai_usage import (
    current_usage_scope,
    report_usage,
    usage_scope,
    wait_for_pending_usage_writes,
)


@pytest.fixture
def ledger(db_engine: AsyncEngine) -> Callable[[], AbstractContextManager[Any]]:
    """Point the scope-exit writer at the test database."""
    factory = async_sessionmaker(
        bind=db_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def fresh_session() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            yield session

    return lambda: patch.object(ai_usage, "get_db_for_background", fresh_session)


async def _rows(db: AsyncSession) -> list[AIUsageEvent]:
    result = await db.execute(
        select(AIUsageEvent)
        .order_by(AIUsageEvent.id)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


async def _fake_stream(
    chunks: list[str], *, usage: tuple[int, int] | None = (12, 34)
) -> AsyncGenerator[str, None]:
    """A provider stream that reports usage after its last chunk, as adapters do."""
    for chunk in chunks:
        await asyncio.sleep(0)
        yield chunk
    if usage is not None:
        report_usage("bedrock", "model-x", usage[0], usage[1])


def _failures() -> float:
    return AI_USAGE_WRITE_FAILURES._value.get()


class TestUsageScope:
    @pytest.mark.asyncio
    async def test_completed_stream_writes_one_row(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        with ledger():
            async with usage_scope(
                test_user.id, test_legacy.id, "chat.message"
            ) as usage:
                text = "".join([c async for c in _fake_stream(["a", "b"])])
            assert usage.input_tokens == 12
            assert usage.output_tokens == 34

        assert text == "ab"
        rows = await _rows(db_session)
        assert len(rows) == 1
        row = rows[0]
        assert (row.user_id, row.legacy_id) == (test_user.id, test_legacy.id)
        assert row.operation == "chat.message"
        assert (row.provider, row.model) == ("bedrock", "model-x")
        assert (row.input_tokens, row.output_tokens) == (12, 34)
        assert row.key_source == "instance"

    @pytest.mark.asyncio
    async def test_each_report_is_its_own_row(
        self,
        db_session: AsyncSession,
        test_user: User,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        with ledger():
            async with usage_scope(test_user.id, None, "embedding"):
                report_usage("openai", "embed-1", 5, None)
                report_usage("openai", "embed-1", 7, None)

        rows = await _rows(db_session)
        assert [(r.input_tokens, r.output_tokens) for r in rows] == [
            (5, None),
            (7, None),
        ]
        assert all(r.legacy_id is None for r in rows)

    @pytest.mark.asyncio
    async def test_stream_closed_early_writes_row_with_empty_tokens(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        async def route_stream() -> AsyncGenerator[str, None]:
            async with usage_scope(
                test_user.id, test_legacy.id, "chat.message", model="persona-model"
            ):
                async for chunk in _fake_stream(["a", "b", "c"]):
                    yield chunk

        with ledger():
            gen = route_stream()
            assert await gen.__anext__() == "a"
            await gen.aclose()  # the client went away

        rows = await _rows(db_session)
        assert len(rows) == 1
        assert rows[0].operation == "chat.message"
        assert rows[0].model == "persona-model"
        assert rows[0].provider  # the configured provider
        assert (rows[0].input_tokens, rows[0].output_tokens) == (None, None)

    @pytest.mark.asyncio
    async def test_cancelled_stream_writes_row_with_empty_tokens(
        self,
        db_session: AsyncSession,
        test_user: User,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        started = asyncio.Event()

        async def consume() -> None:
            async with usage_scope(test_user.id, None, "chat.seed"):
                started.set()
                await asyncio.sleep(10)
                report_usage("bedrock", "never", 1, 1)

        with ledger():
            task = asyncio.create_task(consume())
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await wait_for_pending_usage_writes()

        rows = await _rows(db_session)
        assert len(rows) == 1
        assert rows[0].operation == "chat.seed"
        assert rows[0].model == "unknown"
        assert (rows[0].input_tokens, rows[0].output_tokens) == (None, None)

    @pytest.mark.asyncio
    async def test_provider_failure_writes_row_and_still_raises(
        self,
        db_session: AsyncSession,
        test_user: User,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        with ledger(), pytest.raises(RuntimeError, match="provider down"):
            async with usage_scope(test_user.id, None, "story.rewrite"):
                raise RuntimeError("provider down")

        rows = await _rows(db_session)
        assert len(rows) == 1
        assert (rows[0].input_tokens, rows[0].output_tokens) == (None, None)

    @pytest.mark.asyncio
    async def test_ledger_write_failure_does_not_fail_the_stream(
        self, test_user: User, caplog: pytest.LogCaptureFixture
    ) -> None:
        async def broken_session() -> AsyncGenerator[AsyncSession, None]:
            raise ConnectionError("database unavailable")
            yield  # pragma: no cover

        before = _failures()
        with patch.object(ai_usage, "get_db_for_background", broken_session):
            async with usage_scope(test_user.id, None, "chat.message") as usage:
                text = "".join([c async for c in _fake_stream(["hi"])])

        assert text == "hi"
        assert usage.output_tokens == 34
        assert _failures() == before + 1
        failed = [r for r in caplog.records if r.message == "ai_usage.write_failed"]
        assert len(failed) == 1
        assert failed[0].error_kind == "ConnectionError"  # type: ignore[attr-defined]
        assert failed[0].operation == "chat.message"  # type: ignore[attr-defined]

    @pytest.mark.asyncio
    async def test_nested_scope_does_not_double_count(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_legacy: Legacy,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        with ledger():
            async with usage_scope(test_user.id, test_legacy.id, "chat.message"):
                async with usage_scope(
                    test_user.id, test_legacy.id, "intent.analyze"
                ) as inner:
                    report_usage("bedrock", "small", 3, 4)
                assert current_usage_scope() is not inner
                report_usage("bedrock", "big", 30, 40)

        rows = await _rows(db_session)
        by_op = {r.operation: (r.input_tokens, r.output_tokens) for r in rows}
        assert len(rows) == 2
        assert by_op == {"intent.analyze": (3, 4), "chat.message": (30, 40)}

    @pytest.mark.asyncio
    async def test_same_operation_nested_joins_outer_scope(
        self,
        db_session: AsyncSession,
        test_user: User,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        with ledger():
            async with usage_scope(test_user.id, None, "story.evolution") as outer:
                async with usage_scope(test_user.id, None, "story.evolution") as inner:
                    assert inner is outer
                    report_usage("bedrock", "m", 1, 2)

        rows = await _rows(db_session)
        assert [(r.operation, r.input_tokens) for r in rows] == [("story.evolution", 1)]

    @pytest.mark.asyncio
    async def test_scope_is_closed_after_exit(
        self,
        test_user: User,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        with ledger():
            async with usage_scope(test_user.id, None, "chat.message") as usage:
                assert current_usage_scope() is usage
        assert current_usage_scope() is None


class TestReportUsage:
    def test_without_scope_is_a_no_op(self) -> None:
        assert current_usage_scope() is None
        report_usage("bedrock", "model", 1, 2)  # does not raise
        assert current_usage_scope() is None

    @pytest.mark.asyncio
    async def test_non_integer_counts_are_left_empty(
        self,
        test_user: User,
        ledger: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        with ledger():
            async with usage_scope(test_user.id, None, "chat.message") as usage:
                report_usage("litellm", "m", "12", -1)  # type: ignore[arg-type]
        assert usage.reports[0].input_tokens is None
        assert usage.reports[0].output_tokens is None
