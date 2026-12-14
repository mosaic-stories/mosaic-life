## Context

Facts are from commit `ecfd640` unless marked as belonging to an earlier Phase 1 change. Shared names come from the [Phase 1 planning frame](../../../docs/design/2026-12-capture-and-circles/phase-1-plan.md).

- **Upload today.** The upload is a single presigned PUT to S3: `POST /api/media/upload-url`, then the browser PUT, then `POST /api/media/{id}/confirm` (`services/media.py:98, 199`).
  - Confirm checks that the object exists and is under `max_upload_size_bytes`, a hard-coded 10 MB (`config/settings.py:118`). It does not compare the stored size with the declared size.
  - Only four image types are allowed. There is no multipart, checksum or content sniffing.
  - Media has no status column, so an unconfirmed row looks confirmed. Nothing cleans up abandoned uploads.
- **Storage.** `StorageAdapter` (`adapters/storage.py`) is synchronous boto3 with five methods: presign upload, presign download, exists, size and delete.
  - Local dev uses S3 through an external rustfs. The `local` backend writes whole request bodies through `PUT /media/{path}` (`routes/media.py:382`).
  - Bucket CORS already exposes `ETag` and allows `PUT`. The lifecycle rules have no abort-incomplete-multipart rule, in either `mosaic-life-stack.ts:322` or `staging-resources-stack.ts:48`.
- **Playback.** `GET /api/media/{id}/content` checks access and answers with a 307 redirect to a 15-minute presigned URL.
  - The production CSP (`apps/web/nginx.conf`, three copies) has no `media-src`, so it falls back to `default-src 'self'` and would block both S3 audio and `blob:` audio. The dev CSP in `vite.config.ts` has the same gap.
  - No `Permissions-Policy` header exists anywhere.
- **AI and AWS.** IAM allows `bedrock:InvokeModel*` only on Anthropic models and Titan embeddings, and grants no `transcribe:*` (`infra/cdk/lib/constructs/core-api-permissions.ts:36`).
  - The catalog lists `voxtral-small-24b` and `voxtral-mini-3b` (`config/bedrock_models.yaml:29`), which IAM would deny.
  - `boto3` is locked at 1.40.61.
- **Runtime.** core-api runs as one uvicorn process on a 512 CPU / 1 GiB Fargate task, with a writable `/tmp` and a read-only root.
  - There is no audio tooling in the image (`python:3.15.2-slim-trixie`). There is no audio code in `apps/web/src`: no `MediaRecorder`, `getUserMedia` or `<audio>`.
- **Questions.** `answer_with` is `Literal["story", "conversation"]` (`schemas/world.py:220`).
  - `QuestionCard` has "Write about it", "Talk it through", "Another question" and "Not now".
  - Responses are accepted only for the caller's open questions, and only with a story the caller wrote in the legacy (`world-questions` spec).
- **From earlier Phase 1 changes (assumed).**
  - `story-attachments`: World upload start and confirm operations, `story_attachments` with `range`, and `can_read_media`.
  - `page-to-story`:
    - The `jobs` table and worker.
    - `@job_kind(name, priority=…, max_concurrent=…)`, and `ctx.reschedule(after_seconds)`, which uses no attempt.
    - `@periodic_job(name, every=…)`.
    - `captures` and `retryCapture`.
    - `derived_texts` with the World read `listDerivedTexts` (`GET …/media/{media_id}/derived-texts`).
    - `ai_usage_events`, `generate(...)` with usage, and `StorageAdapter.read_bytes`.
    - `make_draft(db, capture, *, tidy: TidyStrategy, question_id)`, which makes one author-only draft with the source attached. Its `question_id` seeds the quote and records the answer.
    - The capture entry menu, and the source panel beside the edit page's text.
  - `story-told-by`: the `teller` payload that story create takes, resolved by `resolve_teller`. Also `stories.teller_confirmation` (`knows` or `deceased`), required for every named teller without an account, including the legacy's subject (its design D4).

## Goals / Non-Goals

**Goals:**

- A recording or audio file becomes a draft in the teller's words. The audio and a faithful timed transcript are kept with it.
- Uploads of hundreds of megabytes that survive a dropped connection, built on storage that a self-hosted instance also has.
- Consent recorded before any voice is stored.
- No hosted-only path: `none` by default, Amazon Transcribe hosted, any Whisper-compatible endpoint self-hosted.
- Nothing is lost when transcription is off or failing.

