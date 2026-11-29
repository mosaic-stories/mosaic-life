Each group below is sized to land as one PR (< 400 LOC) and carries its own tests and documentation. Groups are ordered by dependency. Groups 1 to 10 ship with no visible change to users; the web section in groups 11 and 12 is the first thing anyone sees. Items marked "per Qn" refer to the proposal's open questions, all decided by the owner on 2026-11-28: review by `advocate` and above (Q2); members-only visibility with confirmed-only for `admirer` (Q3); endpoints under `/api/world/v1/legacies/{legacy_id}` (Q4); tab label "People & Places" (Q5); production graph context enabled last, after owner review (Q6).

## 1. Schema and models (PR 1)

- [x] 1.1 Add SQLAlchemy models `KgNode`, `KgClaim`, `KgClaimEvidence`, `KgClaimVote` (design D1) in `app/models/knowledge_graph.py`, add `Story.knowledge_extracted_at`, and register the models in `app/models/__init__.py`; verify `just typecheck-backend` passes
- [x] 1.2 Write the Alembic revision: four tables with check constraints, foreign keys with the cascades in D1, the partial unique index on `(legacy_id, type, name_key)`, indexes on `legacy_id`, `subject_node_id`, `object_node_id` and `story_id`, the `stories.knowledge_extracted_at` column, and the `kg_edges` view; verify `alembic upgrade head`, `downgrade -1`, `upgrade head` round-trips cleanly on the compose database
- [x] 1.3 Add database tests: a duplicate `name_key` in one legacy is rejected, an invalid status is rejected, a second mark by the same member on one claim is rejected, and deleting a legacy or a story removes the dependent rows; verify the tests pass
- [x] 1.4 Gate: `just validate-backend` and `uv run pytest` pass

## 2. Knowledge write service (PR 2)

- [x] 2.1 Create `app/services/knowledge.py` with name normalization and `claim_key` helpers; verify unit tests show names differing only by case or spacing produce the same key
- [x] 2.2 Implement the per-story replace operation (D6): ensure the legacy's subject entity exists, upsert entities and claims by key, replace that story's evidence rows, apply the orphan rule from D4, stamp `knowledge_extracted_at`, all in one transaction; verify with tests that a second story naming the same person adds evidence and no entity
- [x] 2.3 Implement confirm, dispute and withdraw with status recalculation in the same transaction (D4); verify with a table-driven test covering every combination of standing marks
- [x] 2.4 Add the spans, metrics and log events named in design.md Observability; verify a test asserts the counters increment
- [x] 2.5 Add lifecycle tests: running the replace twice changes nothing; an upsert never alters the status of a claim that has marks; an orphaned claim without marks is deleted and one with marks is kept
- [x] 2.6 Gate: `just validate-backend` and `uv run pytest` pass

## 3. Extraction writes claims (PR 3)

- [x] 3.1 Add the `KNOWLEDGE_EXTRACTION_ENABLED` setting (default true), add it to `REQUIRED_CORE_API_ENV` in `infra/cdk/lib/config/runtime-env.ts`, and set it to `"false"` in `infra/config/runtime-env/{prod,staging}.yaml`; verify `npx cdk synth` succeeds
- [x] 3.2 Change step 6 of `index_story_chunks` in `app/services/ingestion.py` to gate on the new flag and call the replace operation, mapping extraction output to predicates and evidence roles as in D1; delete `_sync_entities_to_graph`; verify an integration test with a stubbed extractor shows the expected entities, claims and evidence
- [x] 3.3 Make story deletion apply the orphan rule for the story's legacy after evidence rows cascade; verify a test shows an entity evidenced only by the deleted story is gone and one with other evidence remains
- [x] 3.4 Add tests: an extractor failure leaves indexing successful and writes nothing; the flag set to false writes nothing
- [x] 3.5 Gate: `just validate-backend` and `uv run pytest` pass

## 4. Read interface for AI context (PR 4)

