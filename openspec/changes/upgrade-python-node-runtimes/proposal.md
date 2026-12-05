## Why

Mosaic Life pins Node.js 22.22.1 and Python 3.12 across development, CI, and image builds. Align these environments on the newest production release lines and review dependencies for compatibility and security as part of the move.

## What Changes

- Adopt Node.js 26 LTS and stable CPython 3.15. The releases available on December 4, 2026 are Node.js 26.14.0 and Python 3.15.2. Confirm the latest available patches when implementation starts. [Node.js 26.14.0](https://nodejs.org/en/blog/release/v26.14.0) · [Python 3.15 release schedule](https://peps.python.org/pep-0790/)
- Install and activate the selected runtimes for this checkout on the local machine. Update repository version pins, package metadata, development guides, and Compose.
- Align GitHub Actions jobs that run application, documentation, E2E, and infrastructure tooling. Build the deployable core API with the selected Python and build the frontend and docs assets with the selected Node. The docs build also uses Python.
- Review dependency updates across the core API, web, docs, and CDK. Record the proposed package changes and reasons, update the relevant lockfiles, and verify clean installs on the supported platforms.

## Capabilities

### New Capabilities

### Modified Capabilities

- `lean-runtime-operations` gains requirements for version parity across local development, CI, and the production image build and migration paths.

## Impact

- Local runtime managers, `.nvmrc`, Python interpreter selection and metadata, the web engine range, and contributor setup docs.
- Core API and docs `uv.lock` files and the active npm and pnpm lockfiles under `apps/web`, `apps/docs`, and `infra/cdk`.
- GitHub Actions CI, E2E, docs and CDK jobs, Core API and web release image builds, the Compose stack, and the ECS migration task that uses the core API image.

## Non-goals

- Product features, API contracts, database schema changes, and infrastructure topology changes.
- A package-manager migration or a broad framework upgrade.

## Open Questions

- Resolved on December 4, 2026. The maintainer selected Option A, using Node 26 across all Node tooling, including CDK.
