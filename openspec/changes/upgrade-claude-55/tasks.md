## 1. Configuration and coverage

- [x] 1.1 Update Claude family defaults, catalogs, preference choices, and model documentation; verify alias resolution and routing with focused tests.
- [x] 1.2 Run backend/frontend validation and relevant tests; validate the OpenSpec change.

Validation: `just validate-all` passed (Ruff, formatting, MyPy, ESLint, TypeScript). Focused backend suites passed: 111 tests covering defaults/overrides, catalog parity, Bedrock and LiteLLM adapters, provider contracts, entity extraction, intent analysis, change summaries, and settings routes. `openspec validate upgrade-claude-55` passed.

## 2. Runtime verification

- [x] 2.1 Exercise the affected flow in the running Compose stack, record model selection/generation evidence and any environment limitations.

Runtime evidence:
- Playwright against Compose at `http://localhost:5173`: verified Sonnet 5.5 default display, both 5.5 choices, and saving the Haiku 5.5 alias. Auth/preferences/layout API responses were mocked; the actual app and UI ran in Compose. One test passed.
- Direct Bedrock through the Compose API adapter: both `claude-haiku-5-5` (96 output tokens) and `claude-sonnet-5-5` (4096 output tokens) returned `OK`.
- Actual entity-extraction service with Sonnet 5.5 extracted Robert/Susan and Portland/Washington Park from synthetic story text.
- Actual change-summary service with Haiku 5.5 returned a specific description of the added location detail and picnic event, rather than its fallback.
- Existing AWS SSO credentials were refreshed after the first smoke attempt could not refresh the container's read-only credential mount; subsequent calls succeeded.
- Local Compose explicitly overrides models with Qwen. These overrides were preserved; verification selected Bedrock only in isolated exec processes. Production knowledge flags remain unchanged.
