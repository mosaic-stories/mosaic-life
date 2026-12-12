## Why

The [capture pilot](../codify-scenario-tests/proposal.md) produces useful JSON, but it takes a manual join to see which checks support each result and how the two browser timings compare. Reviewers want a report they can open directly after a local or CI run.

## What Changes

- Give each full capture run a self-contained HTML companion to its existing JSON. Include the revision, scenario verdict, counts, linked tests, recorded timings and failures or gaps needing attention.
- Make both files available locally and in the existing GitHub Actions artifact, including when a test fails. Keep JSON ingestion and the existing failure policy intact.
- Prove the page works offline at desktop and phone widths with no raw logs, credentials or remote assets.

## Capabilities

### New Capabilities

- `scenario-html-report` covers offline human review of a single validation run.

### Modified Capabilities

None. The pending `scenario-validation` change supplies the existing results. Its archive can proceed independently.

## Impact

One small PR on top of the pilot, limited to reporting scripts, tests, the E2E artifact selection and developer guidance. No application code, new dependencies, CI limits, infrastructure or deployment changes.

## Non-goals

No new timing instrumentation, step timeline, raw assertion payloads, budget thresholds, automatic CSV generation, hosted dashboard or history store. Show only observations that the pilot already retains.

## Open Questions

1. Approve Option A (recommended) for automatic HTML alongside JSON locally and in CI, or Option B for an on-demand local conversion of saved JSON only?

## Approval

The owner approved Option A on 2026-12-11. Generate both files on every full run and publish them together.
