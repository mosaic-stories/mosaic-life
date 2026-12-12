# Spec-Driven Workflow

**Status:** Active — this is the canonical description of how changes move from idea to production.
**Audience:** Humans and AI assistants (Claude Code, GitHub Copilot, Codex). Assistant instruction files (`CLAUDE.md`, `AGENTS.md`, `.github/copilot-instructions.md`) reference this document rather than restating it.

## Tooling decision

We use **[OpenSpec](https://openspec.dev)** (`@fission-ai/openspec`, initialized in this repo) as the spec-driven backbone. Its change-based model — proposal, design, tasks, and spec *deltas* that archive into living capability specs — fits our incremental, PR-scale delivery better than heavier alternatives.

We evaluated **[Spec Kit](https://speckit.org)** and are not adopting its CLI: running two scaffolds with overlapping slash commands would confuse humans and agents alike. We borrow its two best ideas instead:

- **Constitution** → we already have one: `AGENTS.md` + `docs/developer/CODING-STANDARDS.md`. Proposals never restate these; they inherit them.
- **Clarify-before-plan** → every proposal carries an explicit **Open Questions** section that must be answered by a human before implementation begins (see the gate below).

Revisit this decision only if OpenSpec stops being maintained or the workflow outgrows it.

## The pipeline

```
Requirements ──► Propose ──► Approve ──► Apply ──► Validate ──► PR ──► Archive
 (inputs)      /opsx:propose  (human)  /opsx:apply  (gates)   (merge)  /opsx:archive
```

### 0. Requirements capture (inputs)

Requirements arrive as: design-review findings (e.g. `docs/design/2026-07-ui-review/specs/`), GitHub issues, or direct product decisions. A requirement is ready for the pipeline when a human has made the judgment calls — a seed doc with unanswered "Decision:" lines is **not** ready to propose.

### 1. Propose — `/opsx:propose`

Creates an OpenSpec change (managed by the CLI under `openspec/`) containing:

- **proposal.md** — what & why. Must include **Non-goals** and **Open Questions**.
- **design.md** — how. For anything non-obvious (schema/contract changes, new dependencies, auth flows, cross-cutting concerns), present **1–3 approach options with trade-offs and a recommendation** — this preserves the AGENTS.md planning ethos inside the OpenSpec artifact.
- **tasks.md** — implementation steps, each sized so the resulting PR stays **< 400 LOC**, each ending with its validation step (see gates).
- **spec deltas** — ADDED/MODIFIED/REMOVED requirements against the living specs in `openspec/specs/`.

Name the runnable test for each added or changed scenario in `tasks.md`. Test at the lowest useful layer and include one browser journey for each new user path. A manual verification task must name the test that replaces it or explain why automation cannot cover it, such as an owner's decision to approve spending. Resolve omissions during proposal review.

Run `openspec validate` before requesting review.

### 2. Approve (human gate)

No implementation starts until a human has:
1. Answered every Open Question in the proposal.
2. Selected an approach where design.md offers options.

For assistants: if you find yourself implementing against an unapproved proposal, stop and ask. Exceptions (no proposal needed): internal refactors with no behavior change, test additions, doc fixes, CI fixes that don't affect deploy behavior.

### 3. Apply — `/opsx:apply`

Implement tasks in order. Work on `develop` or a feature branch in the main workspace (no git worktrees — they disconnect from the running compose stack). Each task lands as its own commit(s); Conventional Commits format.

#### Task routing

Assistants apply a change by handing tasks to subagents. Every task in `tasks.md` carries a routing tag right after its number, naming who should do it:

```markdown
## 2. Media read rule (PR 2)
Depends on: 1. Parallel with: 3.

- [ ] 2.1 [opus] Add `can_read_media` ... Verify with ...
- [ ] 2.2 [sonnet] Route every media read through it ... Run `just validate-backend`
```

| Tag | Who | Use for |
| --- | --- | --- |
| `[opus]` | Highest-capability subagent | Deciding or enforcing who can see what (authorization, visibility filters, export and deletion of other people's data); locking and concurrency; migrations that rewrite existing rows; a new public contract shape; anything the design calls subtle |
| `[sonnet]` | Standard subagent (the default) | Backend or frontend work against a settled design, with its tests |
| `[haiku]` | Low-cost subagent | Mechanical work with an exact recipe: regenerating the contract and SDK, config and env entries, header lines, docs pages written from the design |
| `[main]` | The orchestrating session | Verification that drives the running app or staging, and steps that need the user's judgment mid-flight |
| `[owner]` | A human | Copy review, cost approval, console checks the assistant cannot make |

Each task group header names its dependencies (`Depends on:`) and, where useful, the groups it can run beside (`Parallel with:`). The orchestrator briefs each subagent with the change's proposal, design, the relevant spec deltas and its task group, and treats a task as done only when its validation step has run.

### 4. Validate (quality gates — all changes, every time)

| Gate | Command / action | Applies to |
|---|---|---|
| Lint + types (backend) | `just validate-backend` | any `services/` change |
| Lint + types (frontend) | `just validate-frontend` | any `apps/web` change |
| Both | `just validate-all` | full-stack changes |
| Unit/integration tests | `uv run pytest` / `npm run test` | code with new behavior; ≥80% coverage on new code |
| E2E | `npm run test:e2e` (Playwright) | user-facing flows touched |
| **Verification** | Drive the affected flow in the running app (compose stack) and observe the behavior — not just tests passing | every change with a runtime surface |
| Migrations | `uv run alembic upgrade head` on a fresh DB + downgrade check | schema changes |

A task is not done because it compiles; it is done when the gate evidence exists. Record verification evidence (what was exercised, what was observed) in the tasks.md checklist or PR description.

#### Scenario evidence

Review each scenario's assertions against the proposed delta before archive. Record the revision, exact command, outcomes and any remaining gaps before merge. Recheck mappings after an edit, rename or removal, even when a scenario's title stays the same.

The first inventory covers [story-capture](../../tests/scenarios/story-capture.json). Its keys are the exact requirement and scenario titles. For example, under `Captures follow the member's data`, `Draft deleted` links to `pytest:tests/test_capture_journeys.py::test_capture_export_and_draft_deletion`. Use the full pytest node ID including parameters, Vitest file and full name, or Playwright project, file and title path. Include the linked tests in the runner. A component link proves only the behavior its assertions exercise.

Run `scripts/check-capture` from the repository root. It uses disposable Compose resources and records the draft timing for each viewport. CI fails on failed, skipped or unresolved links and missing or stale mappings. Historical gaps with recorded reasons remain visible until replaced with test IDs. Extend the report one capability at a time as changes touch them.

Open `test-results/capture/report.html` in a browser or extract the **capture-scenarios** artifact from the E2E Tests run. The page works offline. Expand a scenario to see each linked test, and use the adjacent `report.json` for ingestion. The two timings measure submission to editable text with a fake provider. Each full run replaces the local pair, including on test failure. The `backend` and `browser` subsets leave that pair unchanged.

### 5. PR

- **< 400 LOC**, squash-merge, Conventional Commit title, linked GitHub issue, and a reference to the OpenSpec change ID.
- PR description states: what changed, gate evidence, migration/rollback notes if applicable.

### 6. Archive — `/opsx:archive`

After merge, archive the change. This folds the spec deltas into `openspec/specs/` — the living, always-current description of what the system does. This is the maturity step `docs/plans/` never had: knowledge stops being frozen in dated files.

## Directory roles

| Location | Role |
|---|---|
| `openspec/specs/` | **Living truth** — current capability specs, updated only via archive |
| `openspec/` changes (CLI-managed) | In-flight work: proposal / design / tasks / deltas |
| `openspec/config.yaml` | Project context + per-artifact rules injected into AI-generated artifacts |
| `docs/design/` | Design reviews & research → requirement sources for proposals |
| `docs/plans/` | **Legacy, read-only.** Pre-OpenSpec design/plan pairs. Do not add new documents; migrate content into proposals as areas get touched |
| `docs/adr/` | Architecture decision records (unchanged) |

## Slash commands (all three assistants)

Installed by `openspec init` for Claude Code (`.claude/commands/opsx/`), Codex (`.codex/skills/`), and GitHub Copilot (`.github/prompts/`):

- `/opsx:propose` — create a change with all artifacts
- `/opsx:apply` — implement an approved change's tasks
- `/opsx:archive` — archive after merge, updating living specs
- `/opsx:explore` — think through a problem against current specs
- `/opsx:sync` — refresh spec state

Keep integrations current with `openspec update` after upgrading the CLI.

## Worked example: the July 2026 UI review

The review at `docs/design/2026-07-ui-review/` produced five seed docs with `→ Decision:` lines. The flow for each:

1. Owner answers the decision lines, flips the seed to `APPROVED` (requirements ready).
2. `/opsx:propose` referencing the seed — e.g. spec 01 becomes changes like `story-read-page`, `story-edit-page`, `evolve-lazy-sessions` (one change per coherent slice, honoring the seed's PR breakdown).
3. Approve → apply → gates → PR per slice → archive.

The seed docs remain as requirement provenance; the living specs in `openspec/specs/` become the current truth about story reading/editing behavior.
