Scope is the deterministic pilot only. Each group targets one PR to `develop` under 400 changed lines, including tests. Estimates assume Option A. Record both approval answers before starting. Use `uv run` for Python, the base `docker compose -f infra/compose/docker-compose.yml` plus isolated test override, and Node 26.14.0 (`PATH=$HOME/.nvm/versions/node/v26.14.0/bin:$PATH`) for web checks.

## 1. PostgreSQL capture paths (PR 1, ~300 lines)
Depends on: human approval and both answers.

- [x] 1.1 [opus] Add a disposable pgvector test target and shared three-page capture helper using World routes, the test client, FakeReader and worker. Verify a non-test destination is rejected before connecting, the target has vector enabled, the engine is PostgreSQL and the existing worker test passes there.
- [x] 1.2 [opus] Add `test_private_capture_publication` for 14.3 with the ETag, missing-page comparison, private Evolve acceptance and same-observer reads in design §1. Run it with `uv run pytest` on the isolated target. Prove a suppressed publication transition fails the post-publication assertion, restore and rerun.
- [x] 1.3 [opus] Add `test_capture_export_and_draft_deletion` for 14.6 covering actual page and chat usage, authenticated export, owner isolation and retained data after deletion. Run the PostgreSQL cases, temporarily omit a usage entry from the export and demonstrate the precise failure. Restore, rerun and pass `just validate-backend`.

## 2. Isolated Compose fixtures (PR 2, ~300 lines)
Depends on: 1 for disposable resource setup.

- [x] 2.1 [sonnet] Add the Compose test override, deterministic model fake and synthetic letter fixtures in design §2. Test reordered JPEG inputs, unknown images and distinct usage responses with `uv run pytest`. Check the resolved stack has no shared network, host credentials or inherited external destinations.
- [ ] 2.2 [opus] Seed local members, a visible control and ephemeral sessions only in the disposable app database. Reject any other environment. Verify distinct authenticated identities, denied unauthenticated access, working media writes and cleanup after forced setup failure. Run `just validate-backend`.

## 3. Three-page letter in Chromium (PR 3, ~220 lines)
Depends on: 2.

- [x] 3.0 [main] Restore same-origin credentials for relative local media PUTs only, as approved after the initial 401. Verify `putUpload` against relative and signed external URLs with Vitest, then run the Compose journey and `just validate-frontend`.
- [x] 3.1 [sonnet] Add the separate Compose config and `capture-letter.spec.ts` journey for 14.2. Assert every step in design §2 and attach safe timings. Run `just validate-frontend`, relevant `npm run test` component tests and `npm run test:e2e -- --config playwright.compose.config.ts` at both widths.
- [ ] 3.2 [main] Swap two fake page responses without changing the expected body. Verify the journey fails on order or text. Restore and record both passing widths and timings. Separately run the existing preview `story-sources.spec.ts` to verify discovery stays isolated.

## 4. Scenario report and authoring rules (PR 4, ~320 lines)
Depends on: 1 and 3 for final test identities.

- [x] 4.1 [sonnet] Add a small report command and story-capture mapping. Test duplicate, missing, renamed, skipped, failed and multiply linked cases using runner output fixtures. Verify `uv run pytest` passes for the reporter and its inventory matches every current heading (22 at proposal time).
- [x] 4.2 [main] Review links against actual assertions. Show the report on current results, then remove a required mapping and rename a referenced test in temporary input. Confirm both errors identify the exact scenario, restore and recheck. Record historical gaps separately.
- [x] 4.3 [haiku] Update `openspec/config.yaml`, `docs/developer/SPEC-DRIVEN-WORKFLOW.md` and the PR checklist with one worked scenario link, local command, evidence fields and the manual-task rule. Check generated OpenSpec task instructions and run `openspec validate codify-scenario-tests --strict`.

## 5. CI and verification (PR 5, ~120 lines)
Depends on: 1–4 and selected CI policy.

- [ ] 5.1 [sonnet] Wire the same commands and sanitized report into PR CI for develop and main. Preserve current limits. Verify workflow syntax, a missing result and a failed startup produce the selected status and a visible summary, and existing check failures are never suppressed by the pilot.
- [ ] 5.2 [main] Run `just validate-backend`, `just validate-frontend`, affected pytest and Vitest suites, then repeat the PostgreSQL checks and drive the full Playwright journey against fresh running Compose. Generate the report from that revision. Record commands, isolated DB proof, status codes, usage counts, retained data, viewport times, uncovered scenarios, failure/restore evidence and cleanup here or in the PR. Verify no test data or secrets appear in artifacts.