**Non-Goals:** as listed in the proposal. The main ones are realtime voice, an offline app, splitting recordings, naming speakers, transcript editing, video and enforcing spend.

## Decisions

### D1: Transcription provider (Open Question 1)

- **(a) An adapter with three implementations.**
  - `TranscriptionProvider.transcribe(source) -> Transcript` (language, model, segments with `start_ms`, `end_ms`, `speaker`, `text`, and audio seconds). It is selected by `TRANSCRIPTION_PROVIDER`.
  - `none` (the default) returns "unavailable" without a call.
  - `transcribe` uses Amazon Transcribe:
    - The synchronous `TranscribeAudio` API for recordings up to one hour, with speaker labels and language identification. The audio is sent inline (≤ 25 MB) or by S3 location (≤ 500 MB).
    - Batch `StartTranscriptionJob` for recordings longer than an hour (up to four hours), polled by rescheduling the job.
  - `whisper` posts to any OpenAI-compatible `/v1/audio/transcriptions` endpoint with `response_format=verbose_json` and segment timestamps. It sends parts of 10 minutes or less (D4), because such endpoints commonly cap a request at 25 MB. It gives no speaker labels.
- **(b) Mistral Voxtral on Bedrock** through Converse with an audio content block. It needs no new AWS service, and the aliases are already in the catalog. Against it:
  - A re:Post thread reports that since late October 2026 both models answer "Model does not support audio modality" in us-east-1, us-east-2 and us-west-2.
  - An integration guide reports a limit of about 2 MB of mono audio per request.
  - The models are marked Legacy with end of life in March 2027.
  - No speaker labels.
- **(c) Amazon Transcribe only.** The simplest hosted path, but it breaks self-host parity (brief principle 5).

**Recommendation: (a).** The adapter owns splitting and format conversion, so callers see one transcript per recording. Remove the Voxtral aliases from the catalog in a separate cleanup, not here.

### D2: Upload in parts

- **(a) S3 multipart upload with presigned part URLs.**
  - Starting an audio upload (or any upload over 16 MB) creates the multipart upload on the server and records it in a new `media_uploads` table: `media_id` (primary key, cascade), `upload_id`, `part_size`, `part_count`, `declared_size`, `started_at`, `expires_at`.
  - The part size is 8 MB, raised so that no upload needs more than 10,000 parts.
  - The client asks for presigned `UploadPart` URLs in batches of up to 20. It PUTs the parts straight to S3 and keeps each part's `ETag`, which CORS already exposes.
  - Progress is S3 `ListParts`.
  - Completion runs `CompleteMultipartUpload` with the client's list, then the integrity checks in D3. It deletes the `media_uploads` row and returns the confirmed media item.
  - Abort runs `AbortMultipartUpload` and deletes the media item.
- **(b) A single presigned PUT** of up to 5 GB. No server changes beyond the limits, but a dropped connection restarts from zero, which on a phone means a lost evening.
- **(c) A resumable protocol (tus) proxied through core-api.** Every byte would pass through a 512-CPU task that also serves requests.

**Recommendation: (a).**

- **Local backend.** `LocalStorageAdapter` implements the same five multipart methods.
  - Parts are written to `{root}/.uploads/{media_id}/{n}` through the existing authenticated, contained `PUT /media/{path}` route.
  - The part's `ETag` is its MD5. Completion concatenates the parts in order.
- **Resume after a reload.** The client keeps `{media_id, name, size, lastModified, part_size}` in IndexedDB. When the member chooses the same file again, it reads progress and sends only the missing parts.
- **Cleanup.** A lifecycle rule aborts incomplete multipart uploads after 7 days on both media buckets.
  - `media.sweep_unfinished` is registered with `@periodic_job("media.sweep_unfinished", every=timedelta(days=1))`. It removes media items whose `media_uploads.expires_at` has passed, and aborts their uploads.
  - It also removes `story-attachments`' unconfirmed single-request uploads that are past their expiry, with their stored objects. `story-attachments` deferred that sweep to this job.
  - Lists, the snapshot and the export already exclude unconfirmed media under `story-attachments`. If they do not, this change adds that exclusion.

