## 1. Approval

- [x] 1.1 Record human selection of Option A/B and answer proposal question 1; adjust artifacts if needed and validate with openspec validate evolve-explicit-start-chat --strict.

## 2. Explicit initialization (each implementation slice under 400 LOC)

- [x] 2.1 Remove unconditional opening generation from evolution-session creation; add route regression coverage for chat and non-chat triggers while retaining session reuse and existing telemetry. Validate with focused uv run pytest route tests and just validate-backend.
- [x] 2.2 Add per-persona workspace activation/start/error state and Start chat UI for desktop/mobile; adapt existing pending-message changes, prevent sends before readiness, preserve state across conversation-ID remounts/tool switches, reset on exit/discard. Validate with focused workspace/store/AIChatTool tests and just validate-frontend.
- [x] 2.3 Make seed generation depend on Start chat and confirmed history readiness; support new/existing conversations and evolve_summary, retries without duplicated persisted openings, and cancellation on workspace exit. Replace timer-based initialization and cover history-fetch races, repeated starts, tool/persona remounts, and errors with hook/component tests. Validate with focused frontend tests, seed route tests via uv run pytest, and just validate-all.

## 3. Flow verification

- [x] 3.1 Add Playwright coverage for no chat generation on entry or non-chat actions, starting feedback, opening-before-composer, existing-history reuse, mobile/tool remounts, retry, and discard/reopen. Validate with the affected Playwright flows and just validate-all.
- [ ] 3.2 Drive the affected flow in the running docker compose stack: open/leave, save/rewrite before chat, Start chat, first send, refresh/return, switch persona/tool, mobile, Discuss summary, failure/retry, and discard/reopen. Record visible states and network/log evidence that opening generation occurs only after Start chat and does not duplicate on remount; record the relevant validation/test results here.

## Validation evidence — November 29, 2026

- Option A approved in this conversation; proposal question 1 resolved.
- `UV_CACHE_DIR=/tmp/mosaic-uv-cache just validate-all`: backend Ruff/format/MyPy and frontend ESLint/TypeScript passed. The temporary cache path avoids the sandbox restriction on the default uv cache.
- `uv run pytest tests/routes/test_story_evolution_routes.py tests/routes/test_conversation_seed.py -q`: 17 passed; existing SQLite foreign-key-cycle teardown warnings only.
- Frontend workspace and AI chat hook tests: 72 passed. Targeted v8 coverage across useConversationSeed, seed client, AIChatTool, and workspace store: 90.44% lines / 83.72% branches. Initialization hook: 100% lines and branches.
- Playwright on the Compose web app (`localhost:5173`, temporary local config with no preview server): 8 passed. Controlled API responses verify desktop/mobile startup, first prompt and streamed reply, history reuse after refresh, failed opening retry, Discuss summary gating, no chat opening on manual save/context/rewrite, and discard/reopen.
- Real Compose backend/browser verification with a temporary QA account: no POST requests on workspace entry; after Start chat, one session and an explicit seed request. The real seed failed with `ai.seed.stream_error`: the configured local LiteLLM proxy could not connect to model `Qwen3.6-27B-MLX-8bit`. The UI showed a retry error and kept the composer hidden.
- Real stored-history verification: added a synthetic saved QA opening to the temporary conversation, then exercised desktop activation, tool switching, mobile refresh, and activation again. The opening remained hidden until Start chat; afterward it rendered with an enabled composer. There were zero POST/generation requests throughout history restoration.
- Local verification details: restarted core-api because its process was running stale source. The local Vite proxy sends a localhost Origin while the API expects its configured development domain; real API verification forwarded browser requests directly to localhost:8080 with the configured development Origin. No application auth/CSRF settings were changed. Temporary QA database records were removed after verification.
- Task 3.2 remains incomplete: successful live opening/reply, rewrite/context model execution, and the remaining full real-backend flow need a working local model provider. Browser regressions with controlled responses pass; they are not a substitute for the remaining live-model gate.
