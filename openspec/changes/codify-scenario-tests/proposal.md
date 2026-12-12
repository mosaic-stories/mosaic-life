## Why

[Page-to-story §14](../archive/2026-12-08-page-to-story/tasks.md#14-docs-rollout-and-verification) leaves important checks to whoever runs the next release. Existing tests cover many individual rules, but a reviewer cannot tell which scenarios ran or whether the same captured letter stayed private, became readable and survived deletion of its draft.

## What Changes

- Close the gaps in 14.3 and 14.6 with two pytest paths on disposable PostgreSQL. Follow real captures across API calls, the worker and stored results, including one chat reply.
- Automate 14.2 at desktop and 390 px in Playwright against isolated Compose. Use three synthetic pages, a deterministic vision response per image and two member sessions. Record click-to-draft time. Keep the fast mocked layout test.
- Inventory every scenario in [story-capture](../../specs/story-capture/spec.md). Link existing and new tests by exact identity, report gaps in CI and distinguish a mapping from a passing run. Show a meaningful failure and restored pass for each new check.
- Make tests and evidence part of authoring the next change via [the workflow](../../../docs/developer/SPEC-DRIVEN-WORKFLOW.md), OpenSpec task rules and the PR template. A manual step must name its replacement test or explain the human decision or limitation.

## Capabilities

### New Capabilities

- `scenario-validation` covers repeatable checks, traceability and evidence for reviewers.

### Modified Capabilities

None. The [jobs](../../specs/background-jobs/spec.md), [derived text](../../specs/derived-text/spec.md), [usage](../../specs/ai-usage-ledger/spec.md) and capture contracts are test inputs. No product behavior changes.

## Impact

Test files in `services/core-api` and `apps/web`, test-only Compose configuration, a small report under `scripts/`, a capability mapping, workflow guidance and the selected CI wiring. The SDK fix below restores the existing [local media authentication requirement](../../specs/media-upload-integrity/spec.md). No application endpoints, schema migration, production flags or new runtime dependencies. PRs target `develop`. See [findings](findings.md), [design](design.md) and [tasks](tasks.md).

## Non-goals

No bulk backfill, OCR quality claim from fake output, changes to archived checklists, unrelated flake fixes, CI limit or branch protection changes. Fault runs (14.4–5), scheduled canaries (14.7), owner review (14.8), production enablement (14.9) and RUM are follow-ups. Approval here authorizes no staging access, external accounts, AWS resources or deployments.

## Open Questions

1. Which option in the design? Recommend **A**, separate fast checks and an isolated Compose journey with signed local test sessions and local media. This excludes Keycloak login and S3 compatibility from the deterministic check.
2. What should block now? Recommend **require the new deterministic checks and valid mappings for the first slice** on PRs to develop and main, with a nonzero exit on failure. Report existing uncovered scenarios without blocking. Alternative is report-only CI for the pilot, with mandatory local evidence. Neither changes limits or repository protection settings.

## Approval

On 2026-12-11 the owner chose Option A and immediate CI failure for the deterministic pilot and invalid mappings. Historical gaps remain visible and advisory. No adjustments to CI limits or repository protection settings.

During verification both viewports failed with HTTP 401 on the first local upload. The owner approved a narrow SDK correction and regression tests for relative `/media/` uploads. Preserve credential omission for signed external URLs.
