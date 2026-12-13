"""Job kinds, periodic jobs and provider checks.

A feature registers a kind by decorating its handler with ``job_kind`` (or
``periodic_job``) at import. Registration is checked eagerly and raises
``JobRegistrationError`` at import time: a duplicate name, or a
``needs_provider`` naming a check not yet registered. A kind's module must
therefore import the module that calls ``register_provider_check`` for its
provider before it registers. See the ``page-to-story`` OpenSpec change (D1).
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.job import KIND_MAX_LENGTH, Job

# A handler receives the worker's ``JobContext`` and the validated payload.
JobHandler = Callable[[Any, Any], Awaitable[None]]
# ``on_waiting`` and ``on_failed`` run in the status change's transaction.
JobHook = Callable[[AsyncSession, Job], Awaitable[None]]
# True when the provider can do the work now.
ProviderCheck = Callable[[], Awaitable[bool]]

HandlerT = TypeVar("HandlerT", bound=JobHandler)

# The ``priority`` column is a smallint.
PRIORITY_MIN = 0
PRIORITY_MAX = 32767


class JobRegistrationError(RuntimeError):
    """A kind, periodic job or provider check cannot be registered."""


class UnknownJobKindError(LookupError):
    """No kind is registered under the name."""


class EmptyPayload(BaseModel):
    """The payload of a periodic job that declares no payload model."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class JobKind:
    """A registered kind and the limits the worker applies to it."""

    name: str
    handler: JobHandler
    payload_model: type[BaseModel]
    priority: int
    max_concurrent: int | None
    max_attempts: int
    max_reschedules: int
    lease_seconds: int
    timeout_seconds: int
    needs_provider: str | None
    on_waiting: JobHook | None
    on_failed: JobHook | None
    # Set only for periodic jobs: the sweeper enqueues one run per window.
    every: timedelta | None = None

    @property
    def periodic(self) -> bool:
        return self.every is not None


_kinds: dict[str, JobKind] = {}
_provider_checks: dict[str, ProviderCheck] = {}


def check_priority(priority: int) -> None:
    """Raise ``ValueError`` for a priority the column cannot hold."""
    if not PRIORITY_MIN <= priority <= PRIORITY_MAX:
        raise ValueError(
            f"priority must be between {PRIORITY_MIN} and {PRIORITY_MAX}, "
            f"got {priority}"
        )


def _positive(name: str, label: str, value: int | None) -> None:
    if value is not None and value < 1:
        raise JobRegistrationError(f"job kind {name!r}: {label} must be at least 1")


def _register(kind: JobKind) -> None:
    name = kind.name
    if not name or len(name) > KIND_MAX_LENGTH:
        raise JobRegistrationError(
            f"job kind name must be 1 to {KIND_MAX_LENGTH} characters: {name!r}"
        )
    if name in _kinds:
        raise JobRegistrationError(f"job kind {name!r} is already registered")
    try:
        check_priority(kind.priority)
    except ValueError as exc:
        raise JobRegistrationError(f"job kind {name!r}: {exc}") from exc
    _positive(name, "max_concurrent", kind.max_concurrent)
    _positive(name, "max_attempts", kind.max_attempts)
    _positive(name, "lease_seconds", kind.lease_seconds)
    _positive(name, "timeout_seconds", kind.timeout_seconds)
    if kind.max_reschedules < 0:
        raise JobRegistrationError(
            f"job kind {name!r}: max_reschedules must not be negative"
        )
    if kind.needs_provider is not None and kind.needs_provider not in _provider_checks:
        raise JobRegistrationError(
            f"job kind {name!r} needs provider {kind.needs_provider!r}, which has "
            "no registered check; register it before the kind"
        )
    _kinds[name] = kind


def job_kind(
    name: str,
    *,
    payload_model: type[BaseModel],
    priority: int = 100,
    max_concurrent: int | None = None,
    max_attempts: int = 5,
    max_reschedules: int = 100,
    lease_seconds: int = 90,
    timeout_seconds: int = 600,
    needs_provider: str | None = None,
    on_waiting: JobHook | None = None,
    on_failed: JobHook | None = None,
) -> Callable[[HandlerT], HandlerT]:
    """Register the decorated handler as job kind ``name``."""

    def decorator(handler: HandlerT) -> HandlerT:
        _register(
            JobKind(
                name=name,
                handler=handler,
                payload_model=payload_model,
                priority=priority,
                max_concurrent=max_concurrent,
                max_attempts=max_attempts,
                max_reschedules=max_reschedules,
                lease_seconds=lease_seconds,
                timeout_seconds=timeout_seconds,
                needs_provider=needs_provider,
                on_waiting=on_waiting,
                on_failed=on_failed,
            )
        )
        return handler

    return decorator


def periodic_job(
    name: str,
    *,
    every: timedelta,
    payload_model: type[BaseModel] | None = None,
    priority: int = 200,
    lease_seconds: int = 90,
    timeout_seconds: int = 600,
) -> Callable[[HandlerT], HandlerT]:
    """Register the decorated handler to run once per ``every`` window.

    The kind runs one at a time (``max_concurrent=1``), for no user, and never
    waits for a provider.
    """
    if every <= timedelta(0):
        raise JobRegistrationError(f"periodic job {name!r}: every must be positive")

    def decorator(handler: HandlerT) -> HandlerT:
        _register(
            JobKind(
                name=name,
                handler=handler,
                payload_model=payload_model or EmptyPayload,
                priority=priority,
                max_concurrent=1,
                max_attempts=5,
                max_reschedules=100,
                lease_seconds=lease_seconds,
                timeout_seconds=timeout_seconds,
                needs_provider=None,
                on_waiting=None,
                on_failed=None,
                every=every,
            )
        )
        return handler

    return decorator


def register_provider_check(name: str, check: ProviderCheck) -> None:
    """Register the availability check that kinds name in ``needs_provider``."""
    if not name:
        raise JobRegistrationError("provider check name must not be empty")
    if name in _provider_checks:
        raise JobRegistrationError(f"provider check {name!r} is already registered")
    _provider_checks[name] = check


def get_kind(name: str) -> JobKind:
    """The registered kind ``name``; ``UnknownJobKindError`` if there is none."""
    try:
        return _kinds[name]
    except KeyError:
        raise UnknownJobKindError(f"no job kind {name!r} is registered") from None


def get_provider_check(name: str) -> ProviderCheck:
    """The registered provider check ``name``."""
    try:
        return _provider_checks[name]
    except KeyError:
        raise LookupError(f"no provider check {name!r} is registered") from None


def registered_kinds() -> dict[str, JobKind]:
    """A copy of every registered kind, by name."""
    return dict(_kinds)


def periodic_kinds() -> list[JobKind]:
    """The registered periodic jobs."""
    return [kind for kind in _kinds.values() if kind.periodic]


def snapshot() -> tuple[dict[str, JobKind], dict[str, ProviderCheck]]:
    """Copy the registry (tests restore it with ``restore``)."""
    return dict(_kinds), dict(_provider_checks)


def restore(state: tuple[dict[str, JobKind], dict[str, ProviderCheck]]) -> None:
    """Replace the registry with a ``snapshot``."""
    kinds, checks = state
    _kinds.clear()
    _kinds.update(kinds)
    _provider_checks.clear()
    _provider_checks.update(checks)
