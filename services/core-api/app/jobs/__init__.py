"""Background jobs in PostgreSQL: registration and enqueue.

See the ``page-to-story`` OpenSpec change (design D1, D2).
"""

from .enqueue import JobEnqueueError, enqueue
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

__all__ = [
    "EmptyPayload",
    "JobEnqueueError",
    "JobHandler",
    "JobHook",
    "JobKind",
    "JobRegistrationError",
    "ProviderCheck",
    "UnknownJobKindError",
    "enqueue",
    "get_kind",
    "get_provider_check",
    "job_kind",
    "periodic_job",
    "periodic_kinds",
    "register_provider_check",
    "registered_kinds",
]
