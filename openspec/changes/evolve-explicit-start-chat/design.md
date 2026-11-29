## Context

AIChatTool sends through useEnsureEvolveSession; the evolution-start route synchronously calls generate_opening_message. useConversationSeed independently runs on mount when a conversation ID exists, using a timer rather than confirmed history readiness. ToolPanel keys the chat by conversation ID, and tool/mobile transitions can unmount it. Session presence therefore cannot represent deliberate chat activation.

## Goals / Non-Goals

Goals: explicit consent to start chat, immediate loading feedback, ordered opening/history before input, and no incidental chat generation. Non-goals are in proposal.md. Keep the existing REST/session and SSE seed APIs, auth checks, rate limits, and architecture.

## Decisions

### Option A — Explicit activation on every workspace visit (approved)

Show persona selection and Start chat before exposing transcript/composer, including for restored sessions and Discuss links. Maintain activation and initialization state per persona in the workspace store; reset on workspace exit/discard, retain across tool switches. Starting an existing conversation loads and reveals history without generating a default opening. A requested evolve_summary may generate its summary only after Start chat and only once per activation flow.

Pros: matches the requested unavailable-until-start behavior; no generation on page entry. Cost: returning users click once to reveal history. Touched files: AIChatTool, workspace store, useConversationSeed, useAIChat history readiness if needed, ToolPanel/MobileToolSheet lifecycle, evolution route, and associated tests.

### Option B — Gate only new conversations

Use the same generation changes but automatically display restored history and its composer. Pros: one less click when returning. Risk: conversation availability differs between fresh and resumed sessions. Touched files: same areas, with a different activation initialization rule.

### Generation and initialization

Remove unconditional generate_opening_message from start_evolution for all triggers. Non-chat tools can retain existing session/conversation scaffolding without a chat opening. This deliberately permits empty internal conversations until chat is requested; do not redesign session storage in this slice.

Start chat uses ensureSession('chat'), awaits authoritative history loading, and explicitly requests the existing seed stream only when appropriate. Replace timer-driven mount seeding with activation-driven orchestration. Track idle, starting, ready, and error per persona independently of conversation ID. Do not mount an active chat path merely because another tool creates a conversation. Disable repeated starts and persona changes during initialization; keep progress outside components keyed by conversation ID. Prevent a null-to-ID remount from losing progress, aborting initialization, or starting another seed. After the opening completes, display the transcript and enable the composer; subsequent sends never implicitly initialize chat.

On failure, show an actionable retry and keep input unavailable until initialization settles successfully. Reload history before retry so a persisted opening is reused. If the existing best-effort seed API returns an empty result, show a recoverable failure instead of a permanently empty chat. Abort streams on workspace exit/discard; tool switching must not silently repeat generation. Check existing evolve_summary completion semantics during apply and prevent remount-driven repetition within the activation flow.

### Observability

Retain existing story_evolution.start_session and ai.conversation.seed spans, including seed-stream errors and existing AI metrics. Session creation no longer emits story_evolution.generate_opening. Use existing structured seed logs with request_id, conversation_id, story_id, persona_id, seed_mode, and outcome where available; no new metric family or frontend analytics dependency is needed.

## Risks / Trade-offs

- History fetch/seed race → await confirmed message loading, never a timer or an empty initial store snapshot.
- Repeated starts/remounts → workspace-owned in-flight state and regression tests for desktop/mobile.
- Existing route tests expect an opening → update them to assert no LLM call and verify explicit seed behavior separately.
- Summary mode can append to nonempty conversations → test it separately from default empty-conversation seeding.
- Existing uncommitted chat fix → adapt its loading/error intent and preserve unrelated work.

## Migration Plan

No database migration or dependency changes. Deploy frontend/backend together through the existing repository release workflow; do not depend on old frontend first-send behavior during verification. Roll back both parts together. Existing stored messages remain usable; empty conversations created by other tools are reused on Start chat.

## Open Questions

None. The user approved Option A on November 29, 2026.

Request for Approval: Select Option A/B.
