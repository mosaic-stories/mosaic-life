## 1. Approval

- [x] 1.1 Record human approval of Option A, then validate the proposal with openspec validate evolve-stream-opening-response --strict.

## 2. Incremental opening display (target one PR under 400 implementation/test LOC)

- [x] 2.1 Append seed chunks to one transient assistant message in the shared conversation store; render the transcript during initialization, preserve the input lock, reconcile saved history once, and handle partial failures/retry/reset. Validate with hook/component tests covering chunk-before-done, summary mode, remounts, 204, history reconciliation, and late chunks after cancellation, plus just validate-frontend.
- [x] 2.2 Add a staged SSE browser regression that asserts the first chunk is visibly rendered before releasing a later chunk or done, checks the composer remains unavailable, and verifies one final message on desktop/mobile. Run the affected Playwright flows and just validate-frontend.

## 3. Running flow verification

- [ ] 3.1 Drive Start chat in the running Compose stack and record first-chunk display before completion, input gating, tool switch during streaming, completion, partial failure/retry, and discard; verify existing-history reveal makes no generation request. Record whether the model/transport delivered incremental chunks separately from whether the UI rendered them. If the local provider remains unavailable, record that limitation and retain the unfinished live verification gate.

## Verification evidence — November 29, 2026

- Option A approved in this conversation; `openspec validate evolve-stream-opening-response --strict` passed.
- `just validate-frontend`: ESLint and TypeScript passed.
- Workspace and shared AI chat hook tests: 78 passed. Targeted coverage of useConversationSeed and AIChatTool: 100% lines, 90.54% branches.
- Playwright against the running Compose web app at localhost:5173: 12 passed. Four added checks stage a real ReadableStream in the browser, with completion withheld until after text assertions. They verify incremental desktop/mobile openings, incremental Discuss summaries, preservation across tool remounts, partial failure/retry, and exactly one final response. All eight earlier Start chat regressions also passed.
- Live Compose verification used a temporary QA account/story and a temporary streaming HTTP proxy to the actual API. The proxy pipes upstream bytes directly and matches the API's configured development Origin without changing application settings. Workspace entry made zero POST requests; Start chat initiated generation. The browser received one error event and zero text chunks; the UI showed retry feedback and kept the composer unavailable. The local provider still cannot generate an opening, so live successful chunk delivery, partial response/retry, and completion remain unverified. Task 3.1 remains unchecked for this reason.
- Temporary QA records, cookie file, local Playwright override, and streaming proxy were cleaned up. No backend, dependency, or infrastructure changes were required.
