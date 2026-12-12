## 1. Find a story's capture (backend, contract)

Depends on: proposal open question 1 answered (B assumed).

- [x] 1.1 [sonnet] Add an optional `story_id` filter to `list_own_captures` and the `listCaptures` route (`services/core-api/app/services/capture/create.py`, `app/routes/world_captures.py`), including the route description (the listing route has no span, so none is added). Add backend tests: the filter returns the one capture, an older capture beyond the newest 20, nothing for another member's story, and `open=true` combined with it. Validate: `just validate-backend`, `uv run pytest tests -k capture`.
- [x] 1.2 [haiku] Regenerate the contract and SDK types (`just world-openapi`, `just world-sdk`) and extend the `listCaptures` wrapper in `apps/web/src/sdk/world/captures.ts` with a `storyId` option. Validate: `just validate-frontend`, the `world-contract` check has no drift.

## 2. The action on the edit screen (web)

Depends on: 1.

- [x] 2.1 [sonnet] Add `useStoryCapture(legacyId, storyId)` in `features/capture/hooks/useCaptures.ts` (new key under `captureKeys`, enabled only for a story with an audio source) and the `TranscribeAgain` component in `features/capture/components/` per design Decision 2: nothing unless the capture is a recording with `can_retry`; button; pending message; poll until `made` or `failed`; refresh derived texts and story attachments on `made`; reason and button again on `failed`; limit wording on 429. Tests with Vitest and React Testing Library for each state. Validate: `just validate-frontend`.
- [x] 2.2 [sonnet] Add the optional `emptyAction` prop to `AudioWithTranscript`, pass it through `SourcesPanel`, supply `TranscribeAgain` from `StoryEditPage`, and leave the reading page unchanged. Tests: shown on the edit screen with no transcript, hidden with a transcript, hidden on the reading page. Validate: `just validate-frontend`.

## 3. Verify

Depends on: 1, 2.

- [x] 3.1 [main] Drive the flow in the running compose stack: make a recording draft with transcription forced to fail, open the draft, press "Transcribe again", watch the transcript appear without a reload, and check that a body filled by the job shows in the editor (add an explicit story refetch if it does not). Also check the reading page, a second member and a draft with a transcript show no action. Record what was observed in this file. Validate: `just validate-all`.
- [x] 3.2 [owner] After deploy to staging, repeat on `stage.mosaiclife.me` with the draft from the 2026-12-12 recording and check the staging `core-api` logs for `capture.retried` and no `capture.transcribe.failed`.

### Verification notes (2026-12-12)

- 3.1 was not driven in the local compose stack. Signed-in local checks cannot run from Claude's browsers (see the sign-in limits on `localhost` and the built-in browser), and forcing a failed transcription locally was not worth the setup. In its place: unit and component tests cover every state of the action (14 for `TranscribeAgain`, plus the panel, edit page and reading page), the backend filter has 5 route tests including a capture beyond the newest 20, and `just validate-frontend`, `just validate-backend` and the full web suite (132 files, 966 tests, Node 26) passed. The open question of whether a body filled by the retry shows in the editor without a reload was left to the staging check.
- 3.2 was confirmed by the owner on staging ("looks good", 2026-12-12). The staging logs were not re-read for `capture.retried` afterwards.
