# Graph RAG Configuration & Operations

This page covers environment variables, local setup, persona tuning, and operational tasks for the graph-augmented RAG system. For architecture details, see [Graph-Augmented RAG Architecture](graph-augmented-rag.md).

!!! note "Current status"
    The knowledge layer is stored in PostgreSQL (`kg_nodes`, `kg_claims`, `kg_claim_evidence`, `kg_claim_votes`); there is no separate graph database (Neptune was retired in November 2026, see ADR 0003). Both `KNOWLEDGE_EXTRACTION_ENABLED` and `GRAPH_AUGMENTATION_ENABLED` are `"false"` in production and staging (`infra/config/runtime-env/`) until the rollout in the `knowledge-layer-postgres` change completes.

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `KNOWLEDGE_EXTRACTION_ENABLED` | `true` (code default; `false` in prod/staging) | Gather people, places, events and relationships from saved stories into the `kg_*` tables. |
| `GRAPH_AUGMENTATION_ENABLED` | `true` (code default; `false` in prod/staging) | AI context reads the knowledge layer. Set to `false` to fall back to embedding-only RAG. |
| `INTENT_ANALYSIS_MODEL_ID` | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Bedrock model for query intent classification. Use a lightweight model for speed. |
| `ENTITY_EXTRACTION_MODEL_ID` | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | Bedrock model for entity extraction during story ingestion. |

## Local Development Setup

The knowledge layer needs nothing beyond the Compose PostgreSQL service (host port `25432`, database `mosaic`):

```bash
docker compose -f infra/compose/docker-compose.yml up -d postgres core-api

# Inspect gathered knowledge
docker compose -f infra/compose/docker-compose.yml exec postgres \
  psql -U postgres -d mosaic -c "select type, name from kg_nodes limit 10"
```

Set `KNOWLEDGE_EXTRACTION_ENABLED=true` to gather entities when stories are saved, and `GRAPH_AUGMENTATION_ENABLED=true` to let persona conversations read them. The two flags are independent, so gathering and backfill can run before anything reads the result.

## Persona Tuning

Persona traversal behavior is configured in `services/core-api/app/config/personas.yaml` under the `traversal` key for each persona. Changes take effect on the next application restart.

### Traversal Settings

| Setting | Type | Description |
|---------|------|-------------|
| `max_hops` | int | Maximum graph traversal depth. Higher values discover more distant connections but increase latency. |
| `relationship_weights` | dict | Weight multipliers for each relationship type (0.0-1.0). Higher weight = stronger signal for that relationship. |
| `max_graph_results` | int | Maximum number of graph-discovered stories to return before access filtering. |
| `include_cross_legacy` | bool | Whether to traverse across different legacy subjects' story graphs. |
| `temporal_range` | string | Time range filter: `full` (all time), `recent` (last 10 years), `career` (working years). |

### Example: Making the Colleague Persona Broader

To make the Colleague persona discover more distant professional connections:

```yaml
colleague:
  traversal:
    max_hops: 2              # was 1 — now traverses 2 hops
    max_graph_results: 25     # was 15 — returns more results
    relationship_weights:
      FAMILY_OF: 0.2
      KNEW: 0.6
      WORKED_WITH: 1.0
      FRIENDS_WITH: 0.5
```

!!! note "Latency impact"
    Increasing `max_hops` from 1 to 2 roughly doubles graph traversal time. Monitor the `core_api_graph_context_latency_seconds` metric after changes.

### Example: Adding a New Relationship Type

To add support for a new relationship type (e.g., `MENTORED_BY`):

1. Add the weight to each persona's traversal config in `personas.yaml`
2. Ensure the entity extraction prompt in `app/services/entity_extraction.py` recognizes mentorship relationships
3. The graph traversal service will automatically include the new relationship type in queries

## Entity Backfill

When enabling the knowledge layer for the first time, existing stories need entity extraction. The backfill writes into the `kg_*` tables.

### Running Locally

