"""The AI usage ledger: record what each model call or derivation used.

``record_usage`` adds one ``ai_usage_events`` row to the caller's session and
does not commit, so a derivation writes its usage in the same transaction as
its result (a retried step that skips the write records nothing twice). The
ledger is written, never enforced: nothing here limits or blocks work. See the
``page-to-story`` OpenSpec change (design D8).

Model calls made outside a derivation are recorded with a scope::

    async with usage_scope(user_id, legacy_id, "chat.message") as usage:
        async for chunk in llm.stream_generate(...):
            ...
    usage.output_tokens  # what the provider reported, or None

Streaming adapters call ``report_usage`` when the provider reports usage. On
exit the scope writes one row per report in a fresh short session, or one row
with empty token counts when nothing was reported (an aborted stream or a
provider failure). The write is best-effort: a failure is logged as
``ai_usage.write_failed``, counted, and never raised.

Nesting: reports go to the innermost scope only, so an outer scope never
records what an inner scope recorded. A nested scope for the same member,
legacy and operation joins the outer one instead of opening its own, so
wrapping one call twice records it once.
"""

import asyncio
import logging
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from types import TracebackType
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from ..config.settings import get_settings
from ..database import get_db_for_background
from ..models.ai_usage import KEY_SOURCE_INSTANCE, AIUsageEvent
from ..observability.metrics import AI_USAGE_WRITE_FAILURES

logger = logging.getLogger(__name__)

# Operation name for embedding calls; its fallback provider is the embedding one.
OPERATION_EMBEDDING = "embedding"
UNKNOWN_MODEL = "unknown"

_PROVIDER_MAX_LENGTH = 50
_MODEL_MAX_LENGTH = 200


@dataclass(frozen=True)
class UsageRecord:
    """What one model call or derivation used.

    Units a provider does not report stay ``None``; they are never estimated.
    """

    user_id: UUID
    legacy_id: UUID | None
    operation: str
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    audio_seconds: Decimal | float | None = None
    images: int | None = None
    job_id: UUID | None = None
    key_source: str = KEY_SOURCE_INSTANCE


def add_usage(db: AsyncSession, record: UsageRecord) -> AIUsageEvent:
    """Add the record's row to ``db`` without flushing or committing."""
    event = AIUsageEvent(
        user_id=record.user_id,
        legacy_id=record.legacy_id,
        operation=record.operation,
        provider=record.provider,
        model=record.model,
        input_tokens=record.input_tokens,
        output_tokens=record.output_tokens,
        audio_seconds=(
            None if record.audio_seconds is None else Decimal(str(record.audio_seconds))
        ),
        images=record.images,
        job_id=record.job_id,
        key_source=record.key_source,
    )
    db.add(event)
    return event


def record_usage(
    db: AsyncSession,
    *,
    user_id: UUID,
    legacy_id: UUID | None,
    operation: str,
    provider: str,
    model: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    audio_seconds: Decimal | float | None = None,
    images: int | None = None,
    job_id: UUID | None = None,
    key_source: str = KEY_SOURCE_INSTANCE,
) -> None:
    """Add one usage row to the caller's session. The caller commits.

    The row exists only if the caller's transaction commits, and disappears if
    it rolls back.
    """
    add_usage(
        db,
        UsageRecord(
            user_id=user_id,
            legacy_id=legacy_id,
            operation=operation,
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            audio_seconds=audio_seconds,
            images=images,
            job_id=job_id,
            key_source=key_source,
        ),
    )


@dataclass(frozen=True)
class ReportedUsage:
    """Usage one provider call reported. ``None`` where the provider was silent."""

    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass
