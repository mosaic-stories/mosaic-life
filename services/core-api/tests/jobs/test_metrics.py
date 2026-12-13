"""The worker's metrics seam: counters, durations and queue wait."""

from datetime import datetime, timedelta, timezone

import pytest
from prometheus_client import REGISTRY

from app.jobs.outcomes import Outcome
from app.jobs.worker import LEASE_LOST, JobWorker
from app.models.job import Job


def _sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def _worker() -> JobWorker:
    return JobWorker(worker_id="host:1:aaaaaaaa")


def _job(kind: str, **fields: object) -> Job:
    return Job(kind=kind, priority=10, attempts=1, **fields)


@pytest.mark.parametrize(
    ("outcome", "label"),
    [
        (Outcome.SUCCEEDED, "succeeded"),
        (Outcome.RETRIED, "retried"),
        (Outcome.RESCHEDULED, "rescheduled"),
        (Outcome.FAILED, "failed"),
        (Outcome.WAITING, "waiting"),
        (Outcome.RELEASED, "cancelled"),
        (LEASE_LOST, "lease_expired"),
    ],
)
def test_observe_counts_the_outcome_and_the_duration(outcome: str, label: str) -> None:
    kind = f"test.metrics.{label}"
    before_count = _sample("core_api_jobs_total", kind=kind, outcome=label)
    before_sum = _sample("core_api_job_duration_seconds_sum", kind=kind)
    before_n = _sample("core_api_job_duration_seconds_count", kind=kind)

    _worker()._observe(outcome, _job(kind), 2.5)

    assert _sample("core_api_jobs_total", kind=kind, outcome=label) == before_count + 1
    assert _sample("core_api_job_duration_seconds_count", kind=kind) == before_n + 1
    assert _sample("core_api_job_duration_seconds_sum", kind=kind) == pytest.approx(
        before_sum + 2.5
    )


def test_queue_wait_is_observed_on_the_first_attempt_only() -> None:
    kind = "test.metrics.wait"
    created = datetime.now(timezone.utc) - timedelta(seconds=30)
    worker = _worker()

    worker._observe_queue_wait(_job(kind, created_at=created))
    assert _sample("core_api_job_queue_wait_seconds_count", kind=kind) == 1
    assert _sample("core_api_job_queue_wait_seconds_sum", kind=kind) >= 30

    retry = _job(kind, created_at=created)
    retry.attempts = 2
    worker._observe_queue_wait(retry)
    assert _sample("core_api_job_queue_wait_seconds_count", kind=kind) == 1


def test_queue_wait_accepts_a_naive_created_at() -> None:
    kind = "test.metrics.naive"
    created = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=5)
    _worker()._observe_queue_wait(_job(kind, created_at=created))
    assert _sample("core_api_job_queue_wait_seconds_count", kind=kind) == 1
