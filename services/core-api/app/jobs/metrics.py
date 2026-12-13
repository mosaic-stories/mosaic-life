"""Prometheus metrics for the job worker (design: page-to-story, Observability).

Outcome label values are ``succeeded``, ``retried``, ``rescheduled``,
``failed``, ``waiting``, ``lease_expired`` and ``cancelled``.
"""

from prometheus_client import Counter, Gauge, Histogram

from .outcomes import Outcome

# Handlers run from milliseconds (a sweep) to minutes (reading a page).
JOB_DURATION_BUCKETS = (0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0)
# Queue wait runs from "claimed at once" to a backlog or a retry backoff.
JOB_QUEUE_WAIT_BUCKETS = (0.05, 0.25, 1.0, 2.5, 5.0, 15.0, 60.0, 300.0, 900.0)

OUTCOME_SUCCEEDED = "succeeded"
OUTCOME_RETRIED = "retried"
OUTCOME_RESCHEDULED = "rescheduled"
OUTCOME_FAILED = "failed"
OUTCOME_WAITING = "waiting"
OUTCOME_LEASE_EXPIRED = "lease_expired"
OUTCOME_CANCELLED = "cancelled"

# Worker outcome -> metric label. ``released`` (shutdown gave the job back
# unrun) is ``cancelled``; ``lease_lost`` (another worker owns the job now)
# is ``lease_expired``.
OUTCOME_LABELS: dict[str, str] = {
    Outcome.SUCCEEDED: OUTCOME_SUCCEEDED,
    Outcome.RETRIED: OUTCOME_RETRIED,
    Outcome.RESCHEDULED: OUTCOME_RESCHEDULED,
    Outcome.FAILED: OUTCOME_FAILED,
    Outcome.WAITING: OUTCOME_WAITING,
    Outcome.RELEASED: OUTCOME_CANCELLED,
    "lease_lost": OUTCOME_LEASE_EXPIRED,
}

JOBS_TOTAL = Counter(
    "core_api_jobs_total",
    "Job runs by kind and outcome",
    ["kind", "outcome"],
)

JOB_DURATION = Histogram(
    "core_api_job_duration_seconds",
    "Seconds from claim to outcome, by job kind",
    ["kind"],
    buckets=JOB_DURATION_BUCKETS,
)

JOB_QUEUE_WAIT = Histogram(
    "core_api_job_queue_wait_seconds",
    "Seconds from a job's creation to its first claim, by job kind",
    ["kind"],
    buckets=JOB_QUEUE_WAIT_BUCKETS,
)

# Set by the sweeper (task 5.1); defined here so every job metric lives together.
JOBS_QUEUED = Gauge(
    "core_api_jobs_queued",
    "Jobs in the table by kind and status",
    ["kind", "status"],
)
