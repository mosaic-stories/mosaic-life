## Context

A recording becomes a private draft: `createCapture` (kind `recording`) queues an `audio.transcribe` job, the job stores a transcript as derived text and `make_draft` creates the story with the audio attached as a `source`. If transcription fails, the capture is `ready` with `transcript.status = "failed"`, the draft exists, and the transcript is empty. See `openspec/changes/recording-to-story/design.md` for the pipeline.

`retryCapture` already handles this state. `_retryable()` in `services/core-api/app/services/capture/create.py` is true for `failed`, and for `ready` with `transcript_status == "failed"` and a story. A retry queues a fresh `audio.transcribe` job. When it finishes, `_finish_retry` fills the draft body only if it is still empty (or only the question quote). `getCapture` and `listCaptures` report `can_retry` from the same check.

The web app reaches retry only from `CaptureProgressPage`. That page navigates to the draft when the capture is ready and has no transcript reason, and the draft screen has no route back. The recording panel (`AudioWithTranscript`, shown by `SourcesPanel` on the edit screen and the reading page) shows the audio and any transcript lines, and nothing when there are none.

What a story knows about its capture: nothing. `WorldAttachmentWithMedia` carries the media, role and position, not a capture id. `GET /captures` returns the caller's newest 20 captures in the legacy, optionally only those not `ready`. A story made from a capture is `ready`, so `open=true` never returns it.

## Goals / Non-Goals

**Goals:**
- From the edit screen, a member can start another transcription when a recording has none, from any device.
- The result shows up without a reload.
- Only the capture's owner sees the action.

**Non-Goals:**
- Anything in the proposal's Non-goals.
- Changing retry rules, limits or the draft-fill rule.

## Decisions

### 1. How the web app finds the capture for a story (proposal open question 1)

| Option | Cost | Trade-off |
| --- | --- | --- |
| A. Filter `listCaptures` (newest 20) on the client by `story_id` | None in the backend | Wrong for any story whose capture is not among the newest 20 in that legacy. It fails silently, which is the very case this change exists for (an old draft). |
| **B. Add `story_id` as an optional query filter on `listCaptures`** | One optional parameter, one `WHERE`, regenerate contract and SDK | Additive; the lookup is exact and still limited to the caller's own captures. |
| C. Put `capture_id` on story attachments | Changes the attachment schema read by the reading page and the SDK | Touches a path every reader uses, to serve an author-only action. |

**Recommendation: B.** `GET /captures?story_id=<uuid>` returns at most one capture (a story comes from one capture). `list_own_captures` takes an optional `story_id`; the route adds a `story_id: UUID | None` query parameter. `story_id` and `open=true` may be combined (the result is then empty, since a story's capture is `ready`); no special case is needed.

Contract: edit `contracts/world-v1.openapi.json` through `just world-openapi`, regenerate `apps/web/src/sdk/world/schema.d.ts` through `just world-sdk`, and extend the `listCaptures` wrapper in `apps/web/src/sdk/world/captures.ts`. Only the SDK folder names `/api/world` paths.

World change log: no write path changes, so no `note_change` call is added.

### 2. Where the action lives

`AudioWithTranscript` is shared by the edit screen and the reading page, and readers must not see the action. It gets one optional prop, `emptyAction?: ReactNode`, rendered only when there are no transcript lines. `SourcesPanel` passes it through, and `StoryEditPage` supplies it. The reading page passes nothing. The panel stays presentational; the capture lookup and retry live in a new component `TranscribeAgain` in `features/capture/components/`.

`TranscribeAgain({ legacyId, storyId })`:
1. Looks up the capture with `useStoryCapture(legacyId, storyId)`, which calls `listCaptures(..., { storyId })` and takes the first entry. It only runs for a story that has an audio source, and not while the story is being created.
2. Renders nothing when there is no capture, the capture is not a recording, or `can_retry` is false. This covers other members (the lookup returns only their own captures), `unavailable` transcripts and captures already being read.
3. Otherwise renders a "Transcribe again" button and, under it, the plain-language reason from `capture.transcript.reason`.
4. On press, calls the existing `useRetryCapture`. The capture comes back `pending`; the component then shows "Writing down your recording. You can keep working; the transcript will appear beside it." and polls `useCapture` (already refetching while pending) until the transcript is `made` or `failed`.
5. When the transcript is `made`, invalidates `derivedTextKeys.media(legacyId, mediaId)` and the story attachments query so the lines appear. When it is `failed` again, it shows the reason and the button again. A 429 shows the existing limit wording from the capture flow.

Draft text: the draft body is filled by the job only if it is still empty; the working message says the member's own text stays as it is (proposal open question 2). The editor does not reload the body on its own, so the member is told the text may have changed and the story edit page's existing refetch-on-focus behaviour is relied on; if the body was filled, the editor shows it when the story query refreshes. This is verified in the end-to-end task, and if it does not refresh, the task adds an explicit story refetch after `made`.

### 3. Copy

Warm, brief, no blame. Button: "Transcribe again". Working: as above. Failure after a retry reuses the server's reason ("We couldn’t write down the recording. You can try again."). No technical detail.

### Observability

- **Backend:** the `listCaptures` filter adds a `story_id` attribute to the existing span for the route; no new span or metric. `retryCapture` already emits `capture.retry`, `capture.retried` (log) and `CAPTURES_TOTAL{outcome="retried"}`.
- **Failure visibility (already shipped in `de739e4`):** `capture.transcribe.failed` now logs `error`, the AWS error code or exception type.
- **Frontend:** no new telemetry; the retry mutation's errors surface in the UI and the existing request logging.

## Risks / Trade-offs

- **[The editor does not show a body filled by the job]** → Checked in the end-to-end task; add an explicit story refetch when the transcript becomes `made` if it does not refresh.
- **[A member presses it repeatedly]** → `retryCapture` answers 409 unless the capture is retryable and counts each retry against the capture limit; the button is disabled while a retry is pending or the capture is not retryable.
- **[A second request per edit screen load]** → One small `GET /captures?story_id=` for stories with an audio source only, cached by TanStack Query.
- **[`recording-to-story` not archived]** → `recording-ui` is not a living spec yet, so this change adds its scenario to `story-capture`. If `recording-to-story` archives first, add one line to its "Listening with the transcript" requirement: on the edit page, a recording without a transcript offers "Transcribe again" when the member can try again.

## Migration Plan

No data change. Backend and web ship together; the filter is optional, so an older web build keeps working against a newer API. Rollback is a revert of the web change (the extra filter is harmless).

## Open Questions

Carried from the proposal; none block drafting tasks, but question 1 must be answered before apply:
1. Option A, B or C in Decision 1. Recommended: B.
2. Copy for the case where the draft already has the member's text (Decision 2, step 4).
3. Whether to show the action for `unavailable` (recommended no; follows `can_retry`).