- [x] 4.1 Define the `KnowledgeGraph` read interface (connections, related stories, health check) and its PostgreSQL implementation over `kg_edges`, excluding `disputed` claims (D2); verify unit tests against seeded rows
- [x] 4.2 Point `ProviderRegistry.get_graph_adapter` and the type hints in `graph_traversal.py`, `graph_context.py` and `adapters/storytelling.py` at the new interface, still gated by `GRAPH_AUGMENTATION_ENABLED`; verify `just typecheck-backend` passes
- [x] 4.3 Port the fixtures in `tests/services/test_graph_traversal.py` and `tests/services/test_graph_context.py` to database-backed contract tests covering all six traversal strategies; verify each returns the stories the fixtures expect and that a disputed claim contributes nothing
- [x] 4.4 Gate: `just validate-backend` and `uv run pytest` pass

## 5. Remove Neptune and Gremlin from the backend and local stack (PR 5)

- [x] 5.1 Delete `app/adapters/graph_adapter.py`, `neptune_graph.py`, `local_graph.py`, `graph_factory.py` and their tests; remove the `NEPTUNE_*` and `LOCAL_GRAPH_*` settings and Neptune-specific metrics; verify `grep -rn -i "neptune\|gremlin" services/core-api/app` returns nothing
- [x] 5.2 Remove the graph mirror writes from `app/services/connection.py`, `connection_request.py` and `member_profile.py` (including `_sync_relationship_to_graph`), delete `scripts/backfill_member_relationships.py`, and update `tests/test_member_profile_service.py`; verify the connection and member-profile tests pass
- [x] 5.3 Remove `gremlinpython` from `pyproject.toml` and refresh the lock file with `uv lock`; verify `uv sync` succeeds and the app starts
- [x] 5.4 Remove the `neptune-local` and `graph-explorer` services, the `neptune-data` volume and `infra/compose/neptune-local/` from the compose setup, and the Neptune lines from `justfile`; verify the compose stack starts and `/readyz` returns healthy with no graph service running
- [x] 5.5 Update developer documentation to describe the PostgreSQL knowledge layer and remove Neptune instructions: `CLAUDE.md`, `AGENTS.md`, `README.md`, `.github/copilot-instructions.md`, `docs/architecture/MVP-SIMPLIFIED-ARCHITECTURE.md`, `docs/architecture/GRAPH-AUGMENTED-RAG.md`, `apps/docs/docs/developer-guide/graph-augmented-rag.md` and `graph-rag-configuration.md`; verify `just docs-build` succeeds
- [x] 5.6 Gate: `just validate-backend` and `uv run pytest` pass

## 6. Remove Neptune from infrastructure definitions (PR 6)

- [x] 6.1 In `infra/cdk`: delete `lib/neptune-database-stack.ts`; remove the `graph` context flag and props from `bin/mosaic-life.ts`, `lib/mosaic-life-stack.ts`, `lib/staging-resources-stack.ts`, `lib/eks-oidc.ts` and `lib/constructs/core-api-permissions.ts`; remove `@aws-cdk/aws-neptune-alpha`. Keep `NEPTUNE_` in `FORBIDDEN_PREFIXES` and leave the certificate's subject alternative names untouched; verify `npm run build` passes
- [x] 6.2 Run `npx cdk diff` with the `cdk.json` context and confirm no resource changes; paste the diff summary into the PR description
- [x] 6.3 Delete the dormant `infra/helm/graph-explorer/` chart and remove the Neptune values and external-secret entries from `infra/helm/mosaic-life/`; verify `helm lint infra/helm/mosaic-life` passes
- [x] 6.4 Update `infra/LEAN-RUNTIME.md` (context flag table), `infra/EKS-RETURN.md`, `infra/DEPLOYMENT.md` and `docs/AWS.md`; verify no document instructs the reader to deploy or connect to Neptune
- [x] 6.5 Refresh the stale `context` block in `openspec/config.yaml` (Neptune, LiteLLM, Helm and EKS) and quote the third `tasks` rule so the CLI reads it as a string; verify `openspec status --change knowledge-layer-postgres` no longer prints the "Rules for 'tasks' must be an array of strings" warning
- [x] 6.6 Move the brief to `docs/design/2026-10-platform-direction/brief.md`, add a note at its top pointing to the corrections in ADR 0003, and update the links in ADR 0003 and this change; verify the links resolve