### D3: Limits and completion checks (Open Question 5)

- **(a) 1 hour / 250 MB. (b) 2 hours / 500 MB. (c) 4 hours / 2 GB.**
- **Recommendation: (b)**, as `MAX_AUDIO_UPLOAD_BYTES=524288000` and `MAX_AUDIO_SECONDS=7200`.
  - Two hours covers a long interview.
  - 500 MB is Transcribe's S3 input limit. The in-browser recorder at 64 kbps mono produces about 58 MB for two hours.
  - Uncompressed WAV over 500 MB is refused with a calm suggestion to share it as M4A or MP3.
  - Images keep 10 MB. The settings move from a hard-coded value to an env-backed one per kind.
- **Allowed audio types:** `audio/webm`, `audio/ogg`, `audio/mp4`, `audio/x-m4a`, `audio/aac`, `audio/mpeg`, `audio/wav`, `audio/x-wav`, `audio/flac`. Parameters such as `;codecs=opus` are accepted and stored without them.
- **Completion checks, in order** (amending `media-upload-integrity`). Any failure removes the object and confirms nothing.
  1. The stored size equals `declared_size` and is within the kind's limit.
  2. `ffprobe`, reading the object through a presigned GET URL with a 15 s timeout, finds exactly one audio stream and no video stream.
  3. The measured duration is within `MAX_AUDIO_SECONDS`.
- **Stored.** `media.duration_ms` is stored from `ffprobe`. It also gives the ledger its seconds of audio.

### D4: Audio tools in the API image (Open Question 7)

- **(a) Install `ffmpeg` (which includes `ffprobe`) from Debian in the core-api image.**
  - `ffprobe` gives D3 its checks.
  - `ffmpeg` gives `whisper` its parts: `-ac 1 -ar 16000 -b:a 32k` MP3 in 10-minute segments, read from a presigned URL, written to `/tmp/<job id>/` and removed in `finally`.
  - It also converts a format the synchronous Transcribe API refuses into inline 16 kHz mono MP3. One hour is about 14 MB, under the 25 MB inline limit.
  - It runs with `-threads 1` and at most one audio job per task at a time (D11), so request latency is protected (design risk 6).
- **(b) No audio tools.** Trust the browser's duration and the provider's limits. Self-hosted transcription would then fail above 25 MB, and a non-audio file declared as audio would be confirmed.
- **(c) A separate audio worker service.** It contradicts the design's "no new service" lean for jobs.

**Recommendation: (a).** Measure the image size increase in the task that adds it. If it exceeds 150 MB, raise it with the owner before merging.

Audio inherits C’s capture provenance. Share with a named legacy after previewing linked audiences and the full recording and transcript. Apply A’s immediate read revocation when refreshing the player URL.

### D5: Recording consent (Open Question 2)

- **(a) A required confirmation stored with the source.** Starting an audio upload requires `consent: {version, basis}`, where `basis` is `knows` or `deceased`. The server refuses the request (422) without it, before creating any media item. The source stores `media.consent` JSONB: `{confirmed_by, confirmed_at, version, basis}`.
  - The wording lives in `app/config/recording_consent.yaml` with a version number. The web app shows the text the server returns for the current version.
  - Version 1, for owner review:
    - `knows`: "Everyone whose voice is in this recording knows it's being kept here, for this legacy."
    - `deceased`: "The person recorded has died, and I'm keeping their voice for the people who loved them." This is for an old recording of someone who has died.
  - **One question, not two.** When a recording capture names a teller who needs `story-told-by`'s confirmation, the confirmation is taken from the source's consent. The `basis` becomes `teller_confirmation` (`knows` or `deceased`), and `confirmed_by` and `confirmed_at` are copied. This happens through the `teller` payload `createCapture` passes to `make_draft` and `resolve_teller`, so the member is not asked again (`story-told-by` design D4).
  - A teller confirmation that cannot come from the consent is still asked for by `story-told-by`'s rules. An example is a teller who is not the recorded person, in a capture whose recording has a single `knows` basis.
- **(b) A line of copy** under the record button.
- **(c) Nothing.**

**Recommendation: (a).** Principle 17 asks for a tested rule, not copy.

