## Context

The application has two evolution implementations. The active `/legacy/:legacyId/story/:storyId/evolve` route imports `evolve-workspace`, which uses lazy session creation, conversation personas, context extraction, rewrite/diff review, and manual/accepted drafts. A separate `story-evolution` feature implements an older elicitation → summary → style selection → drafting → review workflow, but is not referenced by the router or active workspace.

The backend retains routes and service functions for both workflows. Issue #63 requests removal of the superseded phased implementation without changing the active workspace.

## Goals / Non-Goals

**Goals:**

- Remove unreachable legacy UI and backend code.
- Preserve active evolve-session lifecycle and first-AI-action behavior.
- Preserve existing database rows and avoid a destructive migration.
- Remove focused tests for code that no longer exists.

**Non-Goals:**

- Preserve backward compatibility for obsolete phase, summarize, generate, or revise endpoints.
- Remove session infrastructure still used by the active workspace.
- Rework the rewrite or conversation implementations.

## Decisions

### 1. Remove legacy code completely

**Choice:** Delete the old `story-evolution` frontend feature and the old workflow-only frontend/backend symbols.

**Rationale:** The current router only imports `evolve-workspace`, and no active caller uses the phase, summarize, or generate/revise operations. Complete removal is clearer than retaining compatibility wrappers.

**Alternative:** Add deprecation wrappers and retain old fields/endpoints for compatibility.

**Trade-off:** External clients that call legacy endpoints would receive 404/405 responses. There are no in-repository callers and the issue identifies this workflow as superseded.

### 2. Keep session/session-conversation infrastructure

**Choice:** Retain `StoryEvolutionSession`, session start/active lookup, accept, discard-active, and manual draft save.

**Rationale:** These are used by the active workspace and by the lazy-session contract.

**Alternative:** Delete the whole evolution subsystem.

**Trade-off:** Some session fields and model methods may remain until usage is re-evaluated, avoiding a risky data migration.

### 3. Remove workflow fields only when no active call uses them

**Choice:** Do not add a database migration in this change. Remove code-level phase/summarize/generation state only where it is exclusive to the legacy workflow, but leave existing database schema unchanged for deployed compatibility and history preservation.

**Rationale:** Issue #63 is code cleanup, not a storage migration. A column/table removal would require separate rollout, backfill, and rollback planning.

**Alternative:** Add an Alembic migration for immediate schema removal.

**Trade-off:** Some columns remain in the database even though application code no longer reads them.

## Risks / Trade-offs

- [Risk] An unsearched external client calls a legacy endpoint. → Mitigation: repository-wide call search and route tests confirm no internal dependency; API removal is explicit and no compatibility requirement exists.
- [Risk] Removal accidentally drops behavior shared with the active workspace. → Mitigation: keep session lifecycle, accept/discard/manual-save operations and run both backend and frontend validation suites.
- [Risk] Existing sessions contain legacy-only fields. → Mitigation: leave database columns and only remove code-level use; no migration or data loss occurs.

## Migration Plan

Deploy application code only; no migration is required. Rollback is code rollback. Because no database objects or data are changed, no data rollback is needed.

## Open Questions

None.
