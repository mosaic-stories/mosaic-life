## Context

The root `.nvmrc` pins Node 22.22.1, and the core API's `.python-version` pins Python 3.12. On this Mac, the active Node is 22.23.1 from a separate tool installation, and nvm already has Node 24.15.0. uv has managed Python installations through 3.13. Project-local selection keeps Mosaic Life independent of the other tools on the machine.

Python publishes stable feature releases with a defined maintenance lifecycle. CPython 3.15 is the newest stable line and receives support through October 2031. [Python 3.15 release schedule](https://peps.python.org/pep-0790/)

## Goals / Non-Goals

Align the runtimes used by local commands, CI, and deployable image builds. Keep dependency changes small enough to attribute and reverse failures. Scope and non-goals are in [the proposal](proposal.md).

## Decisions

### Option A — Node 26 for all Node tooling (approved)

Use Node 26 for the web, docs, E2E and CDK jobs and CPython 3.15 for Core API and docs. Verify the pinned CDK CLI and library with a clean install, TypeScript compile, and staging and production synthesis. Compare the synthesized templates with the baseline and check CLI support warnings before promoting the CDK workflow. This gives developers one Node version. AWS's CDK support table currently lists Node 24 as its newest entry, so Node 26 support must be confirmed during implementation. [AWS CDK Node.js support policy](https://docs.aws.amazon.com/cdk/v2/guide/node-versions.html)

### Option B — Node 24 for CDK during the transition

Adopt Node 26 and Python 3.15 for application and docs, and use the latest Node 24 patch for CDK locally and in its deployment workflow. This keeps CDK on a version listed in AWS's support table. It requires a second local Node installation and a follow-up to move the CDK workflow to Node 26.

### Runtime pins and dependency review

- Use the root `.nvmrc` and a root `.python-version` as project defaults, with CI reading those pins wherever the setup actions support it. Reconcile the core API's subdirectory pin and Docs Docker build context so invocation directory and uv cannot silently select older Python. Use exact patch tags in the Dockerfiles and Compose image references, and verify them against the repository pins. Update active setup guides, Python package metadata and mypy target, and the web Node engine range.
- Keep npm and pnpm wherever their existing install paths are used. Confirm npm lockfile installs for the web and docs build paths and CDK, and pnpm frozen installs for web CI and Playwright. Check npm lifecycle-script behavior, native optional dependencies on Alpine/musl, and package-manager compatibility with Node 26.
- Test the current Python lock first, then upgrade the smallest set required for compatibility or security and verify both Python locks. Start with asyncpg, psycopg-binary, Pydantic/pydantic-core, greenlet, tiktoken, Uvicorn extras, gRPC and mypy/Ruff. The current lock lacks `cp315`-tagged wheels for several of these packages. Check ABI3 wheels and source builds individually, including macOS arm64 and ECS Linux amd64. If a dependency prevents a validated Python 3.15 build, record the package and failure and bring any alternate Python target back for approval.
- Review available updates and audit findings for FastAPI and its dependency stack, the frontend toolchain (Vite, Vitest, Playwright, Storybook and TypeScript), MkDocs and TypeDoc, and CDK. Record which versions changed and why. Use the existing lockfile and package-manager workflows and preserve CI-to-image dependency parity.

## Risks / Trade-offs

- The docs image copies Node from a Debian image into a Python builder. Match compatible Debian variants, verify `node --version` and `npm --version` in the builder, and check Node 26's `libatomic` requirement. [Node.js 26 LTS release notes](https://nodejs.org/en/blog/release/v26.13.0/)
- Existing virtual environments, package caches, and the Compose web dependency volume may contain artifacts for the previous runtimes. Use clean installations and refresh only affected generated dependency state, preserving database volumes.
- Keep release-path verification focused on Linux amd64 and local Compose verification on the host architecture. Package updates can change API or SDK generation, so run the existing World contract gate and investigate unexpected drift.

## Migration Plan

1. Verify exact releases and tag availability, install via nvm and uv for this checkout, and verify the resolved executables. Any host writes requiring sandbox approval can use the existing runtime managers with an approved command.
2. Land the runtime pin changes with their required dependency updates and validation. The existing release workflow builds and stages the images and runs Alembic from the same core API image before updating ECS.
3. Record the selected versions in CI/build output and smoke-test output. Use the existing ECS health checks, structured startup and request logs, and local traces and metrics to spot startup, import, or request regressions.
4. Verify staging health, web asset serving, and successful migration-task completion before production promotion through the existing branch workflow. For backout, revert the runtime and lockfile changes together through the release pipeline and use the previous repository pins locally. ECS also retains its health-based rollback. The upgrade introduces no schema migration.

## Open Questions

The maintainer selected Option A on December 4, 2026.
