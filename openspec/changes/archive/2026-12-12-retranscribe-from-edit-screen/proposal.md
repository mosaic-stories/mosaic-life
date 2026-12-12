## Why

A recording that fails to transcribe leaves a draft with the audio and no text. The only way to try again is the capture progress page (`/legacy/:legacyId/capture/:captureId`), which sends the member on to the draft as soon as it is ready. Once they are in the draft, nothing says a transcript is missing and nothing offers another try. On staging this happened for real: a transcription bug (fixed in `de739e4`) left an empty draft, and the member had no way back to "Try again" from the edit screen, nor from another device than the one that recorded.

## What Changes

- The recording panel on the story edit screen shows a **Transcribe again** action when the recording has no transcript and the member can try again.
- The action reuses the existing `retryCapture` operation. It starts a fresh transcription and the panel says it is working; when the transcript arrives it appears beside the audio.
- The web app needs to find the capture behind a story. Today it cannot do that reliably (see design). This change adds a way to ask for the capture that made a given story.
- Copy is warm and plain, in the register of the rest of the recording flow.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `story-capture`: "A failed capture can be tried again" gains the edit screen as a place to do it, and `listCaptures` gains a way to find the capture that made a story.

## Impact

- `apps/web`: the recording panel (`features/recording/AudioWithTranscript.tsx`, `features/capture/components/SourcesPanel.tsx`), a small capture lookup hook in `features/capture/hooks/`, tests.
- `services/core-api`: `GET /captures` accepts an optional `story_id` filter (additive), the World OpenAPI contract and SDK types regenerate (`just world-openapi`, `just world-sdk`).
- No migration, no new job kind, no change to what `retryCapture` does or who may call it.
- `recording-to-story` is not yet archived, so its `recording-ui` requirements are not in the living specs. This change does not edit them. If `recording-to-story` archives first, the design's last section lists the one line to fold in.

## Non-goals

- Re-transcribing a recording that already has a transcript, or choosing a different language or model.
- Retrying from the reading page. Readers do not see the action.
- Changing `retryCapture`'s rules, limits or what it does to the draft's text.
- Surfacing why transcription failed beyond the existing plain-language reason.
- Showing the action for page (image) captures. Their retry stays on the progress page.

## Open Questions

1. **How does the web app find the capture for a story?** (Needs an answer before apply.)
   - A. Filter on the client from the newest 20 of `listCaptures`. No backend change, but silently fails for older stories.
   - B. Add an optional `story_id` filter to `listCaptures`. Small, additive, reliable. **Recommended.**
   - C. Return the capture id on story attachments. Wider contract change, touches the reading path.
2. **When the draft already has text the member wrote, what do we say?** A retry fills the body only while it is empty or just the question quote; otherwise the transcript appears beside the audio and the text is left alone. Recommended: say so in the working message ("The transcript will appear beside the recording. Your text stays as it is.").
3. **Show the action for `unavailable` as well as `failed`?** `unavailable` means transcription is switched off in that environment, where a retry cannot help. Recommended: show it only when the API reports `can_retry`, which is true for `failed` and not for `unavailable`.
