"""Job kind, periodic job and provider check registration."""

from datetime import timedelta
from typing import Any

import pytest
from pydantic import BaseModel

from app.jobs import (
    EmptyPayload,
    JobRegistrationError,
    UnknownJobKindError,
    get_kind,
    job_kind,
    periodic_job,
    periodic_kinds,
    register_provider_check,
)


class Payload(BaseModel):
    n: int


async def _handler(ctx: Any, payload: Any) -> None:
    return None


async def _available() -> bool:
    return True


def test_job_kind_registers_with_defaults() -> None:
    decorated = job_kind("test.defaults", payload_model=Payload)(_handler)

    kind = get_kind("test.defaults")
    assert decorated is _handler
    assert kind.handler is _handler
    assert kind.payload_model is Payload
    assert (kind.priority, kind.max_concurrent, kind.max_attempts) == (100, None, 5)
    assert (kind.max_reschedules, kind.lease_seconds, kind.timeout_seconds) == (
        100,
        90,
        600,
    )
    assert kind.needs_provider is None
    assert not kind.periodic


def test_duplicate_kind_name_fails() -> None:
    job_kind("test.dup", payload_model=Payload)(_handler)

    with pytest.raises(JobRegistrationError, match="already registered"):
        job_kind("test.dup", payload_model=Payload, priority=5)(_handler)
    assert get_kind("test.dup").priority == 100


def test_needs_provider_without_registered_check_fails() -> None:
    with pytest.raises(JobRegistrationError, match="no registered check"):
        job_kind("test.needs", payload_model=Payload, needs_provider="nothing")(
            _handler
        )
    with pytest.raises(UnknownJobKindError):
        get_kind("test.needs")


def test_needs_provider_with_registered_check_succeeds() -> None:
    register_provider_check("test_provider", _available)
    job_kind("test.needs_ok", payload_model=Payload, needs_provider="test_provider")(
        _handler
    )

    assert get_kind("test.needs_ok").needs_provider == "test_provider"


def test_duplicate_provider_check_fails() -> None:
    register_provider_check("test_dup_check", _available)

    with pytest.raises(JobRegistrationError, match="already registered"):
        register_provider_check("test_dup_check", _available)


@pytest.mark.parametrize(
    "overrides",
    [
        {"priority": -1},
        {"priority": 40000},
        {"max_concurrent": 0},
        {"max_attempts": 0},
        {"lease_seconds": 0},
        {"timeout_seconds": 0},
        {"max_reschedules": -1},
    ],
)
def test_out_of_range_settings_fail(overrides: dict[str, int]) -> None:
    with pytest.raises(JobRegistrationError):
        job_kind("test.range", payload_model=Payload, **overrides)(_handler)


def test_kind_name_length_is_bounded() -> None:
    with pytest.raises(JobRegistrationError):
        job_kind("x" * 65, payload_model=Payload)(_handler)


def test_periodic_job_runs_one_at_a_time_for_no_user() -> None:
    periodic_job("test.periodic", every=timedelta(days=1))(_handler)

    kind = get_kind("test.periodic")
    assert kind.periodic
    assert kind.every == timedelta(days=1)
    assert kind.max_concurrent == 1
    assert kind.priority == 200
    assert kind.needs_provider is None
    assert kind.payload_model is EmptyPayload
    assert [k.name for k in periodic_kinds()] == ["test.periodic"]


def test_periodic_job_needs_a_positive_period() -> None:
    with pytest.raises(JobRegistrationError):
        periodic_job("test.periodic_zero", every=timedelta(0))(_handler)


def test_unknown_kind() -> None:
    with pytest.raises(UnknownJobKindError):
        get_kind("test.never_registered")
