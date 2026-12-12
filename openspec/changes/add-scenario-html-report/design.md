## Context

[scripts/check-capture](../../../scripts/check-capture) discards the raw data after the full suite and keeps a [sanitized report](../../../scripts/scenario_report.py). The existing preview Playwright report belongs to a different suite. The capture report must also represent pytest and Vitest.

## Goals / Non-Goals

Let a reviewer answer what passed, what needs attention and what was measured in one file opened offline. Limit this slice to the retained scenario evidence. A scenario verdict cannot certify every workflow step.

## Decisions

| Choice | Benefit | Cost |
| --- | --- | --- |
| A · Automatic companion (recommended) | Every full run produces matching results for humans and tools, including test failures. | Adds a rendering step and a second artifact file. |
| B · Local conversion only | Convert historical JSON with no change to CI. | Each reviewer needs the checkout and must run a command. |

For A, pass the same sanitized data used for JSON to a small standard-library renderer in `scripts/`. Keep verdict logic in one place. Publish `test-results/capture/report.html` and `report.json` from the same run. Select those two files explicitly in the existing `capture-scenarios` artifact in [.github/workflows/e2e-tests.yml](../../../.github/workflows/e2e-tests.yml). Preserve JSON and original nonzero status on failure. Avoid stale HTML on incomplete runs and report rendering errors visibly.

Show scope, revision and scenario verdict first. Separate failed, skipped, missing, unresolved and stale evidence from advisory gaps. Group scenarios by requirement and use native disclosures for exact linked test IDs and outcomes. Count unique tests by full ID. Label the fake-provider time from submit to editable text once per viewport. No inferred durations or budgets.

## Risks / Trade-offs

Use text labels alongside color, keyboard controls and wrapping for long IDs. Escape dynamic strings, allow only known status classes and numeric timings, and use a restrictive CSP with no JavaScript or network access. Never embed runner errors, media, arbitrary JSON, session data or remote fonts. Existing job summary and exit codes supply diagnostics. No new runtime OTel spans, metrics or logs.

## Migration Plan

No data migration. Existing JSON stays usable. Revert the renderer invocation, file copy and artifact selection to roll back.

## Approval

Option A was selected. See [the decision](proposal.md#approval).
