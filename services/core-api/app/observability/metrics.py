"""Prometheus metric definitions for AI observability."""

from prometheus_client import Counter, Gauge, Histogram

# --- Bucket configurations ---

AI_LATENCY_BUCKETS = (0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
RETRIEVAL_LATENCY_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0)
EMBEDDING_LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5)

# --- AI request metrics ---

AI_REQUEST_DURATION = Histogram(
    "core_api_ai_request_duration_seconds",
    "AI operation latency in seconds",
    ["provider", "model", "operation", "persona_id"],
    buckets=AI_LATENCY_BUCKETS,
)

AI_TOKENS = Counter(
    "core_api_ai_tokens_total",
    "AI token usage",
    ["provider", "model", "direction"],
)

AI_USAGE_WRITE_FAILURES = Counter(
    "core_api_ai_usage_write_failures_total",
    "Usage ledger rows a scope could not write (the work itself went on)",
)

AI_GUARDRAIL_TRIGGERS = Counter(
    "core_api_ai_guardrail_triggers_total",
    "Guardrail intervention count",
    ["provider", "action"],
)

# --- Retrieval metrics ---

AI_RETRIEVAL_DURATION = Histogram(
    "core_api_ai_retrieval_duration_seconds",
    "RAG retrieval latency in seconds",
    ["operation"],
    buckets=RETRIEVAL_LATENCY_BUCKETS,
)

# --- Embedding metrics ---

AI_EMBEDDING_DURATION = Histogram(
    "core_api_ai_embedding_duration_seconds",
    "Embedding generation latency in seconds",
    ["provider", "model"],
    buckets=EMBEDDING_LATENCY_BUCKETS,
)

# --- Graph context metrics ---

GRAPH_LATENCY_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5)

GRAPH_CONTEXT_LATENCY = Histogram(
    "core_api_graph_context_latency_seconds",
    "Graph context assembly latency in seconds",
    ["phase"],
    buckets=GRAPH_LATENCY_BUCKETS,
)

GRAPH_CONTEXT_RESULTS = Counter(
    "core_api_graph_context_results_total",
    "Graph context results by source",
    ["source"],
)

GRAPH_CONTEXT_CIRCUIT_STATE = Gauge(
    "core_api_graph_context_circuit_state",
    "Graph context circuit breaker state (0=closed, 1=open, 2=half_open)",
    ["state"],
)

ENTITY_EXTRACTION_ENTITIES = Counter(
    "core_api_entity_extraction_entities_total",
    "Entities extracted by type",
    ["type"],
)

# --- Authorization metrics ---

AUTHZ_DECISIONS = Counter(
    "authz_decisions_total",
    "Story authorization decisions",
    ["decision", "reason", "service"],
)

AUTH_LOGIN_REJECTIONS = Counter(
    "auth_login_rejections_total",
    "OAuth/OIDC login callback rejections (CSRF/PKCE binding, unverified email, etc.)",
    ["service", "provider", "reason"],
)

CSRF_REJECTIONS = Counter(
    "core_api_csrf_rejections_total",
    "Mutating requests rejected because Origin/Referer did not match the configured app URL",
    ["path"],
)

# --- Media upload integrity metrics ---

MEDIA_CONFIRM_REJECTED = Counter(
    "core_api_media_confirm_rejected_total",
    "Media upload confirmations rejected after checking the stored object",
    ["reason"],  # oversize | size_mismatch | missing
)

MEDIA_FILE_DELETE_FAILURES = Counter(
    "core_api_media_file_delete_failures_total",
    "Media file deletions in storage that failed and were kept for retry",
)

STORY_ATTACHMENTS = Counter(
    "core_api_story_attachments_total",
    "Story attachment writes",
    ["action", "role"],  # action: attach | detach; role: source | illustration
)

STORY_TELLER_CHANGES = Counter(
    "core_api_story_teller_changes_total",
    "Story teller changes",
    # kind: subject | member | person | new | cleared; actor: author | teller
    ["kind", "actor"],
)

PERSONS_REMOVED = Counter(
    "core_api_persons_removed_total",
    "Person records removed",
    # reason: unused (last use removed) | account_deleted (linked member left)
    ["reason"],
)

# --- AI rate-limiting metrics ---

