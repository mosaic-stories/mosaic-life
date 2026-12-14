## Status

Implemented and verified on staging. The owner signed off on the manual tasks on 2026-12-12. The [edit-screen retry follow-up](../archive/2026-12-12-retranscribe-from-edit-screen/proposal.md) is implemented and archived. Archive this change after the release PR from `develop` to `main` merges.

## Why

Many people tell a story more easily than they write one, and a recording of a grandparent's voice is often the thing a family most wants to keep. Today the engine takes only typed text and images under 10 MB. [Capture, Tellers and Circles](../../../docs/design/2026-12-capture-and-circles/design.md) makes capture Phase 1, and this change is its fourth row: a recording made in the browser, or an audio file recorded elsewhere, becomes a story draft, and the audio is kept beside it with its transcript. The [Phase 1 planning frame](../../../docs/design/2026-12-capture-and-circles/phase-1-plan.md) fixes the shared names this change builds on.

## What Changes

- **Audio sources.** Media accepts audio (WebM/Opus, Ogg/Opus, MP4/AAC, M4A, MP3, WAV, FLAC). Audio has its own size and length limits, separate from the 10 MB image cap (Open Question 5). Each audio source records its duration. Audio enters only through a capture. The gallery upload stays image-only.
- **Resumable upload.** Large files upload in parts straight to storage. An interrupted upload picks up from the last part received instead of starting again. At completion the stored object is checked against the declared size, the limit for its kind, and its actual audio content. Uploads left unfinished are cleaned up. The local storage backend supports the same flow, so self-hosting keeps working.
- **Recording consent.** Before any audio is stored, the member confirms one of two things: everyone whose voice is in the recording knows it is being kept, or the person recorded has died. The confirmation is stored with the source and is included in the export. Without it, the upload is refused (Open Question 2, principle 17). When the member names the recorded person as the story's teller, the same confirmation satisfies `story-told-by`'s teller confirmation, so the member is asked once.
- **Transcription.** A transcription adapter with `none` as the default. A hosted choice uses Amazon Transcribe. A self-hosted choice uses any Whisper-compatible endpoint. The adapter owns splitting long files to fit the provider's limits (Open Question 1). The transcript is kept as derived text on the source, with timed segments and speaker labels when the provider gives them. Each transcription writes a ledger row in seconds of audio.
- **The draft.** When the transcript is ready, the capture opens an author-only draft. The draft is the transcript lightly tidied in the teller's words, with the recording attached as its source. The raw transcript stays with the recording (Open Question 3). One recording makes one draft. The attachment covers the whole recording, so the range can later back several stories (Open Question 4). With no transcription provider, the draft still opens, empty, with the recording attached for the member to write from (principle 16).
- **Web app: record or upload.** "Record a story" sits beside the other capture entries:
  - The recorder works in the desktop and mobile browser while online. It keeps the screen awake, saves what it has recorded on the device as it goes, and offers back a recording interrupted by a closed tab (Open Question 6).
  - "Upload a recording" accepts an audio file.
  - Both show upload progress in calm language and resume after a dropped connection.
- **Web app: listen with the transcript.** The edit page and the reading page show a player for an attached recording, with its transcript beside it. Choosing a line plays from there.
- **Web app: "Say it out loud".** Question cards gain a third answer, "Say it out loud". It opens the recorder for that question. When the draft is made, the question is recorded as answered with it (Open Question 8). Questions list `recording` among their answer types.
- **Browser permissions.** The web app's security headers allow audio playback from the app, from local blobs and from the media host, and allow the microphone for the app's own origin only.

## Capabilities

### New Capabilities

- `resumable-media-upload`: uploading a large source in parts through the World API. Covers starting, signing parts, reporting progress, completing with integrity checks, aborting, limits by kind, and cleanup of unfinished uploads.
- `recording-capture`: a recording or audio file becoming a story draft. Covers consent, the transcription adapter and its `none` default, transcript derived text with segments and speakers, the draft and its attachment, long recordings, failure and retry, usage rows, answering a question by recording, and the contract operations.
- `recording-ui`: the web app's recorder, audio upload, progress and resume, the mobile experience, the player with transcript, and "Say it out loud".

### Modified Capabilities

- `media-upload-integrity`: the size check at completion covers multipart uploads and per-kind limits. Audio is also checked for audio content.
- `frontend-security-headers`: adds audio playback sources and a Permissions-Policy that allows the microphone for the app's origin only.
- `world-questions`: answer types include `recording`. A question answered by a recording is recorded as answered when its draft is made.
- `question-cards`: cards offer "Say it out loud".

## Impact