```bash
cd services/core-api

# Preview what would be processed
uv run python scripts/backfill_entities.py --dry-run

# Process a small batch for testing
uv run python scripts/backfill_entities.py --limit 10

# Full backfill
uv run python scripts/backfill_entities.py
```

The script processes stories sequentially with a 0.5-second delay between each to avoid Bedrock throttling.

### Running in Production (ECS one-off task)

Run the script as a one-off task that reuses the core-api task definition (pattern in `infra/LEAN-RUNTIME.md`, "One-off script"):

```bash
ENV=prod
NETCFG=$(aws ecs describe-services --cluster mosaic --services mosaic-$ENV-core-api \
  --query 'services[0].networkConfiguration' --output json)
aws ecs run-task --cluster mosaic --launch-type FARGATE --task-definition mosaic-$ENV-core-api \
  --network-configuration "$NETCFG" \
  --overrides '{"containerOverrides":[{"name":"core-api","command":["python","scripts/backfill_entities.py","--limit","50"]}]}'
```

Output goes to the `/mosaic/$ENV/core-api` log group.

## Circuit Breaker Behavior

The circuit breaker protects the system when knowledge-layer reads fail repeatedly.

### States

| State | Behavior | Transition |
|-------|----------|------------|
| **Closed** | Normal operation — graph queries execute | Opens after 3 consecutive failures |
| **Open** | All graph queries skipped — embedding-only fallback | Transitions to half-open after 30 seconds |
| **Half-Open** | One trial request allowed | Success closes the circuit; failure reopens it |

### Monitoring

Use the Prometheus metric `core_api_graph_context_circuit_state` to monitor circuit breaker state:

- `0` = closed (healthy)
- `1` = open (knowledge reads failing, falling back)
- `2` = half-open (recovery attempt in progress)

Set up alerts for state `1` persisting beyond a few minutes — this indicates a database or query problem that needs attention.

## Disabling Graph Augmentation

To stop AI context from reading the knowledge layer and revert to embedding-only RAG:

```bash
GRAPH_AUGMENTATION_ENABLED=false
```

This is a clean toggle. Gathering on save is controlled separately by `KNOWLEDGE_EXTRACTION_ENABLED=false`; stored knowledge and review marks are kept either way.

## Troubleshooting

### Knowledge Read Failures

**Symptom:** Circuit breaker opens frequently, logs show `circuit_breaker.opened`.

**Check:**
```bash
docker compose -f infra/compose/docker-compose.yml exec postgres \
  psql -U postgres -d mosaic -c "select count(*) from kg_claims"
```

**Common causes:**
- The `kg_*` migration has not been applied (`uv run alembic upgrade head`)
- Database unreachable or under load
- A slow traversal query (see High Graph Latency)

### High Graph Latency

**Symptom:** `core_api_graph_context_latency_seconds{phase="graph"}` consistently above 500ms.

**Check:**
- Reduce `max_hops` in persona traversal configs
- Reduce `max_graph_results`
- Check database CPU and the query plans on `kg_edges`

### Entity Extraction Returning Empty Results

**Symptom:** Stories are ingested but no rows appear in `kg_nodes`.

**Check:**
- Verify `KNOWLEDGE_EXTRACTION_ENABLED=true`
- Check Bedrock model access — the extraction model must be enabled in your AWS account
- Review logs for `entity_extraction.parse_failed` — the LLM response may not be valid JSON
- Try extracting manually: check the entity extraction service logs for the raw LLM response

### Circuit Breaker Stuck Open

**Symptom:** `core_api_graph_context_circuit_state{state="1"}` persists after the database is confirmed healthy.

**Resolution:** The circuit breaker automatically transitions to half-open after 30 seconds. If the database is healthy but the circuit remains open, the half-open trial request may be failing. Check the core-api logs for the specific query that fails. Restarting the core API task resets the circuit breaker.

### Debug Mode

Add `?debug=true` to persona chat API calls to see the full context assembly metadata in the response, including:

- Intent classification and confidence
- Number of embedding vs. graph results
- Latency breakdown by phase
- Circuit breaker state
- Source types for each result