AI_RATE_LIMIT_REJECTIONS = Counter(
    "ai_rate_limit_rejections_total",
    "AI endpoint requests rejected by the per-user frequency limiter",
    ["service", "bucket"],
)
AI_CONCURRENCY_REJECTIONS = Counter(
    "ai_concurrency_rejections_total",
    "AI endpoint requests rejected by the per-user concurrency guard",
    ["service", "bucket"],
)
AI_RATE_LIMIT_USAGE_RATIO = Histogram(
    "ai_rate_limit_usage_ratio",
    "Observed count / threshold at each frequency-limit check (fleet-wide distribution, not per-user)",
    ["service", "bucket"],
    buckets=(0.25, 0.5, 0.75, 0.9, 1.0),
)
AI_CONCURRENCY_ACTIVE = Gauge(
    "ai_concurrency_active",
    "Current in-flight LLM operations per bucket on this pod",
    ["service", "bucket"],
)

# --- Story versioning / save-path metrics ---

STORY_VERSION_MINTS = Counter(
    "core_api_story_version_mints_total",
    "Story versions created, by boundary reason",
    ["reason"],
)

STORY_CHANGE_SUMMARY = Counter(
    "core_api_story_change_summary_total",
    "Change-summary generation outcomes "
    "(generated, fallback_timeout, fallback_error, fallback_concurrency)",
    ["outcome"],
)

STORY_CHANGE_SUMMARY_DURATION = Histogram(
    "core_api_story_change_summary_duration_seconds",
    "Background change-summary LLM call latency in seconds",
    buckets=AI_LATENCY_BUCKETS,
)

STORY_SAVE_DURATION = Histogram(
    "core_api_story_save_duration_seconds",
    "Story save-path latency in seconds",
    ["minted"],
    buckets=GRAPH_LATENCY_BUCKETS,
)

# --- Knowledge layer metrics ---

KNOWLEDGE_CLAIMS_UPSERTED = Counter(
    "core_api_knowledge_claims_upserted_total",
    "Knowledge claims written or re-confirmed by a per-story replace",
    ["predicate", "source"],
)

KNOWLEDGE_VOTES = Counter(
    "core_api_knowledge_votes_total",
    "Review mark changes on knowledge claims (confirm, dispute, withdraw)",
    ["vote"],
)

KNOWLEDGE_BACKFILL_STORIES = Counter(
    "core_api_knowledge_backfill_stories_total",
    "Stories processed by the knowledge backfill, by outcome",
    ["outcome"],
)

KNOWLEDGE_READ_DURATION = Histogram(
    "core_api_knowledge_read_duration_seconds",
    "Knowledge read latency in seconds",
    ["operation"],
    buckets=GRAPH_LATENCY_BUCKETS,
)

# --- World change log metrics ---

WORLD_CHANGES = Counter(
    "core_api_world_changes_total",
    "World change log rows appended, by change kind",
    ["kind"],
)

# --- World snapshot metrics ---

WORLD_SNAPSHOT_DURATION = Histogram(
    "core_api_world_snapshot_duration_seconds",
    "World snapshot read latency in seconds, by mode (full, delta, not_modified)",
    ["mode"],
    buckets=GRAPH_LATENCY_BUCKETS,
)

WORLD_SNAPSHOT_BYTES = Histogram(
    "core_api_world_snapshot_bytes",
    "Size of a served World snapshot body in bytes",
    buckets=(1_000, 5_000, 25_000, 100_000, 250_000, 500_000, 1_000_000, 5_000_000),
)

# --- World waiting metrics ---

WORLD_WAITING_DURATION = Histogram(
    "core_api_world_waiting_duration_seconds",
    "World waiting read latency in seconds",
    buckets=GRAPH_LATENCY_BUCKETS,
)

# --- World questions metrics ---

WORLD_QUESTIONS_DURATION = Histogram(
    "core_api_world_questions_duration_seconds",
    "World questions read latency in seconds",
    buckets=GRAPH_LATENCY_BUCKETS,
)

WORLD_QUESTION_RESPONSES = Counter(
    "core_api_world_question_responses_total",
    "Question responses recorded (answered, put_away); a conversation start counts "
    "as answered",
    ["response"],
)

# --- World app-state metrics ---

WORLD_STATE_WRITES = Counter(
    "core_api_world_state_writes_total",
    "World app-state writes and removals, by scope (shared, me) and outcome",
    ["scope", "outcome"],
)

# --- World event stream metrics ---

WORLD_EVENT_STREAMS = Gauge(
    "core_api_world_event_streams",
    "World event streams currently open in this process",
)

WORLD_STREAM_REFUSALS = Counter(
    "core_api_world_stream_refusals_total",
    "World event stream requests refused after access was granted "
    "(disabled, user_limit, process_limit)",
    ["reason"],
)

WORLD_EVENTS_SENT = Counter(
    "core_api_world_events_sent_total",
    "World events written to subscribers' streams, by event name",
    ["event"],
)
