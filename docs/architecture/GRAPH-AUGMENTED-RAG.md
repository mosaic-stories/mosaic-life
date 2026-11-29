# Graph-Augmented RAG Overview

> **Status (2026-11):** The knowledge layer is stored in PostgreSQL (`kg_nodes`, `kg_claims`, `kg_claim_evidence`, `kg_claim_votes`; see [ADR 0003](../adr/0003-postgres-knowledge-store.md)). Neptune was retired and graph augmentation is disabled in production and staging until the `knowledge-layer-postgres` rollout completes. See the [MkDocs configuration guide](../../apps/docs/docs/developer-guide/graph-rag-configuration.md).

The Graph-Augmented RAG system (implemented February 2026) enhances AI persona conversations by combining pgvector embedding search with traversals of the PostgreSQL knowledge layer. It discovers connections between people, places, events, and objects across stories to produce richer, more connected context for persona responses.

## Architecture Summary

```mermaid
flowchart LR
    Q[User Query] --> P[prepare_turn]
    P --> GCS[GraphContextService]

    GCS --> IA[IntentAnalyzer]
    GCS --> VS[VectorStore]

    IA --> GT[GraphTraversalService]
    GT --> AF[GraphAccessFilter]

    VS --> M[Merge + Rank]
    AF --> M

    M --> TB[Token Budget]
    TB --> AC[AssembledContext]

    CB[CircuitBreaker] -.->|wraps| GT
    CB -.->|wraps| AF
```

The `GraphContextService` orchestrates the pipeline: parallel intent analysis and embedding search, followed by graph traversal, access filtering, merge/rank/deduplication, and token budget formatting. A circuit breaker provides graceful fallback to embedding-only when knowledge-layer reads fail.

## Key Files

| File | Purpose |
|------|---------|
| `services/core-api/app/services/graph_context.py` | GraphContextService orchestrator + GraphAccessFilter |
| `services/core-api/app/services/intent_analyzer.py` | LLM-based query intent classifier |
| `services/core-api/app/services/graph_traversal.py` | Maps intents to graph queries |
| `services/core-api/app/services/entity_extraction.py` | Extracts entities from stories at ingestion |
| `services/core-api/app/services/circuit_breaker.py` | Three-state circuit breaker |
| `services/core-api/app/adapters/knowledge_graph.py` | KnowledgeGraph read interface + PostgreSQL implementation over `kg_edges` |
| `services/core-api/app/services/knowledge.py` | Knowledge service: writes entities, claims and evidence on story save |
| `services/core-api/app/models/knowledge_graph.py` | SQLAlchemy models for the `kg_*` tables |
| `services/core-api/app/config/personas.yaml` | Persona definitions + traversal configs |
| `services/core-api/app/config/settings.py` | Knowledge layer and graph augmentation settings (env vars) |
| `services/core-api/app/config/graph_suggestions.txt` | Graph suggestion directive for elicitation |
| `services/core-api/app/adapters/storytelling.py` | Integration point: prepare_turn() uses GraphContextService |
| `services/core-api/app/services/story_evolution.py` | Graph-enriched opening messages + pre-summarization |
| `services/core-api/app/services/ingestion.py` | Entity extraction during story ingestion |
| `services/core-api/app/observability/metrics.py` | Prometheus metrics for graph operations |
| `services/core-api/scripts/backfill_entities.py` | Backfill script for existing stories |

## Configuration Quick Reference

| Variable | Default | Description |
|----------|---------|-------------|
| `KNOWLEDGE_EXTRACTION_ENABLED` | `true` | Gather entities and claims into the `kg_*` tables when a story is saved |
| `GRAPH_AUGMENTATION_ENABLED` | `true` | AI context reads the knowledge layer |
| `INTENT_ANALYSIS_MODEL_ID` | `claude-haiku-5-5` | Bedrock model for intent classification |
| `ENTITY_EXTRACTION_MODEL_ID` | `claude-sonnet-5-5` | Bedrock model for entity extraction |

## Documentation

- **User Guide:** [AI Personas & Smart Connections](https://docs.mosaiclife.me/user-guide/ai-personas/) — End-user documentation
- **Architecture:** [Graph-Augmented RAG Architecture](https://docs.mosaiclife.me/developer-guide/graph-augmented-rag/) — Developer architecture reference
- **Configuration:** [Graph RAG Configuration & Operations](https://docs.mosaiclife.me/developer-guide/graph-rag-configuration/) — Admin/operator guide
- **Design Doc:** [docs/plans/2026-02-26-graph-augmented-rag-design.md](../plans/2026-02-26-graph-augmented-rag-design.md) — Full design rationale
- **Implementation Plan:** [docs/plans/2026-02-26-graph-augmented-rag-plan.md](../plans/2026-02-26-graph-augmented-rag-plan.md) — 24-task implementation plan (all phases complete)
