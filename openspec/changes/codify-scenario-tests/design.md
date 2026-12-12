## Context

[Findings](findings.md) show strong component tests but no repeatable browser path through the worker. Use the [existing workflow](../../../docs/developer/SPEC-DRIVEN-WORKFLOW.md) and test runners. Keep the smallest check that can catch each failure and one browser journey per distinct user path.

## Goals / Non-Goals

Deliver 14.3, 14.6, 14.2 and a story-capture inventory first. Keep review evidence reproducible on a laptop and in CI. Treat infrastructure, live model quality and historical backfill as separate decisions.

## Decisions

### Choose the Compose boundary

All options use the same PostgreSQL tests, Playwright assertions and scenario report. None requires external credentials.

| Option | Test setup | Benefit | Cost or risk |
| --- | --- | --- | --- |
| **A (recommended)** | Test-only HTTP fake behind the existing LiteLLM adapter, local media and signed sessions | Exercises image preparation, adapter serialization, real HTTP and worker. The fake survives a later API kill. | Maintain a small response fixture. Login, S3 and Bedrock remain separate checks. |
| B | Test-only process bootstrap installs a Python reader in the provider registry, same media and sessions | Reuses FakeReader with less HTTP machinery | Bypasses adapter parsing, diverges from server startup and loses controls on restart. |
| C | A with an ephemeral Keycloak realm and S3-compatible service | Covers actual OIDC redirects, signed cross-origin uploads and CORS | More images, realm setup, hostname and bucket setup per run. Slower and harder to diagnose. |

A needs no new production provider, login route, runtime flag or test dependency. Revisit C if failures cluster at those boundaries.

### 1. Follow the records through real requests

Use `services/core-api/tests/`, the existing ASGI client and signed headers, `kg_world` or media helpers for roles, and the World tripwires. Reuse the route helpers in `test_world_captures_routes.py` with actual local image bytes. Run the resulting job through claim and `JobWorker.run_job` with the page reader fixture. Refresh sessions across commits. Stub external indexing, model and mail I/O only where needed.

- **14.3** Take a second member's ETag before capture. Check an unchanged 304 with that tag after reading, absent draft and pages, and a 404 identical to missing media for every derived-text request. Publish that draft as private via Evolve draft save and accept with the current audience confirmation. Check 200 and a changed snapshot, actual story body, ordered sources, readable image content and the correct distinct transcription per page. Never assign published status in setup.
- **14.6** Use a fresh unpublished capture and the chat route fake from `routes/test_ai_usage_routes.py`. Compare three job-linked `page.read` rows and one `chat.message` row with expected actor, legacy, operation, provider, model, key source, reported units and one image per page. Request and download the author's export via settings. Compare ordered capture pages, state and draft ID, derived text and usage against stored results. Include another member's records as a negative control. Delete the draft via the API, reload and verify no story, null link, preserved capture, ownership, pages, bytes and text.

Provide a dedicated command that starts a disposable pgvector 16 database, derives `TEST_DATABASE_URL` only from that resource, verifies isolation **before pytest setup** and checks the actual dialect. Reject an unsafe target or silent SQLite fallback. Run only the selected integration cases there, serially. Preserve normal fast suite behavior.

### 2. One repeatable letter journey

Use `docker compose -f infra/compose/docker-compose.yml` with an additional test override and unique project. Replace inherited env files, fixed networks, published ports, ingress labels and AWS mount. Supply generated test-only settings, isolated volumes, loopback ports, local media and a separate migrated app DB. Check resolved configuration without printing secrets. Wait for readiness. Tear down only the owned project even on failure. Never edit developer `.env` or restart the developer stack.

Seed disposable local rows for an advocate, observer, legacy and a visible control story. Use the app's session signer with an ephemeral secret and matching session records in test setup only. Pass HTTP-only cookies privately to independent browser contexts, verify identities via `/api/me` and keep CSRF checks enabled. Reject non-local targets.

For A set `AI_LLM_PROVIDER=litellm`, `LITELLM_BASE_URL` to the internal fake, a test model ID, `PAGE_READING_ENABLED=true`, `PAGE_READING_MAX_EDGE_PX=1568` and `JOBS_WORKER_ENABLED=true`. Keep embeddings and any auxiliary model traffic local too. Use three distinct synthetic letter images with known dimensions below the resize limit. Validate JPEG payload and map **image identity**, independent of call order, to language-prefixed text and usage at `/v1/chat/completions`. Reject unknown inputs. Keep reviewed expected paragraphs separate from the app's tidy logic.

Use `apps/web/playwright.compose.config.ts` and `tests/journeys/` outside preview discovery. Point Chromium at Compose Vite with its API and media proxy. No route mocks. Run the same path at 1440×900 and 390×844 with fresh data. From Add Story select pages, submit, observe progress and wait for the existing draft editor. Measure from the Read button click until editable content appears. Compare all paragraphs including joined wraps, hyphenation and `[unclear]`. Check loaded images in order and open/close each matching transcription. Assert adjacent panel geometry on desktop, collapsed disclosure above text and no horizontal overflow before and after expansion on mobile. The observer must see the control story and no draft in a successful list response.

