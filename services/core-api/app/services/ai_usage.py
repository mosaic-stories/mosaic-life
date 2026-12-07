"""The AI usage ledger: record what each model call or derivation used.

``record_usage`` adds one ``ai_usage_events`` row to the caller's session and
does not commit, so a derivation writes its usage in the same transaction as
its result (a retried step that skips the write records nothing twice). The
ledger is written, never enforced: nothing here limits or blocks work. See the
``page-to-story`` OpenSpec change (design D8).
"""

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from ..models.ai_usage import KEY_SOURCE_INSTANCE, AIUsageEvent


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
