## Why

The user's follow-up to `evolve-explicit-start-chat` reports that the opening appears all at once instead of streaming. The seed API already emits SSE chunks, but the new frontend discards them and hides the transcript until initialization completes.

## What Changes

- After Start chat, display the opening or Discuss summary progressively as SSE chunks arrive.
- Show starting feedback before the first chunk and retain the input lock until generation completes.
- Keep partial generation across tool remounts; reconcile the completed response with saved history without duplication.
- Show interrupted text as failed, with a clear retry action; remove the failed local placeholder before retrying against authoritative history.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `evolve-workspace`: Add observable incremental rendering of user-requested openings and summaries.

## Non-goals

Changing Start chat activation rules, normal reply streaming, model providers, APIs, authentication, infrastructure, dependencies, or the model's time to produce its first chunk. No artificial typing animation.

## Open Questions

None. The user approved Option A in this conversation: reuse the shared message store and existing streaming renderer, including visible failed partial text and retry.

## Impact

Frontend only: useConversationSeed, AIChatTool, and hook/component/Playwright tests. Reuse existing SSE and message-store contracts. The prior `evolve-explicit-start-chat` change supplies activation, cancellation, and retry behavior; this follow-up supersedes only its completed-opening display timing. Existing main specs and unrelated changes remain untouched.