**Departure from the planning frame.** The frame puts consent fields on `captures`. This change puts them on the media item instead, because the source outlives its capture and may later back other stories. The capture refers to the source, so nothing is duplicated. The export lists consent with the source.

### D6: The transcript

- **Storage.** One `derived_texts` row of kind `transcript` per source, written idempotently (one per `(media_id, kind)`, replaced on a member's retry).
  - `segments` is `[{start_ms, end_ms, speaker, text}]`. Speaker is `null` or a provider label normalized to `speaker_1`, `speaker_2` and so on, in order of first appearance.
  - `text` is the segments joined.
  - `language` is the identified language (or `null`). `provider` and `model` are recorded, for example `transcribe` / `transcribe-sync` or `whisper` / the configured model name.
- **Long recordings.**
  - The `whisper` adapter offsets each part's segments by the part's start. A segment cut at a part boundary stays as two segments.
  - The `transcribe` adapter maps Transcribe's item and speaker timings into segments: a new segment at each speaker change or pause longer than 1.5 s, and at most 30 s per segment.
- **Visibility.** Follows the source through `can_read_media`, under the frame's rule for derived text.

### D7: The draft (Open Question 3)

- **(a) Lightly tidied and faithful.**
  - This change supplies `RecordingTidy`, a `TidyStrategy` for `page-to-story`'s `make_draft`. Using `claude-haiku-5-5` through `generate`, it removes fillers and false starts, adds punctuation and paragraph breaks, and keeps the teller's words and order. It adds, summarizes and reorders nothing. The transcript is passed as quoted data, under `ai-prompt-safety`.
  - The transcript is tidied in windows of about 15 minutes of segments, each its own call, and the results are joined.
  - **Faithfulness guard.** A window whose output word count falls outside 70–110% of its input is replaced by its raw text.
  - With no language model provider, the strategy returns the transcript in paragraphs, split at speaker changes.
  - A capture from a question gets its quote from `make_draft`'s `question_id`, as "Write about it" does.
- **(b) The raw transcript.** Faithful but hard to read: fillers, run-on text, no paragraphs.
- **(c) Written up by AI.** Breaks principle 12.

**Recommendation: (a).**

### D8: One recording, many stories (Open Question 4)

- **(a) One draft.** The attachment has role `source` and `range` null, meaning the whole recording.
- **(b) The model proposes splits.**
- **(c) The member marks splits now.**

**Recommendation: (a).** The `range` field from `story-attachments` lets a later change back several stories with one recording without migrating data.

### D9: Recording in the browser, and phones (Open Question 6)

- **Format.** `MediaRecorder` with the first type the browser supports, in this order: `audio/webm;codecs=opus`, `audio/ogg;codecs=opus`, `audio/mp4`. That means Opus in Chrome and Firefox, and AAC in MP4 in Safari. `audioBitsPerSecond` is 64,000, mono.
- **(a) Record, save to the device as it goes, upload after stopping.**
  - A 5-second `timeslice` writes chunks to IndexedDB under a recording id with the legacy and question.
  - Screen Wake Lock is held while recording, where supported.
  - One note says to keep the page open.
  - When the length limit is reached, recording stops and is kept.
  - On return after a closed tab, the saved chunks are offered as one recording.
- **(b) Also upload parts while recording.** More resilient when a phone dies mid-recording. But parts must be at least 5 MB, the multipart upload must start before consent can attach to a known size, and the flow becomes harder to test.
- **(c) Phones upload files only.**

**Recommendation: (a).** Recordings at 64 kbps are small, so uploading after stopping is quick on a working connection.

**To verify** (task 12.3): that Safari's fragmented MP4 chunks, joined, play and pass `ffprobe`. Mobile Safari stops `MediaRecorder` when the page is backgrounded or the screen locks. The wake lock and the saved chunks are the mitigation.

### D10: "Say it out loud" (Open Question 8)

- **(a) Server-side answer.**
  - `createCapture` accepts `question_id`, stored on the capture.
  - The `audio.transcribe` handler passes it to `make_draft`. `make_draft` seeds the quote and records `answered` with the draft when the question is still open for the member, using the same open-question check `respondToQuestion` uses. If the question is not open, it records nothing.
  - `answer_with` gains `recording` for every question. Principle 16: recording works without transcription. The card shows "Say it out loud" when `recording` is listed.
- **(b) The web app records the answer** after the capture completes. A member who closes the tab while transcription runs would leave the question unanswered.
- **(c) Not in this change.**

**Recommendation: (a).**

### D11: The `audio.transcribe` job

Registered with `@job_kind("audio.transcribe", priority=…, max_concurrent=1)`. Its priority is below `page.read`, so a long recording does not hold back a page. It is enqueued by `createCapture` for kind `recording`, with `dedupe_key = capture:{id}`. The handler runs these steps, each safe to repeat:

1. Load the capture and the source. Skip ahead if a `transcript` already exists for the source.
2. If the provider is `none`: mark the transcript `unavailable` with the reason `not_configured`, then go to step 5.
3. Transcribe.
   - For Transcribe batch (over an hour), the first run starts the AWS job named `mosaic-{capture id}` and stores its name in the job payload. It then calls `ctx.reschedule(after_seconds=30)`, which uses no attempt. Later runs poll the same way until the AWS job ends.
   - On completion, the handler fetches the transcript JSON from the service-managed URI, then deletes the AWS job.
4. Store the `derived_texts` row and write the `ai_usage_events` row (operation `transcribe`, `audio_seconds`, `key_source = instance`).
5. Call `make_draft(db, capture, tidy=RecordingTidy(transcript or None), question_id=capture.question_id)`, passing the capture's `teller` payload through. `make_draft`:
   - makes the draft with the tidied text when there is a transcript, and with an empty body (or the question quote) when not
   - never makes a second draft
   - records the question answer (D10)
   - resolves the teller with the consent-derived confirmation (D5)

   Then mark the capture complete.

**Retries and failure.**

- A failure that may pass (throttling, 5xx, timeout) is retried with backoff (30 s × 2ⁿ, five attempts).
- A permanent failure, or the last attempt, marks the transcript `failed` and still runs step 5.
- A member's retry through `page-to-story`'s `retryCapture` re-runs steps 1 to 4. When the existing draft's body is still empty or only the question quote, the handler then fills it with `RecordingTidy`'s text. Otherwise it leaves the member's text alone.

**Concurrency and lease.**

- `max_concurrent=1` gives at most one `audio.transcribe` job per task at a time.
- The lease is 20 minutes, with a heartbeat while waiting on the provider.
- A synchronous Transcribe call is given up to 15 minutes.

### D12: Playback and headers

- **Player.** `<audio preload="metadata">` with `src` set to `/api/media/{id}/content`, plus a transcript list.
  - Choosing a line sets `currentTime`. The line containing `currentTime` is marked.
  - On a media `error` (for example the signed download URL reached its five-minute expiry), the player resets `src` and seeks back to the last position once, before showing an error.
- **Headers.**
  - Production CSP gains `media-src 'self' blob: https://*.amazonaws.com` in all three nginx copies.
  - Dev gains `media-src 'self' blob: https:`.
  - nginx gains `Permissions-Policy: microphone=(self)` in the same three places.
  - Camera and other features are left to the changes that need them.
- **Infra.**
  - IAM gains `transcribe:StartTranscriptionJob`, `transcribe:GetTranscriptionJob`, `transcribe:DeleteTranscriptionJob` and the synchronous API's action (`transcribe:TranscribeAudio`, to confirm). The existing bucket grant covers Transcribe reading the source with the task role's permissions.
  - `boto3` and `aioboto3` are raised to a release that includes `TranscribeAudio`.

### Contract

All new operations are experimental, tagged `world-capture`, and generated into the SDK (`just world-openapi`, `just world-sdk`).

- `story-attachments`' upload-start operation accepts `consent` for audio. For audio or any declared size over 16 MB, it answers with `{media_id, mode: "parts", part_size, part_count, expires_at}` instead of a single URL.
- `signUploadParts`: `POST …/media/{media_id}/upload/parts` with `{part_numbers: [int]}` (≤ 20) → `{parts: [{number, url}]}`.
- `getUploadProgress`: `GET …/media/{media_id}/upload` → `{part_size, part_count, received: [{number, size, etag}], expires_at}`.
- `completeUpload`: `POST …/media/{media_id}/upload/complete` with `{parts: [{number, etag}]}` → the confirmed media item, including `duration_ms`.
- `abortUpload`: `DELETE …/media/{media_id}/upload` → 204.
- `createCapture` (from `page-to-story`) accepts kind `recording` with `media_id`, `question_id?` and `teller?`. `teller` is `story-told-by`'s payload, the same shape story create takes. `getCapture` adds `transcript: {status: pending | made | unavailable | failed, reason?}`. `retryCapture` is `page-to-story`'s.
- The player reads the transcript with `listDerivedTexts` (`GET …/media/{media_id}/derived-texts`), taking the `transcript` kind.
- `listQuestions`' `answer_with` items gain `recording`.

Operations on an upload answer 404 to anyone but its starter.

### Observability

- **Spans:**
  - `media.upload.parts.sign` (`media_id`, `count`)
  - `media.upload.complete` (`media_id`, `kind`, `size_bytes`, `duration_ms`, `parts`, `result`)
  - `capture.audio.transcribe` (`capture_id`, `provider`, `model`, `audio_seconds`, `chunks`, `attempt`, `outcome`)
  - `transcription.request` (`provider`, `mode`: sync, batch or part)
  - The tidy call reuses `generate`'s span.
- **Metrics:**
  - `core_api_media_upload_completions_total{kind,result}`
  - `core_api_transcription_audio_seconds_total{provider}`
  - `core_api_transcription_duration_seconds{provider}` (histogram, wall time)
  - `core_api_transcription_failures_total{provider,reason}`
- **Logs:**
  - `media.upload.completed` (`media_id`, `user_id`, `kind`, `size_bytes`, `duration_ms`, `parts`)
  - `media.upload.refused` (`media_id`, `user_id`, `reason`)
  - `capture.transcribe.completed` (`capture_id`, `user_id`, `legacy_id`, `provider`, `audio_seconds`, `segments`, `speakers`)
  - `capture.transcribe.failed` (`capture_id`, `provider`, `reason`, `attempt`)
- **Never logged:** transcript text, filenames, consent wording.

## Risks / Trade-offs

- [Transcribe's synchronous API is a month old; its limits, formats and IAM action name are from the announcement and secondary sources] → The batch API is the fallback for every recording length up to four hours. Task 5.2 confirms the API shape against the botocore model before building on it.
- [Voxtral looks attractive because it is already in the catalog] → It is excluded for the reasons in D1. Its aliases remain until a catalog cleanup.
- [ffmpeg makes the image larger and can use CPU on a small task] → Transcode only when needed, one thread, one audio job at a time. The image-size check in task 1.3.
- [Presigned links expire during long listening] → The player reloads and seeks once (D12).
- [Mobile Safari stops recording when the page leaves the foreground] → Wake lock, saved chunks offered back, and a single note to keep the page open. Verified on a real iPhone in task 12.3.
- [Someone records a person who did not agree] → The confirmation cannot prove the truth. It makes the expectation explicit, and it records who confirmed and when. Removing a recording follows existing deletion rights: the owner deletes the media; a legacy `creator` deletes the story. A request process for people without accounts belongs with `story-told-by`'s person rules.
- [Speech recognition gets names and dialect wrong] → The raw transcript is kept as the record. The tidied draft is reviewed by its author before anyone else sees it. Custom vocabulary is a later option.
- [The tidy model drifts from the teller's words] → Windowed calls, the word-count guard, the raw transcript beside the draft, and an author-only draft.
- [Spend with no enforcement yet] → Two-hour cap, the capture rate limit from `page-to-story`, and ledger rows from the first recording (Phase 3 enforces). One 2-hour recording costs about $0.84.
- [Abandoned multipart parts cost storage] → The 7-day lifecycle abort and the daily sweep.
- [Two changes amend the same `media-upload-integrity` requirement] → `story-attachments` fixes the declared-size gap. This change's MODIFIED text includes that fix. Whichever archives second rebases its delta on the living spec.

## Migration Plan

1. **Migration** (additive): `media.duration_ms` (integer, nullable), `media.consent` (JSONB, nullable) and the `media_uploads` table. Downgrade drops them.
2. **Server.** Storage multipart methods, settings and limits, completion checks, and the upload operations, with nothing in the web app calling them.
3. **Infra.**
   - The CDK lifecycle rule and IAM statement, deployed by `cdk-deploy.yml`.
   - `TRANSCRIPTION_PROVIDER: transcribe` in staging's runtime env first, prod after verification.
   - nginx headers with the web release.
4. **Transcription.** Adapters and the `audio.transcribe` handler. With `none`, captures still complete with empty drafts.
5. **Web.** The recorder and uploader, then the player, then "Say it out loud".

**Rollback:**

- Setting `TRANSCRIPTION_PROVIDER: none` stops all transcription spend without a deploy of code.
- Reverting the web PRs removes the entry points. Stored recordings stay playable through the existing content route.
- The migration's downgrade drops the new columns and table. Consent records would then be lost, so downgrade only before the feature has stored any.

## Open Questions

The owner decisions are proposal Open Questions 1–8 (D1, D5, D7, D8, D3, D9, D4, D10). Facts to confirm during apply, which do not change specs:

- `TranscribeAudio`'s request shape, accepted formats (WebM and Ogg in particular), regions and IAM action name, from the botocore service model (task 5.2).
- Whether Amazon Transcribe's synchronous price ($0.007 per minute, reported) includes speaker labels (pricing page, task 12.6).
- Whether the compose profile's Whisper-compatible server image (`speaches`, formerly `faster-whisper-server`) serves `verbose_json` segments (task 6.3).

## Sources

Checked 2026-12-05.

- Amazon Transcribe synchronous API announcement, 2026-11-20: https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-transcribe-sync-api/. Limits (25 MB inline, 500 MB from S3, up to 1 hour), features and $0.0070/minute pricing are as reported by secondary summaries (https://www.darius.wiki/en/daily/2026-11-21/transcribe-sync-api/). **Confirm against AWS pricing.**
- Amazon Transcribe batch pricing, $0.006/minute in us-east-1 (design.md, 2026-12-05): https://aws.amazon.com/transcribe/pricing/
- Voxtral Small 24B model card (speech input on Converse): https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-mistral-ai-voxtral-small-24b-2507.html
- re:Post: Voxtral returning "Model does not support audio modality" since late October 2026: https://repost.aws/questions/QUvp_Dp2giQ3aBO8nS8uG1Fg/voxtral-model-error-when-processing-audio-for-eu-west-1. **Unconfirmed by AWS.**
- Voxtral marked Legacy, end of life March 2027: https://github.com/aws-samples/sample-per-model-bedrock/pull/315. **Secondary source.**
- Voxtral ~2 MB per request on Bedrock: https://stdapi.ai/api_openai_audio_transcriptions/. **Secondary source.**
- OpenAI transcription API (25 MB per file; `verbose_json` with segment timestamps): https://developers.openai.com/api/docs/guides/speech-to-text
- vLLM OpenAI-compatible transcription server (25 MB default, configurable): https://docs.vllm.ai/en/v0.32.0/serving/online_serving/speech_to_text/

## SDK verification on 2026-12-12

Task 5.2 found that the current aioboto3 15.5.0 requires aiobotocore 2.25.1 and botocore below 1.40.62. The highest compatible boto3 (1.40.61) lacks TranscribeAudio. Even aiobotocore 3.10.0 with boto3 1.43.117 lacks it. An isolated boto3 1.44.23 model contains TranscribeAudio with Media.MediaBytes (25 MB) or Media.MediaFileUri (same-region S3, 500 MB), Language or LanguageDetectionMode=IDENTIFY_LANGUAGE, ShowSpeakerLabels and MaxSpeakerLabels. No project dependencies changed. The synchronous IAM action and formats remain unverified.

The owner approved replacing aioboto3 with thread-backed boto3 for Bedrock on 2026-12-12. The updated lock uses boto3/botocore 1.44.23. The installed TranscribeAudio model supports 0.5 s to 1 hour, WAV, MP3, FLAC, M4A, MP4, Ogg, WebM and AMR. ShowSpeakerLabels requires MaxSpeakerLabels. TranscriptResponse contains Metadata.LanguageCode and Results.Items with Content, StartTime, EndTime and SpeakerLabel. The [AWS authorization reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_transcribe.html) lists transcribe:TranscribeAudio. StartTranscriptionJob and TranscribeAudio without a vocabulary need region-conditioned access without a job ARN. Get and Delete are scoped to mosaic-prefixed job ARNs.
