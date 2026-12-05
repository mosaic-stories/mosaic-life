## 1. Local runtimes and dependency compatibility

- [x] 1.1 Confirm the latest patch releases and their availability through nvm, uv, GitHub Actions, and the official Docker tags. Update repository pins, install the selected versions on this Mac, and activate them for Mosaic Life. Verify `node --version` and `uv run python --version` from the documented project directories.
- [x] 1.2 Update Python metadata and type-checking configuration, resolve any Core API compatibility fixes, and lock targeted dependency updates. Verify clean installation on macOS arm64 and Linux amd64, run `just validate-backend` and the Core API pytest suite, and compare the generated World OpenAPI contract against the checked-in artifact.
- [x] 1.3 Update the web Node engine and review Vite, Vitest, Playwright and other web dependencies. Update active npm and pnpm locks as needed. Verify clean `npm ci` and pnpm frozen installs, `just validate-frontend`, web tests and a production frontend build.
- [x] 1.4 Review and lock Python and Node dependencies for docs. Verify clean installs and a full documentation build including OpenAPI and TypeDoc generation.
- [x] 1.5 Apply the approved Node version to CDK and review its CLI, library, and Node types. Verify `npm ci`, `npm run build` and CDK synthesis for staging and production, compare templates with the baseline, and record any runtime support warnings.

## 2. Build and release configuration

- [ ] 2.1 Wire the checked-in versions into CI, World contract, E2E, docs, and CDK workflows. Update active developer setup guides. Confirm the jobs print the expected versions and pass their existing checks, including Helm template rendering.
- [x] 2.2 Update Core API, web and docs image builds and the Compose web image. Verify clean builds using locked dependencies for Linux amd64 and rebuild under local Compose. Check the Core API image's Python version, the web and docs build-stage Node version, the docs builder's Python version, and that the final images start.
- [ ] 2.3 Verify the normal staging release selects the rebuilt images, runs the Core API migration task successfully before switching services, and serves the new API and web assets. Record the release evidence before production promotion through the existing workflow.

## 3. End-to-end verification

- [ ] 3.1 Start the rebuilt local Compose stack and drive sign-in, legacy/story viewing and editing, the frontend-to-API request path, and an SSE flow with the project's development configuration. Run the affected Playwright flows. Record the versions, service health, migration result, and observed behavior in this checklist or the PR.

## Verification recorded on December 4, 2026

- Local nvm Node v26.14.0 and uv Python 3.15.2 were installed and selected by the repository pins. Both Compose services reported the same versions.
- Backend lint, formatting, and types passed. The full pytest run reported 1,956 passed and three skipped. The PostgreSQL-specific World concurrency test passed separately on a disposable pgvector Compose database. Regenerated World OpenAPI and SDK output matched the committed files.
- Frozen npm and pnpm installs, frontend lint and types, both production builds, and all 649 unit tests passed. pnpm coverage and the Storybook build passed. Web dependency updates included TipTap, Storybook, Vite, Vitest, React Router 6, and PostCSS. npm audit reported 15 web advisories after the compatible changes, down from 41. Major upgrades needed to address the remaining advisories were deferred.
- The docs build produced OpenAPI and both TypeDoc outputs under the new runtimes. Strict MkDocs passed with the generated TypeDoc output. The release docs image passed `nginx -t`.
- The existing pinned CDK toolchain compiled on Node 26. The staging and production templates matched Node 22 output after excluding the CDK analytics resource. Existing subnet warnings were present on both versions. Helm rendered the production, staging, and preview values locally.
- Core API and web release images built for Linux amd64. The Core API release image reported Python 3.15.2 and Alembic head `c6f1a9d37e52`. The web build reported Node v26.14.0.
- In local Compose, the API returned healthy and ready, reported the same Alembic head, and served the auth-provider endpoint via the Node 26 frontend proxy. The sign-in endpoint returned a Keycloak redirect. All 33 Chromium Playwright tests passed against the Compose web app, including story-evolution and SSE scenarios using the suite's mocked API. An authenticated walkthrough against live local data remains open.
- Workflow definitions passed local validation. GitHub Actions and the ECS staging and production releases still need to run through the repository's normal review and release flow.
