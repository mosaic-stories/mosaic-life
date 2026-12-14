"""Background jobs in PostgreSQL: registration, enqueue, claim and outcomes.

See the ``page-to-story`` OpenSpec change (design D1, D2).
"""

from .claim import claim_next
from .context import JobContext
from .enqueue import JobEnqueueError, enqueue
from .outcomes import (
    LeaseLostError,
    Outcome,
    OutcomeRefusedError,
    PermanentJobError,
    RescheduleJob,
    RetryableJobError,
)
from .registry import (
    EmptyPayload,
    JobHandler,
    JobHook,
    JobKind,
    JobRegistrationError,
    ProviderCheck,
    UnknownJobKindError,
    get_kind,
    get_provider_check,
    job_kind,
    periodic_job,
    periodic_kinds,
    register_provider_check,
    registered_kinds,
)
from .requeue import JobRequeueError, requeue

__all__ = [
    "EmptyPayload",
    "JobContext",
    "JobEnqueueError",
    "JobHandler",
    "JobHook",
    "JobKind",
    "JobRegistrationError",
    "JobRequeueError",
    "LeaseLostError",
    "Outcome",
    "OutcomeRefusedError",
    "PermanentJobError",
    "ProviderCheck",
    "RescheduleJob",
    "RetryableJobError",
    "UnknownJobKindError",
    "claim_next",
    "enqueue",
    "get_kind",
    "get_provider_check",
    "job_kind",
    "periodic_job",
    "periodic_kinds",
    "register_provider_check",
    "registered_kinds",
    "requeue",
]
