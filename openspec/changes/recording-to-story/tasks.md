Each group below is sized to land as one PR (< 400 LOC) with its own tests. Routing tags follow [Task routing](../../../docs/developer/SPEC-DRIVEN-WORKFLOW.md#task-routing).

Cross-change prerequisites:
- `story-attachments` merged: World upload start and confirm, `story_attachments` with `range`, `can_read_media`.
- `page-to-story` merged:
  - the jobs table and the `@job_kind` registry (`priority`, `max_concurrent`)
  - `ctx.reschedule`, `@periodic_job`
  - `captures` and `retryCapture`
  - `derived_texts` and `listDerivedTexts`, `ai_usage_events`
  - `generate`, `read_bytes`
  - `make_draft(…, tidy=…, question_id=…)`
  - the capture entry and the source panel
- `story-told-by` (soft): the `teller` payload and `resolve_teller`. Without it, recording captures take no teller.

Groups 2 and 4 need neither and can start as soon as this change is approved. Items assume the recommended option for each open question; revise them to match the owner's answers before apply.

## 1. Audio sources and limits (PR 1)
Depends on: `story-attachments` merged. Parallel with: 2, 4.

- [x] 1.1 [sonnet] Move the upload limits in `app/config/settings.py` to env-backed, per-kind settings: images keep 10 MB, and audio uses `MAX_AUDIO_UPLOAD_BYTES` (default 524288000) and `MAX_AUDIO_SECONDS` (default 7200). Add the allowed audio types from design D3, and a helper that strips MIME parameters such as `;codecs=opus`. Keep `/api/media/upload-url` image-only. Verify with settings and helper tests, then run `just validate-backend`
- [x] 1.2 [sonnet] Add `media.duration_ms`, `media.consent` (JSONB) and the `media_uploads` table (design D2) to the models, with one Alembic revision. Verify that `uv run alembic upgrade head`, `downgrade -1` and `upgrade head` round-trip on the compose database, then run `just validate-backend`
- [x] 1.3 [sonnet] Add `ffmpeg` (with `ffprobe`) to `services/core-api/Dockerfile` with `--no-install-recommends`. Add `app/services/audio_probe.py`, which runs `ffprobe` on a URL with a 15 s timeout and returns its audio and video stream counts, codec and duration. Verify with `docker compose -f infra/compose/docker-compose.yml build core-api`, run `ffprobe -version` inside the container, and record the image size before and after in the PR. If the increase is over 150 MB, stop and raise it with the owner (design D4). Add a test of `audio_probe` against a generated one-second tone and a text file, then run `just validate-backend`

## 2. Storage in parts (PR 2)
Depends on: none. Parallel with: 1, 4, 5.

- [x] 2.1 [sonnet] Add five multipart methods to `StorageAdapter`: create, presign part, list parts, complete and abort. Implement them for `S3StorageAdapter` with the ops and presign clients that already exist. Verify with tests against a stubbed boto3 client covering each method and an expired-upload error, then run `just validate-backend`
- [x] 2.2 [opus] Implement the same methods for `LocalStorageAdapter`. Parts are written under `{root}/.uploads/{media_id}/{n}` through the existing authenticated `PUT /media/{path}` route, `ETag` is MD5, and completion concatenates in part order and removes the part directory. Keep the `media-upload-integrity` containment rule for part paths. Verify with tests for upload and complete, a part path that escapes the root, an unauthenticated part PUT, and abort, then run `just validate-backend`

## 3. Upload operations (PR 3)
Depends on: 1, 2; `story-attachments` merged.

- [x] 3.1 [opus] Extend `story-attachments`' World upload-start operation for audio, and for any declared size over 16 MB:
  - Require `consent: {version, basis}` for audio. `basis` is `knows` or `deceased`, and `version` must match the current one in a new `app/config/recording_consent.yaml`. Refuse with 422 before creating anything.
  - Apply the per-kind limits.
  - Create the multipart upload and the `media_uploads` row, and store `media.consent`.
  - Return `mode: "parts"` with the part size and count.
  - Serve the consent text for both bases, with the version, on a read the web app can show.
  - Verify with tests for a missing consent (no media row and no storage call), a stale version, an unknown basis, oversize, and a successful start, then run `just validate-backend`
- [x] 3.2 [sonnet] Add `signUploadParts`, `getUploadProgress` and `abortUpload` (design "Contract"). Each answers 404 to anyone but the upload's starter. Abort removes the media item. Verify with route tests for the starter, another member of the same legacy, a non-member, and part numbers out of range, then run `just validate-backend`
- [x] 3.3 [opus] Add `completeUpload`. It completes the multipart upload, then runs the design D3 checks in order:
  - the stored size equals the declared size and is within the kind's limit
  - `ffprobe` finds one audio stream and no video
  - the duration is within the limit

  On any failure it removes the object and the media item and refuses with a calm message. On success it stores `duration_ms` and size and confirms the media item. Add the `media.upload.complete` span, the completions counter and the `media.upload.completed`/`refused` logs. Verify with tests using generated fixtures (a short WebM/Opus, an MP3, a text file declared as `audio/mpeg`, a video, a declared-size mismatch, and a duration over the limit with the limit lowered), then run `just validate-backend`
- [x] 3.4 [haiku] Run `just world-openapi` and `just world-sdk`, commit the regenerated contract and types, and export the new calls from `apps/web/src/sdk/world/index.ts`. Verify that the `world-contract` check passes locally, then run `just validate-backend` and `just validate-frontend`

## 4. Infra and headers (PR 4)
Depends on: none. Parallel with: 1, 2, 3, 5.

- [x] 4.1 [haiku] Add an `abortIncompleteMultipartUploadAfter: 7 days` lifecycle rule to the media bucket in `infra/cdk/lib/mosaic-life-stack.ts`, and to the staging bucket in `staging-resources-stack.ts`. If an existing bucket's lifecycle is managed outside CDK, follow how CORS is applied there. Verify with `cdk synth` and `cdk diff` output in the PR
- [x] 4.2 [sonnet] Add an `AllowTranscribe` statement to `core-api-permissions.ts`: `transcribe:StartTranscriptionJob`, `GetTranscriptionJob`, `DeleteTranscriptionJob` and the synchronous action name confirmed in 5.2, on transcription-job resources in the task's region. Update the construct's tests if present. Verify with `cdk synth`
- [x] 4.3 [haiku] Add `media-src 'self' blob: https://*.amazonaws.com` to all three `Content-Security-Policy` headers in `apps/web/nginx.conf`, and `media-src 'self' blob: https:` to `vite.config.ts`. Add `add_header Permissions-Policy "microphone=(self)" always;` beside each CSP in nginx. Verify by rendering the config (`nginx -t` in the web image) and checking that every copy matches
- [x] 4.4 [sonnet] Add a frontend test or a CI grep that fails when the nginx CSP copies differ or lack `media-src`, so the `frontend-security-headers` requirement is checked. Run `just validate-frontend`

## 5. Transcription adapter and Amazon Transcribe (PR 5)
Depends on: 1.3. Parallel with: 2, 3, 4.

- [x] 5.1 [sonnet] Add `app/adapters/transcription/`:
  - the `TranscriptionProvider` protocol and the `Transcript` and `Segment` types (design D1, D6)
  - the `none` provider
  - a factory reading `TRANSCRIPTION_PROVIDER`, which fails at startup when `transcribe` is chosen without S3 storage

  Add the settings. Verify with tests for each choice and an invalid value, then run `just validate-backend`
- [x] 5.2 [sonnet] Raise `boto3`/`aioboto3` in `pyproject.toml` (`uv lock`) to a release whose botocore model has the synchronous `TranscribeAudio` operation. From the model, record its request shape, accepted formats, speaker-label settings and IAM action name in the design's Open Questions. If the operation is absent or differs materially, stop and report before 5.3. Verify that the full test suite still passes with `uv run pytest`
- [x] 5.3 [sonnet] Implement the `transcribe` provider:
  - Synchronous for durations up to an hour: by S3 location, or inline 16 kHz mono MP3 converted with `ffmpeg` when the format is refused.
  - Batch start, poll, fetch and delete above an hour. It returns a "poll again" result that the handler turns into `ctx.reschedule(after_seconds=30)`.
  - Speaker labels and language identification on.
  - Map items into segments per design D6, with the `transcription.request` span.

  Verify with tests against a stubbed client and recorded response fixtures, covering two speakers, a pause split, the 30 s cap, a batch poll in progress, and a throttling error marked as retryable. Then run `just validate-backend`

## 6. Whisper-compatible provider (PR 6)
Depends on: 5.1, 1.3. Parallel with: 5.2, 5.3.

- [x] 6.1 [sonnet] Implement the `whisper` provider. It splits audio from a presigned URL with `ffmpeg -threads 1` into 10-minute 16 kHz mono 32 kbps MP3 parts under `/tmp/<job id>/`, posts each part to `{TRANSCRIPTION_WHISPER_BASE_URL}/v1/audio/transcriptions` (`model`, `response_format=verbose_json`, segment timestamps, optional bearer key), offsets segment times by part, and removes the temp directory in `finally`. Verify with tests using a generated 25-minute tone and an httpx mock, checking three requests, monotonic times, cleanup after a failure, and a 5xx marked as retryable. Then run `just validate-backend`
- [x] 6.2 [haiku] Add the `TRANSCRIPTION_WHISPER_BASE_URL`, `TRANSCRIPTION_WHISPER_MODEL` and `TRANSCRIPTION_WHISPER_API_KEY` settings. Add the key as an optional secret reference in `infra/config/runtime-env/` comments only (no value). Run `just validate-backend`
- [x] 6.3 [sonnet] Add an optional `speech` profile to `infra/compose/docker-compose.yml` running a Whisper-compatible server (`speaches` or equivalent), and point core-api at it when the profile is on. Confirm that it returns `verbose_json` segments, and document the profile in `docs/developer/LOCAL.md`. Verify by transcribing a generated tone through the profile with `docker compose --profile speech up`

## 7. The `audio.transcribe` job (PR 7)
Depends on: 3, 5.1; `page-to-story` merged. 5.3 and 6.1 may land after; the handler only needs the protocol.

- [x] 7.1 [opus] Register the handler with `@job_kind("audio.transcribe", priority=…, max_concurrent=1)`, with priority below `page.read`, following design D11 steps 1–5:
  - Each step can be repeated without a second transcript or draft.
  - Transcribe batch polls with `ctx.reschedule(after_seconds=30)`, which uses no attempt.
  - Retries back off at 30 s × 2ⁿ over five attempts. Permanent failure still calls `make_draft`.
  - The lease is 20 minutes with a heartbeat.
  - Add the `capture.audio.transcribe` span, the duration and failure metrics, and the logs.

  Verify with tests for:
  - a worker crash between steps 4 and 5 (rerun gives one transcript and one draft)
  - the `none` provider
  - a permanent failure
  - a batch poll that reschedules without using attempts
  - two workers racing the same job

  Then run `just validate-backend`
- [x] 7.2 [sonnet] Add `RecordingTidy`, a `TidyStrategy` for `make_draft`: tidy in windows of about 15 minutes, apply the 70–110% word-count guard per window, pass the transcript as quoted data under `ai-prompt-safety`, and return raw paragraphs split at speaker changes when no language model is available. The handler passes it with the capture's `question_id`, which `make_draft` uses for the quote. Verify with tests using a stubbed `generate`: a window failing the guard falls back to raw, the no-provider path, and a draft made with a question beginning with its quote. Then run `just validate-backend`
- [x] 7.3 [sonnet] Write `ai_usage_events` rows: `transcribe` with `audio_seconds` from `duration_ms`, and the tidy rows through `generate`. Also count `core_api_transcription_audio_seconds_total`. Verify with a test that a 30-minute fixture writes 1,800 seconds for the capturing member and legacy. Run `just validate-backend`
- [x] 7.4 [sonnet] Handle a member's retry through `page-to-story`'s `retryCapture` for recording captures. It re-runs steps 1–4, then fills the existing draft with `RecordingTidy`'s text only when its body is empty or only the question quote. Verify with tests for both cases, then run `just validate-backend`

## 8. Recording captures and questions (PR 8)
Depends on: 7.

- [x] 8.1 [sonnet] Accept kind `recording` in `createCapture`, with `media_id`, `question_id?` and `teller?`. `teller` is `story-told-by`'s payload, accepted only when that change has shipped, and is passed through to `make_draft`. Require that the media item is audio, confirmed and owned by the caller. Add `transcript` status and reason to `getCapture`. Verify with route tests for a non-audio source, someone else's source and the status transitions, then run `just validate-backend`
- [x] 8.2 [opus] Make the recording's consent serve as the teller confirmation (design D5). When the capture's `teller` needs `story-told-by`'s confirmation, supply `basis` as `teller_confirmation`, with `confirmed_by`/`confirmed_at` from `media.consent`, so `resolve_teller` does not ask again. When a teller confirmation cannot come from the consent, refuse the capture with the same error `story-told-by` gives. Verify with tests for:
  - a new person without an account named as teller with basis `knows`
  - basis `deceased`
  - a member teller (no confirmation needed)
  - a teller confirmation that cannot be derived

  Then run `just validate-backend`
- [x] 8.3 [sonnet] Pass the capture's `question_id` to `make_draft`, which records the answer (design D10), and add `recording` to `answer_with` for every question. Verify with tests for:
  - an open question
  - a question answered meanwhile by writing
  - another contributor still receiving the question
  - no world change noted
  - `listQuestions` showing `recording`

  Then run `just validate-backend`
- [x] 8.4 [sonnet] Register `@periodic_job("media.sweep_unfinished", every=timedelta(days=1))`. It aborts and removes media items whose `media_uploads.expires_at` has passed. It also removes `story-attachments`' unconfirmed single-request uploads past expiry, with their objects, since that change deferred the sweep here. Confirm that unconfirmed media are excluded from lists, the snapshot and the export (add the exclusion if `story-attachments` did not). Verify with tests using a fixed clock for both kinds of unfinished upload, then run `just validate-backend`
- [x] 8.5 [haiku] Regenerate the contract and types as in 3.4, and verify the same way

## 9. Web: upload in parts (PR 9)
Depends on: 3.4. Parallel with: 5–8.

- [x] 9.1 [sonnet] Add `apps/web/src/features/recording/upload/`, an uploader over the World SDK:
  - It sends parts by `XMLHttpRequest` for byte progress, three at a time.
  - Each part is retried with backoff.
  - It pauses on `offline` and resumes on `online`.
  - It keeps a resume record in IndexedDB keyed by name, size and `lastModified`, and resumes from `getUploadProgress` when the same file is chosen again.
  - It supports cancel through `abortUpload`.

  Verify with unit tests using MSW and a fake XHR for progress, a failed part retried, an offline/online resume, a resume after reload, and cancel. Then run `just validate-frontend`

## 10. Web: recorder and capture screens (PR 10)
Depends on: 9, 8.1; `page-to-story`'s capture entry.

- [x] 10.1 [sonnet] Add a `useRecorder` hook:
  - MIME choice per design D9, 64 kbps.
  - A 5 s `timeslice` writing chunks to IndexedDB with the legacy and question.
  - Screen Wake Lock where supported.
  - An input level meter.
  - Pause and resume.
  - An automatic stop at `MAX_AUDIO_SECONDS`.
  - Recovery of saved chunks.

  Verify with tests using a mocked `MediaRecorder` and `navigator.mediaDevices`, covering the type choice per browser, chunk persistence, recovery and the length stop. Then run `just validate-frontend`
- [x] 10.2 [sonnet] Add the capture screens:
  - "Record a story" and "Upload a recording" beside `page-to-story`'s capture entry.
  - A consent step showing the server's wording for both bases ("everyone recorded knows" and "the person recorded has died") before the microphone is requested. When the member names the recorded person as teller, no second confirmation is shown.
  - Record, pause, stop, listen back, keep or discard.
  - An offer to recover a saved recording.
  - A no-microphone fallback to upload.
  - File type and size checks with calm limits copy.
  - Progress while uploading.
  - "Your draft is being prepared — you can leave this page" while polling `getCapture`, then the draft opens.
  - A readable message when no transcript was made, with "Try again" where allowed.

  Verify with component tests for each state, then run `just validate-frontend`
- [x] 10.3 [owner] Review the consent wording in `recording_consent.yaml` (version 1) and the recording and upload copy against the product's warm register. Approve or edit before group 10 merges

## 11. Web: listening and "Say it out loud" (PR 11)
Depends on: 8, 10.

- [x] 11.1 [sonnet] Add an `AudioWithTranscript` component:
  - `<audio preload="metadata">` over `/api/media/{id}/content`.
  - Transcript lines with "Speaker 1/2" labels.
  - Choosing a line seeks to it, and the current line is marked.
  - On an error it reloads and seeks once.

  The transcript is read with `listDerivedTexts`. Show the component in `page-to-story`'s source panel on the edit page and with attached sources on the reading page. Verify with component tests for seek, marking, no-speaker transcripts and error recovery, then run `just validate-frontend`
- [x] 11.2 [sonnet] Add "Say it out loud" to `QuestionCard` when `answer_with` includes `recording`. It opens the recorder for the card's legacy with the question shown and its id passed to the capture, and writes nothing before a recording is kept. Add a Playwright scenario with mocked routes showing no write before "Keep" and the capture naming the question. Run `just validate-frontend` and `npm run test:e2e`

## 12. Docs, rollout and verification
Depends on: 1–11.

- [x] 12.1 [haiku] Add a "Capturing recordings" section to `apps/docs/docs/developer-guide/world-api.md`: upload in parts, resume, completion checks, consent, recording captures and transcripts. Add transcription settings to the self-hosting docs. Verify that `just docs-build` succeeds
- [x] 12.2 [main] In the compose stack with the `speech` profile, as an `advocate`:
  1. Record a two-minute story in Chrome with two voices and keep it.
  2. Record that the draft opens with tidied text, the recording is attached, and the transcript shows segments.
  3. Record that choosing a line plays from it and that one `ai_usage_events` row holds about 120 seconds.
  4. As another member, record that the draft and its recording are refused.
- [x] 12.3 [owner] On staging, on an iPhone in Safari and an Android phone in Chrome:
  1. Record five minutes and keep it.
  2. Lock the screen during a second recording, then return. Note whether the saved part is offered and plays.
  3. Note anything the member had to do that the spec does not describe.
- [x] 12.4 [main] In compose:
  1. Upload a 90-minute MP3. Use the browser's offline toggle for 30 s midway, and record that it resumed without input.
  2. Reload during a second upload, choose the same file, and record that it continued from the received parts.
  3. Record that the transcript's last segment ends near 90 minutes.
- [x] 12.5 [main] In compose, record each refusal and that nothing remained in storage:
  - an audio upload with no consent (422)
  - a text file declared as audio
  - a 3-hour recording
  - another member calling `completeUpload` (404)
- [x] 12.6 [owner] Before turning transcription on:
  1. Confirm the Amazon Transcribe synchronous price and speaker-label pricing on the AWS pricing page.
  2. Set `TRANSCRIPTION_PROVIDER: transcribe` in `infra/config/runtime-env/staging.yaml` and merge.
  3. After a 30-minute recording on staging, compare the next day's Cost Explorer line with the ledger's seconds.
  4. Approve the same setting for prod.
- [x] 12.7 [main] On staging:
  1. Choose "Say it out loud" on a question card, record, keep, and record that the question is gone from Overview and the draft begins with it.
  2. With `TRANSCRIPTION_PROVIDER: none`, record that a capture still opens an empty draft with the recording and the "not available" message.
- [ ] 12.8 [main] Archive the change with `/opsx:archive` after the last PR merges

## Local verification on 2026-12-12

- 1.1–1.2 passed backend validation. Compose PostgreSQL went from `b36ae5deccaf` to `a92bd817ac03`, back one revision, then to the new head again.
- 1.3 passed after the owner approved the measured increase. Rebuilt linux/arm64 images measured with `docker compose images core-api --format json` grew from 247,804,538 to 414,450,192 bytes (+166,645,654 bytes, above 150 MB). The running API reported ffprobe 7.1.6. A generated one-second streaming WebM measured 1,021 ms with one Opus stream and no video.
- All 28 tests in test_recording_settings.py, test_media_service.py and test_audio_probe.py passed, including WAV, streaming WebM and a text file disguised as MP3. `just validate-backend` passed.
- 2–3 passed backend validation and the multipart storage and World media route tests. Regenerating the contract and SDK a second time produced identical SHA-1 checksums. Both validation gates passed.
- 4.1 used `TS_NODE_PREFER_TS_EXTS=true` to avoid stale local compiled JS. CDK synth succeeded. Live diff had no AWS credentials. CDK diff against separately synthesized HEAD templates showed a scoped lifecycle custom resource for the imported production bucket and a seven-day abort rule on staging. No infrastructure was deployed.
- 4.3–4.4 passed nginx -t in a separate production web Compose build, the header and attachment SDK tests (14 tests), and frontend validation on Node 26.14.0.
- 6.1–6.3 passed the 25-minute generated-tone split test, error and cleanup tests and backend validation. The Compose speech profile returned verbose JSON with duration 2.038 seconds and an empty segments array for a two-second tone after installing the model.
- 9.1 passed four MSW and fake XHR tests plus frontend validation.
- 5.2–5.3 used the approved thread-backed Bedrock adapter and boto3/botocore 1.44.23. Verified the installed TranscribeAudio input and response models and ran stubbed client tests. This local run did not exercise live AWS or compare staging costs.
- 7–8 passed focused job, retry, lease loss, capture and privacy tests. The World contract and SDK regenerated without checksum changes. The development Compose API was rebuilt, reported healthy and reached Alembic head `c71e9a01ce14`.
- 10.3 received owner approval for version 1, the disclosure, both consent choices and the recording and upload copy on 2026-12-12.
- 10–11 passed frontend validation and 940 Vitest tests. Playwright ran 41 tests including the question flow. The three fixture-dependent cases skipped in the standard run passed separately with a synthetic advocate account and media in isolated Compose.
- 12.1 passed the docs build with existing anchor warnings.
- 12.2 used Chromium MediaRecorder with two synthetic voices through a Web Audio stream and the local speech profile. A 119,997 ms recording produced a private draft with 2,429 characters, one source attachment, 34 timed lines and one 119.997-second transcription ledger entry. Selecting a line sought the player. No LLM was configured, so this exercised the rule-based fallback. Model cleanup was covered with test doubles. A second member could access neither the draft nor the audio in the parallel API check.
- 12.4 used a 5,399,244 ms MP3. Chromium resumed after 30 seconds offline. After reload and reselection the second upload reused one part and sent five. Both final segments ended at 5,398,630 ms, within 614 ms of the end.
- 12.5 returned 422 before upload for missing consent, 400 for disguised text and three-hour audio with rows and objects removed, and 404 for another member attempting completion. The starter retained access.
- Local supplement to 12.7 with transcription disabled produced an empty draft with a 120,008 ms source, an unavailable message, zero segments and no transcription usage.
- Final backend suite passed 3,051 tests with 12 skips and 2,210 warnings. Both `just validate-backend` and `just validate-frontend` passed, as did strict OpenSpec validation and `git diff --check`.

## Staging sign-off

On 2026-12-12 the owner reported that staging behaved as expected and signed off on the manual checks for mobile recording and recovery (12.3), pricing and rollout review (12.6), and question and disabled-provider flows (12.7). This records owner acceptance. Separate device logs and Cost Explorer figures were not supplied.

Staging uses Amazon Transcribe with the jobs worker enabled. Production configuration still selects `none` and disables the worker. Enable the worker for capture processing and select `transcribe` for hosted transcription through the release workflow. Task 12.8 follows the merge to `main`.