## 7. Read API (PR 7)

- [x] 7.1 Add Pydantic schemas for entity, claim, provenance, evidence and the caller's own mark (D5); verify schema unit tests
- [x] 7.2 Implement the list and detail queries with membership check, the confirmed-only rule for members below `advocate` (per Q3), evidence visibility through `visible_stories_criteria` (D3), and cursor pagination; verify query tests against seeded rows
- [x] 7.3 Add `GET /nodes` and `GET /nodes/{node_id}` under the namespace chosen in Q4, tagged experimental in OpenAPI, and register the router; verify the endpoints appear in the generated OpenAPI document
- [x] 7.4 Add the visibility test matrix from the `legacy-knowledge` spec: claim from a `personal` story, mixed evidence, another author's draft, `admirer` sees confirmed only, non-member refused; verify every scenario passes
- [x] 7.5 Regenerate the published OpenAPI document with `just docs-generate-openapi`; verify the new paths are present
- [x] 7.6 Gate: `just validate-backend` and `uv run pytest` pass

## 8. Review API (PR 8)

- [x] 8.1 Add `POST /claims/{claim_id}/confirm`, `/dispute` and `/withdraw` with the role rule from Q2, returning the claim after the mark is applied; verify repeated identical requests leave one mark
- [x] 8.2 Add tests from the `legacy-knowledge` spec: confirm, change a mark, withdraw, `admirer` refused, and a claim the caller cannot see answers as not found; verify every scenario passes
- [x] 8.3 Gate: `just validate-backend` and `uv run pytest` pass

## 9. Ownership: export and deletion (PR 9)

- [x] 9.1 Add a `knowledge` section to the user data export in `app/services/settings.py`: claims evidenced by the user's stories with entity names, predicate, status and provenance, plus the user's marks; verify an export test
- [x] 9.2 On account deletion, recalculate the status of every claim the user had marked; verify a test where the deleted user held the only confirm mark leaves the claim `proposed`
- [x] 9.3 Add tests that deleting a legacy leaves no knowledge rows for it; verify they pass
- [x] 9.4 Gate: `just validate-backend` and `uv run pytest` pass

## 10. Backfill (PR 10)

- [x] 10.1 Rework `scripts/backfill_entities.py` to write through the knowledge service: default pass over stories with `knowledge_extracted_at` null, with `--dry-run`, `--limit`, `--legacy-id` and `--all`, behind the existing AI concurrency guard; verify the dry run prints the story count and writes nothing
- [x] 10.2 Add a test that running the backfill twice leaves entity, claim and evidence counts unchanged and every mark intact; verify it passes
- [x] 10.3 Document the one-off ECS task invocation in the "One-off script" section of `infra/LEAN-RUNTIME.md`; verify the documented command matches the script's options
- [x] 10.4 Gate: `just validate-backend` and `uv run pytest` pass

## 11. Web: gathered details section (PR 11)

- [x] 11.1 Create `apps/web/src/features/knowledge/` with a typed API client for the read endpoints and TanStack Query hooks keyed by legacy and filters; verify hook tests with mocked responses
- [x] 11.2 Add the new tab (id `details`, label per Q5) to `SectionNav.tsx`, shown only to members, and render the section in `LegacyProfile.tsx` including `?tab=details`; verify the existing `LegacyProfile` and `SectionNav` tests still pass and a new test covers the tab
- [x] 11.3 Build the section: details grouped as People, Places, Events and Keepsakes; each with name, relationship note, provenance label and links to its source stories; loading, error and empty states using the copy table in design.md; verify component tests for grouping, labels and the empty state
- [x] 11.4 Delete the unused `features/evolve-workspace/hooks/useGraphContext.ts` and `api/graphContext.ts`; verify the typecheck passes and the Evolve Workspace tests are unaffected
- [x] 11.5 Add a test asserting the rendered section contains none of the words `claim`, `dispute` or `entity`, and no progress meter or score; verify it passes
- [x] 11.6 Gate: `just validate-frontend` and `npm run test` pass