### 3. Make coverage inspectable

Use one small JSON mapping per capability under `tests/scenarios/`. Key by exact requirement and scenario heading within the capability. Link to runner, file and full test ID including relevant parameters or project. This avoids changing living specs and works across languages. Inline runner-specific tags would need several parsers. Review the actual assertions before linking, including differences such as two pages versus three.

A standard-library report under `scripts/` reads headings and runner results for the same revision. Use pytest node IDs and Playwright project/title paths, with Vitest file and full names for component links. Check collection when a reference is absent from results. Report unresolved, skipped, failed, passed and uncovered separately. Missing inventory is unknown, never green. Reject duplicate keys, stale targets and ambiguous headings. Count scenarios once even with multiple tests. Show a compact CI summary plus machine-readable details. Pin required pilot scenarios so removing the mapping cannot silently turn a failure into historical debt.

Start with all 22 story-capture headings. For the next change, select its added/modified delta scenarios before archive, reuse the same keys after archive and review renamed, removed and text-changed cases. Require a test at the lowest useful layer and a journey per new user path. Put the replacement-test or human-reason rule in `openspec/config.yaml`, the workflow and PR checklist. Enforce by review first. Expand inventory by capability on touch, without a historical coverage quota.

### 4. CI and evidence

Use existing CI runners and limits. Keep quick pytest, Vitest and preview tests independent. Run the pilot as a distinct step with its own isolated startup and real exit status, outside the existing tolerated Playwright command. Always publish the report. Record exact revision, commands, per-test outcomes, viewport and `draft_ms`. No retries masking failures. If the stack cannot fit existing limits, report that for review. Do not raise caps.

For each new check demonstrate a passing baseline, introduce a reversible local regression, capture the specific assertion failure, restore and rerun. Use isolated fixtures or temporary edits only to owned changes, never weaken shared auth or commit mutations. A missing dependency or timeout is insufficient evidence.

A failing job becomes a merge barrier only when required by repository rules. Confirm required checks separately before claiming enforcement. Target all deterministic suites on the merge candidate for main, including today's advisory preview suite after stabilization. Leave paid canaries outside PRs.

## Risks / Trade-offs

Synthetic text tests transcription handling. Accuracy of real handwriting needs a real model. Startup time can dominate execution, so share a stack across viewports and isolate records. Disable raw traces, cookies, export payloads, signed URLs and page text in published artifacts. Reuse `jobs.run`, `capture.page.read` and `core_api_job_duration_seconds`. No new application telemetry in this slice.

## Follow-ups outside this approval

- **14.4** Extend the fake with controlled failure and pause. Recreate only the isolated API when flags change. Verify disabled reading waits with zero attempts and calls, manual draft with empty body and sources, automatic resumption for a second capture, permanent bad-model failure and successful Try again after restoration.
- **14.5** Pause page three after two committed pages on separate five-page runs. Allow enough stop grace for lease release on restart. Compare final attempts of one after release and two after SIGKILL, restart and lease reclaim. Bound polling by lease and sweep intervals. Record resume time and verify one draft, five unique transcriptions and no duplicate usage.
- **14.7** Propose separate CDK for an EventBridge-scheduled Playwright Fargate task, restricted role, Secrets Manager, approved test identities, isolated legacy and cleanup. Run during approved staging uptime, record skips when down. Reuse browser steps with environment-specific setup. Run a small, separately budgeted real Bedrock canary with an approved nonpersonal real letter. No fake provider on shared staging. Require owner-approved cadence, fidelity tolerances, time, token and cost thresholds before activation.
- Emit success, draft ms, input/output tokens per page and estimated letter cost using versioned model rates under `Mosaic/{env}` on `mosaic-{env}`. Assert budgets and flag missing measurements. Correlate isolated ledger/export rows, worker duration and task CPU over the same run. Propose a private histogram collection path and task-level CPU sampling in that CDK review. Service averages alone are insufficient. Review alarm routing and spend before prod.
- **14.8–9** Owner reviews real results and explicitly decides on the prod worker. Only then a separate repo PR changes `infra/config/runtime-env/prod.yaml`, runs `npx cdk synth --quiet` from `infra/cdk` and asserts the synthesized flag. Release through CI after authorization. Production synthetics need separate consent.
- **RUM later** Reuse timing boundaries, route templates and release version. Plan sampled web-vitals and browser OTel with first-party `traceparent` and API `X-Trace-Id` when present. Keep correlation IDs out of metric dimensions. Review consent, redaction, CSP and retention before instrumentation.

## Migration Plan

No data migration. Land tests incrementally, then wire reporting. Revert pilot CI wiring first if necessary, remove test-only files and dispose of owned volumes. No live state to restore.

## Open Questions

Resolved in the [approval](proposal.md#approval). The owner selected A and immediate CI failure.

Approved option A