- **Depends on**
  - `story-attachments`: World upload operations, `story_attachments` with `range`, `can_read_media`.
  - `page-to-story`:
    - the jobs table and the `@job_kind` registry with `priority` and `max_concurrent`
    - `ctx.reschedule`, `@periodic_job`, `retryCapture`
    - `captures`, `derived_texts` and the `listDerivedTexts` read, `ai_usage_events`
    - the non-streaming `generate` call
    - `make_draft` with a pluggable `TidyStrategy` and `question_id`
    - the edit page's source panel
  - When `story-told-by` has shipped, a recording capture passes its `teller` payload (resolved by `resolve_teller`).
- **Backend.** New `app/adapters/transcription/` (protocol, `none`, `transcribe`, `whisper`). New `audio.transcribe` job handler. Multipart methods on `StorageAdapter` for S3 and local storage. World upload operations for parts. Audio types and per-kind limits in `config/settings.py`. A migration adding `duration_ms` and `consent` to `media`.
- **Container.** `ffmpeg` (with `ffprobe`) is added to the core-api image for measuring audio and splitting long files (Open Question 7).
- **Infra.**
  - IAM gains the Amazon Transcribe actions.
  - Both media buckets gain an abort-incomplete-multipart lifecycle rule.
  - `TRANSCRIPTION_PROVIDER` is set in `infra/config/runtime-env/`.
  - The CSP in `apps/web/nginx.conf` (all three copies) and `vite.config.ts` gains `media-src`, and nginx gains a Permissions-Policy header.
  - An optional compose profile runs a Whisper-compatible server for local work.
- **Contract.** New experimental operations in `contracts/world-v1.openapi.json` for parts, progress, completion and abort. Recording fields join `createCapture`. `recording` joins `answer_with`. Additive.
- **Web.** New `features/recording/` (recorder, multipart uploader, player with transcript). The question card gains a control. The capture entry and the source panel come from `page-to-story`.
- **Cost.** Amazon Transcribe is about $0.007 per minute through the synchronous API. A 30-minute recording costs about $0.21, plus a low-tier model call to tidy the draft. Storage is S3 standard, then the bucket's existing tiering. Nothing is enforced yet; the ledger records it.

## Non-goals

- Realtime transcription, live captions or voice conversation with personas. The March 2026 voice design stays out of scope.
- An offline recorder app. Recording works in the browser while online. Principle 18 keeps the upload contract usable by a later app, which needs token auth first.
- Splitting one recording into several stories, by hand or by AI. The attachment range is stored for that later.
- Naming speakers or linking a speaker label to a person or teller.
- Editing the transcript. The derived text is the machine's faithful record; the member edits the draft.
- Audio in the legacy gallery, or audio uploaded outside a capture.
- Video.
- Enforcing an allowance or member keys (Phase 3).
- Translating transcripts.

## Owner decisions

On 2026-12-12 the owner approved the recommended choices 1A, 2A, 3A, 4A, 5B, 6A, 7A and 8A. The owner also approved version 1 of the consent and recording copy. See [the verification record](tasks.md#staging-sign-off) for rollout status.

1. **Transcription provider** (design D1). (a) An adapter with `none` as default: Amazon Transcribe hosted (the synchronous API up to an hour, batch above) and a Whisper-compatible endpoint for self-hosting. (b) Mistral Voxtral on Bedrock, already in our model catalog. (c) Amazon Transcribe only. Recommendation: **(a)**. Voxtral is reported to refuse audio on Bedrock since October 2026, is marked Legacy with end of life in March 2027, and takes about 2 MB of audio per request.
2. **Recording consent** (design D5). (a) A required confirmation by the recorder, stored with the source, with two bases: `knows` or `deceased`. It doubles as the teller confirmation when the recorded person is named as teller. (b) A line of copy. (c) Nothing. Recommendation: **(a)**, with the wording reviewed by the owner.
3. **Draft from a recording** (design D7). (a) Lightly tidied and faithful, with the raw transcript kept with the source. (b) The raw transcript. (c) Written up by AI. Recommendation: **(a)**.
4. **One recording, many stories** (design D8). (a) One draft, attached to the whole recording, with the range field kept for later splitting. (b) AI proposes splits. (c) The member splits by hand now. Recommendation: **(a)**.
5. **Longest recording** (design D3). (a) 1 hour or 250 MB. (b) 2 hours or 500 MB. (c) 4 hours or 2 GB. Recommendation: **(b)**. Both limits are instance settings.
6. **Recording on a phone** (design D9). (a) Record in the mobile browser with the screen kept awake, saving to the device as it goes, and upload after stopping. (b) Also upload parts while recording. (c) Phones upload files only. Recommendation: **(a)**.
7. **Audio tools in the API image** (design D4). (a) Add `ffmpeg` and `ffprobe` to measure audio and split long files. (b) No audio tools: trust the browser's duration and the provider's limits. (c) A separate audio worker. Recommendation: **(a)**.
8. **"Say it out loud"** (design D10). (a) A third control on question cards. The server records the answer when the draft is made, through `make_draft`'s `question_id`. (b) The same control, but the web app records the answer after the capture completes. (c) No question answer by recording in this change. Recommendation: **(a)**.
