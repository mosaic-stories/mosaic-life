## Context

In useConversationSeed the streamSeed chunk handler is currently `() => {}`. The hook fetches saved messages after completion; AIChatTool renders messages only when activation is ready. The server already yields each model chunk from `/api/ai/conversations/{id}/seed`. Normal chat replies already append chunks to the message store and use Streamdown's streaming mode.

This follow-up depends on `evolve-explicit-start-chat`. It supersedes that design's instruction to defer transcript display until the opening completes. The composer still waits for completion.

## Goals / Non-Goals

Goals: visibly incremental openings and summaries after Start chat on desktop and mobile; retain initialization ownership, cancellation, history reuse, and duplicate prevention. Non-goals are in proposal.md.

## Decisions

### Option A — Reuse the existing streaming message store (approved)

Once authoritative history is loaded, add one local assistant placeholder with status streaming before requesting the seed. Append arriving chunks to that conversation's placeholder, guarded by the activation cancellation signal. Render the transcript during starting as well as ready; show starting feedback before content arrives and keep the composer unavailable until ready. Streamdown already handles incremental Markdown.

On successful completion reconcile with saved messages so the placeholder is replaced by the persisted opening exactly once. Retain the streamed text while that final read is pending. A 204 loads saved history without adding an opening. Use the captured conversation identity for chunk updates; mounting the UI must never initiate a second stream.

On error mark the partial assistant message as failed and keep it visible with retry feedback. Retry reloads authoritative history and clears the failed local placeholder before requesting a new seed. A persisted opening from a lost done event is reused. Reset/discard aborts generation and ignores late chunks. The same path handles evolve_summary without duplicating cloned history.

Touched files: useConversationSeed.ts, AIChatTool.tsx, and their hook/component/browser tests. Shared message-store methods already support placeholders and appending; no new endpoint or state architecture is required. Pros: one transcript representation, survives remounts, matches normal replies. Trade-off: reconcile transient messages carefully after failures/completion.

### Alternatives considered

A separate preview string in activation state would reduce use of message-store methods, but introduces a second message representation and a visible handoff at completion. Reusing the existing renderer and store is preferred.

## Risks / Trade-offs

- Duplicate opening at completion → replace the placeholder with fetched saved history, never append both.
- Stream interruption → retain partial text as failed, keep input locked, and retry through authoritative history.
- Tool remount while generating → store owns the partial message and activation; no effect-driven seed start.
- Tests that fulfill one complete SSE body cannot prove streaming → deliver a real staged ReadableStream and assert text is visible before releasing done; include a running Compose verification.
- Transport/model buffering can still delay the first chunk → verify chunk timing separately from UI rendering; do not invent a latency promise or change infrastructure without evidence.

## Observability

Retain `ai.conversation.seed`, its `conversation_id`, `story_id`, `user_id`, and `seed_mode` attributes, existing rate-limit metrics, and `ai.seed.stream_error` logs. This frontend rendering change adds no network operation or telemetry dependency. Verification records whether a chunk rendered before done.

## Migration Plan

No data migration. Deploy through the normal repository workflow. Roll back the frontend commit to restore completed-opening display; stored conversations remain compatible.

## Open Questions

None. Option A and the partial-message error behavior above were approved in this conversation.

Request for Approval: Select Option A.