## 12. Web: review actions (PR 12)

- [x] 12.1 Add the review mutations with optimistic update, rollback on failure with a retry message, and undo; verify tests for success, failure and undo
- [x] 12.2 Add the collapsed "Marked as not right" group with a control to withdraw the mark; verify a test that a detail moves there and back
- [x] 12.3 Hide review controls when the API reports the member cannot review; verify a test for the read-only view
- [x] 12.4 Make every control keyboard-operable with a label naming the detail it applies to; verify with Testing Library role and name queries
- [x] 12.5 Add a Playwright test: a member marks a detail as right, marks another as not right, undoes one; an `admirer` sees confirmed details and no controls; verify `npm run test:e2e` passes
- [x] 12.6 Gate: `just validate-frontend` and `npm run test` pass

## 13. Rollout and verification in the running stack

- [x] 13.1 In the compose stack, write a story naming a person and a place, then open the new section; record that both details appear, labelled as suggested, with the story as their source
- [x] 13.2 As a second member, confirm that details from the first member's `personal` story do not appear and no count reveals them
- [x] 13.3 Mark a detail as not right, start an AI conversation about the legacy, and confirm from the trace that the claim did not contribute; save the story again and confirm the detail stays marked
- [x] 13.4 Delete the story and confirm its details are gone; request a data export and confirm the `knowledge` section is present
- [x] 13.5 Run the backfill locally as a dry run, for real, then again; record the counts and confirm the second run changes nothing
- [x] 13.6 Confirm `/readyz` is healthy and all of the above works with only PostgreSQL and object storage running
- [ ] 13.7 Staging: set `KNOWLEDGE_EXTRACTION_ENABLED` to true, run the backfill, set `GRAPH_AUGMENTATION_ENABLED` to true, repeat 13.1 and 13.3, and record RDS CPU and freeable memory during the backfill
- [ ] 13.8 Production, with the owner's go-ahead: enable gathering, run the backfill as a one-off ECS task, have the owner review the result in the web app, then enable `GRAPH_AUGMENTATION_ENABLED` per Q6; record what was observed

## Workflow follow-up

### PR #177 Copilot review fixes (2026-11-29)

- [x] Resolve AI traversal's subject node within the requested legacy for both inferred and explicit person IDs; regression seeds an older node for the same person in another legacy.
- [x] Paginate the "Marked as not right" group and keep it reachable when the current page's identity claims are filtered out; component and browser regressions cover reaching the later page and withdrawing a mark.
- [x] Remove authored stories' knowledge during account deletion after deleting the user's marks; PostgreSQL regression confirms unmarked orphans disappear while another member's marked claim survives.
- [x] Return a nonzero backfill exit code for partial or complete batch failures; cover success, partial failure and complete failure.
- [x] Validation: `just validate-all`, 247 related backend tests, 33 knowledge frontend tests, `openspec validate knowledge-layer-postgres`, and `git diff --check` passed.
- [x] Compose verification: 45 graph-context and ownership tests passed inside core-api against isolated PostgreSQL database `mosaic_pr177_review`; Playwright against the Compose frontend at port 5173 passed all four People & Places flows (API responses mocked), including filtered-first-page pagination and withdrawal. This does not replace the outstanding staging/production rollout checks above.

- Archive the change with `/opsx:archive` after merge so the two new specs land in `openspec/specs/`.
- The final Neptune snapshots lapse on the schedule in issue #173; nothing here depends on them.
- Next change in the sequence from ADR 0003: World API foundation (snapshot with incremental sync, app state, change log and SSE, generated SDK).
