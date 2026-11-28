## 1. Frontend removal

- [x] 1.1 Delete the inactive `story-evolution` React feature and its unit tests.
- [x] 1.2 Remove obsolete phase/summarize/generate/revise functions from evolution API helpers and hooks.
- [x] 1.3 Verify the active Evolve workspace still imports and exports only retained session APIs.
- [x] 1.4 Run `just validate-frontend` and focused frontend tests.

## 2. Backend removal

- [x] 2.1 Remove legacy phase, summarize, generate, revise, and single-session discard routes.
- [x] 2.2 Remove workflow-exclusive route/service entry points and code-level test coverage from the evolution modules.
- [x] 2.3 Remove obsolete schemas and tests for the deleted workflow.
- [x] 2.4 Leave session lifecycle, manual draft, accept, discard-active, conversation, and rewrite behavior intact.
- [x] 2.5 Run `just validate-backend` and focused backend tests.

## 3. Repository verification

- [x] 3.1 Search for remaining imports/references to removed legacy UI symbols and endpoints.
- [x] 3.2 Start the compose stack and verify the active Evolve workspace and retained evolution APIs are responsive.
- [x] 3.3 Run `openspec validate` for the change.