class UsageScope:
    """The usage collected for one operation, written when the scope exits.

    Open it with ``usage_scope``. ``reports`` holds what adapters reported while
    this was the innermost scope.
    """

    user_id: UUID
    legacy_id: UUID | None
    operation: str
    provider: str | None = None
    model: str | None = None
    reports: list[ReportedUsage] = field(default_factory=list)
    _parent: "UsageScope | None" = field(default=None, repr=False)
    _joined: "UsageScope | None" = field(default=None, repr=False)

    @property
    def input_tokens(self) -> int | None:
        """Input tokens over all reports, or ``None`` if none reported any."""
        return _sum_tokens(r.input_tokens for r in self._owner.reports)

    @property
    def output_tokens(self) -> int | None:
        """Output tokens over all reports, or ``None`` if none reported any."""
        return _sum_tokens(r.output_tokens for r in self._owner.reports)

    @property
    def _owner(self) -> "UsageScope":
        return self._joined or self

    async def __aenter__(self) -> "UsageScope":
        current = _current_scope.get()
        if (
            current is not None
            and current.user_id == self.user_id
            and current.legacy_id == self.legacy_id
            and current.operation == self.operation
        ):
            # Same call wrapped twice: record it once, in the outer scope.
            self._joined = current
            return current
        self._parent = current
        _current_scope.set(self)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._joined is not None:
            return
        # Set rather than reset with a token: an async generator closed by the
        # event loop's finalizer exits in another context, where a token from
        # this one would be refused.
        if _current_scope.get() is self:
            _current_scope.set(self._parent)

        records = self._records()
        task = asyncio.ensure_future(_write_records(records))
        _pending_writes.add(task)
        task.add_done_callback(_pending_writes.discard)
        try:
            # Shielded so a cancelled stream (a client that went away) still
            # gets its row; the write finishes on its own if we are cancelled.
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if exc_type is None:
                raise

    def _records(self) -> list[UsageRecord]:
        if not self.reports:
            return [
                UsageRecord(
                    user_id=self.user_id,
                    legacy_id=self.legacy_id,
                    operation=self.operation,
                    provider=self.provider or _fallback_provider(self.operation),
                    model=self.model or UNKNOWN_MODEL,
                )
            ]
        return [
            UsageRecord(
                user_id=self.user_id,
                legacy_id=self.legacy_id,
                operation=self.operation,
                provider=report.provider,
                model=report.model,
                input_tokens=report.input_tokens,
                output_tokens=report.output_tokens,
            )
            for report in self.reports
        ]


_current_scope: ContextVar[UsageScope | None] = ContextVar(
    "ai_usage_scope", default=None
)
# Strong references to scope-exit writes still running (see ``__aexit__``).
_pending_writes: set["asyncio.Future[None]"] = set()


def usage_scope(
    user_id: UUID,
    legacy_id: UUID | None,
    operation: str,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> UsageScope:
    """Collect the usage of the model calls made inside ``async with``.

    ``provider`` and ``model`` name the row written when no call reports usage;
    they default to the configured provider and ``"unknown"``.
    """
    return UsageScope(
        user_id=user_id,
        legacy_id=legacy_id,
        operation=operation,
        provider=provider,
        model=model,
    )


def current_usage_scope() -> UsageScope | None:
    """The innermost open scope, if any."""
    return _current_scope.get()


def report_usage(
    provider: str,
    model: str,
    input_tokens: int | None,
    output_tokens: int | None,
) -> None:
    """Add one provider call's usage to the innermost scope.

    Does nothing outside a scope. Never raises.
    """
    scope = _current_scope.get()
    if scope is None:
        logger.debug(
            "ai_usage.report_without_scope",
            extra={"provider": provider, "model": model},
        )
        return
    scope.reports.append(
        ReportedUsage(
            provider=provider,
            model=model,
            input_tokens=_as_tokens(input_tokens),
            output_tokens=_as_tokens(output_tokens),
        )
    )


async def wait_for_pending_usage_writes() -> None:
    """Wait for scope-exit writes still running (tests and shutdown)."""
    while _pending_writes:
        await asyncio.gather(*list(_pending_writes), return_exceptions=True)


async def _write_records(records: list[UsageRecord]) -> None:
    """Write ``records`` in a fresh session. Logs and counts failures; never raises."""
    try:
        async for db in get_db_for_background():
            for record in records:
                add_usage(db, _fit_columns(record))
            await db.commit()
            break
    except Exception as exc:
        AI_USAGE_WRITE_FAILURES.inc()
        first = records[0] if records else None
        logger.error(
            "ai_usage.write_failed",
            extra={
                "user_id": str(first.user_id) if first else None,
                "legacy_id": (
                    str(first.legacy_id) if first and first.legacy_id else None
                ),
                "operation": first.operation if first else None,
                "rows": len(records),
                "error_kind": type(exc).__name__,
            },
        )


def _fit_columns(record: UsageRecord) -> UsageRecord:
    provider = record.provider[:_PROVIDER_MAX_LENGTH]
    model = record.model[:_MODEL_MAX_LENGTH]
    if provider == record.provider and model == record.model:
        return record
    return UsageRecord(
        user_id=record.user_id,
        legacy_id=record.legacy_id,
        operation=record.operation,
        provider=provider,
        model=model,
        input_tokens=record.input_tokens,
        output_tokens=record.output_tokens,
        audio_seconds=record.audio_seconds,
        images=record.images,
        job_id=record.job_id,
        key_source=record.key_source,
    )


def _fallback_provider(operation: str) -> str:
    settings = get_settings()
    if operation == OPERATION_EMBEDDING:
        return settings.ai_embedding_provider or "unknown"
    return settings.ai_llm_provider or "unknown"


def _as_tokens(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _sum_tokens(values: Iterable[int | None]) -> int | None:
    present = [v for v in values if v is not None]
    return sum(present) if present else None
