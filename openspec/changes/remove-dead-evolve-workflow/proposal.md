## Why

The phased story-evolution workflow was superseded by the lazy-session Evolve workspace, but its route components, API helpers, backend endpoints, service methods, schemas, and tests remain in the repository. Keeping both implementations creates maintenance ambiguity and leaves code that cannot be reached by the current UI.

Requirement source: GitHub issue #63.

## What Changes

- Remove the inactive `story-evolution` React feature and its unit tests.
- Remove frontend API/hooks dedicated only to phase summarization, draft generation, revision streaming, and phase advancement.
- Remove backend routes and service methods dedicated only to the phased elicitation-to-review workflow.
- Remove workflow-only schemas, model fields/transitions, and tests after the active lazy-session behavior is preserved.
- Keep session creation, active-session lookup, manual draft save, discard-active, accept, conversation, rewrite, context, and version behavior intact.

## Capabilities

### New Capabilities

- None.

### Modified Capabilities

- `evolve-workspace`: The supported evolve experience is explicitly the lazy-session workspace implementation; legacy phased UI/API behavior is no longer part of the supported surface.

## Impact

- Frontend: `apps/web/src/features/story-evolution/`, evolution API helpers/hooks.
- Backend: `story_evolution` routes/service/model/schema modules and focused tests.
- Database: No new migration; existing evolution-session tables and retained session fields remain.
- API: Legacy phase/summarize/generate/revise endpoints are removed.
- OpenTelemetry: No new spans or metric names; existing retained-session spans remain unchanged.

## Non-goals

- Removing the evolution-session model or lazy-session lifecycle used by the current Evolve workspace.
- Changing rewrite, conversation, context extraction, version history, discard, or finish behavior.
- Dropping database history or adding a destructive schema migration.

## Open Questions

- None. Issue #63 authorizes removal of the superseded workflow and the existing implementation is not routed by the application.
