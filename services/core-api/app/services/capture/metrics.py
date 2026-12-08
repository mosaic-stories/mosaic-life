"""Capture metrics (``page-to-story`` design, Observability).

``core_api_captures_total{kind,outcome}`` counts what happens to captures.
Outcomes: ``created`` (accepted by ``createCapture``), ``retried``
(``retryCapture`` started a fresh reading), ``ready`` (the reading made the
draft) and ``drafted_by_hand`` ("write it myself" made it). A capture whose
reading failed for good is counted by ``core_api_jobs_total{outcome="failed"}``
for the ``page.read`` kind, not here: the failure is written by the job's own
status transaction, where a metric could be counted for a write that rolls back.
"""

from prometheus_client import Counter

OUTCOME_CREATED = "created"
OUTCOME_RETRIED = "retried"
OUTCOME_READY = "ready"
OUTCOME_DRAFTED_BY_HAND = "drafted_by_hand"

CAPTURES_TOTAL = Counter(
    "core_api_captures_total",
    "Captures by kind and outcome",
    ["kind", "outcome"],
)
