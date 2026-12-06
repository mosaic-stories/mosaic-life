## Why

Families keep their memories in photos long before anyone writes them down. Today a photo enters Mosaic Life one file at a time. Its date and place are typed by hand, even when the file already carries them. A photo with no story just sits in the gallery. [Capture, Tellers and Circles](../../../docs/design/2026-12-capture-and-circles/design.md#capture) names photo intake as the last Phase 1 change: many photos at once, dated and placed, and "a photo with no story becomes a question of its own." The [Phase 1 planning frame](../../../docs/design/2026-12-capture-and-circles/phase-1-plan.md) places it after `story-attachments` (A) and `page-to-story` (C), whose attachments, jobs and image input it uses.

## What Changes

- **Many photos at once.** The legacy's Media section accepts a selection of up to 50 photos (Open Question 5). Each file shows its own progress and uploads on its own. A failed file can be retried or dropped without touching the rest. Uploads go through the World API operations from `story-attachments`.
- **The date and place a photo carries.** After a photo is stored, the server reads the date it was taken and its GPS position from the file. The date becomes a suggestion. The position becomes a town-level place name ("near Dayton, Ohio"), found offline with no outside service. Both are offered only to the person who uploaded the photo, who can use or dismiss them. Nothing becomes a fact until a member accepts it, because a phone photo of an old print carries the day it was re-photographed (Open Questions 1 and 2).
- **Exact location never stays.** Exact coordinates are not stored. GPS and camera-owner fields are removed from the stored file, keeping its pixels and orientation. A new photo is shown only to its uploader until this has run. Existing photos are cleaned the same way in the background (Open Questions 2 and 3).
- **A description on request.** A contributor can ask for a short description of a photo. The low-cost model writes it from the image alone. It says only what can be seen, never guesses who someone is, and is kept as derived text beside the photo. It is labelled as written by a machine, is used as the image's alt text, and can be removed. With no AI provider or no allowance, the button waits, and nothing else about the photo is affected (Open Question 4).
- **Inline photos become attachments.** A photo an author placed inside their own story body is attached to that story as an illustration. This runs once for existing stories and then on every save, adding only. Without it those photos would look untold, and readers of the story could not open them under the new media rule. `story-attachments` leaves this to this change.
- **Photo questions.** The question engine gains a house-lens rule, `photo_untold`. It covers a photo the caller can see that is not attached to any story the caller can read. The card shows the photo and asks for its story. "Tell the story of this photo" opens the edit page with the photo shown. When the member first types, the draft is created and the photo is attached to it as an illustration. Photo questions are answered by a story only; "Talk it through" is not offered, because the biographer cannot see the photo (Open Question 6).
- **Google Photos stays out.** Picking from Google Photos moves to a follow-on change, `google-photos-picker` (Open Question 7). Apple Photos already works through the device's own picker.

## Capabilities

### New Capabilities

- `photo-intake`: selecting and uploading many photos, per-file progress and failure, reading the date and place a file carries, the suggestions and who sees them, removing location from stored files and holding a new photo back until that is done, the cleanup of existing photos, descriptions on request with their visibility, labelling, removal and waiting state, and inline story images becoming illustration attachments (backfill and on save).

### Modified Capabilities

- `world-questions`:
  - The house lens gains `photo_untold`, and the fixed order includes it.
  - A question states its answer types per question, and a photo question names its photo.
  - A new requirement says photo questions follow media and story visibility.
- `question-cards`:
  - A photo question card shows the photo and offers "Tell the story of this photo" in place of "Write about it".
  - "Talk it through" is offered only when the question can be answered by conversation.
- `story-authoring`:
  - The create-affordance requirement covers a photo question opening the edit page with its photo, still without writing.
  - A new requirement says photos shown before the first input are attached when the draft is created.

`media-upload-integrity`, `story-access` and `world-snapshot` are not modified here. The media read rule and media in the snapshot are owned by `story-attachments`. This change only holds a new photo back from non-uploaders until its details are read, through the media read rule that change defines.

## Impact

- **Backend.**
  - New `app/services/photos/`, holding the file reader, the place lookup, location removal and the description prompt.
  - Two job handlers registered with C's registry: `photo.details`, and `photo.describe` (the plan names only the second).
  - A migration adds the file-details columns to `media`.
  - Media confirm (both the World upload path and `/api/media`) queues `photo.details` for images.
  - Two data migrations: queueing existing images for preparation, and attaching inline story images.
  - An inline-image sync on every story content save.
  - `updateMediaDetails`, and the hold-back condition in A's `can_read_media`, both added here.
  - `app/data/geonames/`: a trimmed GeoNames town table under CC BY 4.0, with attribution.
  - The question engine gains the `photo_untold` rule, catalog entries, a `media_id` on the gap and answer types per question.
- **AI.**
  - Descriptions use `claude-haiku-5-5` through C's `generate()` with image input.
  - Each one writes an `ai_usage_events` row.
  - A new rate-limit bucket, `photo_describe`.
  - No other model calls; reading file details calls no model.
- **Contract.** New experimental World operations for a photo's details and description. `WorldQuestionGap` gains `media_id`. Regenerated `contracts/world-v1.openapi.json` and `apps/web/src/sdk/world/schema.d.ts`.
- **Web.**
  - A new bulk uploader in `features/media/` replaces `MediaUploader` in the legacy Media section.
  - The details panel gains suggestions, a "still preparing" state and the description.
  - `QuestionCard` gains a photo variant, and `StoryEditPage` takes photos from navigation state.
- **Dependencies.** Pillow, from C. No new service, no geocoding API, no new infrastructure.
- **Cost.**
  - A description is one image plus a short answer on the low-cost tier, about $0.002–0.004 each at current Haiku-class prices, to confirm at apply time.
  - Reading details is CPU and one object read and rewrite per photo, run one at a time by the jobs worker.
- **Docs.** A photos section in `apps/docs/docs/developer-guide/world-api.md`. GeoNames attribution in the docs and the app's credits.

## Non-goals

- Google Photos, Facebook or other library imports (follow-on `google-photos-picker`).
- HEIC and RAW files. iOS Safari already turns HEIC into JPEG for this upload control. Desktop browsers get a calm message asking for a JPEG.
- Video.
- Turning a photo's date or place into knowledge-layer events or places. Knowledge is gathered from stories only (principle 10). A photo's place reaches the knowledge layer when someone tells its story.
- Recognizing faces or naming the people in a photo. Tagging people stays manual.
- Descriptions for every photo automatically, descriptions in AI conversation context, and talking a photo through with the biographer. Each needs the image or its text in the chat path, which is a later change.
- Albums, sorting by date taken, or a timeline of photos.
- Raising the 10 MB image cap.

## Open Questions

Each needs an owner decision before apply. Options and recommendations are argued in design.md.

1. **What happens to the date a photo carries?** (design D2)
   - (a) Offer it to the uploader as a suggestion they can use or dismiss.
   - (b) Fill `date_taken` automatically when it is empty.
   - (c) Ignore it.

   Recommendation: **(a)**. Re-photographed prints and scans carry the wrong date. Only the uploader knows.
2. **What happens to a photo's GPS position?** (design D3)
   - (a) Turn it into a town-level place name using an offline GeoNames table. Offer that to the uploader only. Remove GPS from the stored file, and store no coordinates.
   - (b) As (a), but with a hosted reverse geocoder behind an adapter.
   - (c) Discard it and remove it from the file, with no suggestion.
   - (d) Keep the file as uploaded, and show nothing.

   Recommendation: **(a)**. It works self-hosted, a town is coarse enough not to point at a living person's house, and the file can no longer leak it.
3. **Is a new photo held back from other members until its location is removed?** (design D4)
   - (a) Yes. Only the uploader sees it until the details job has run, usually within seconds, with a "still preparing" state.
   - (b) No. It is visible at once, and removal follows.

   Recommendation: **(a)**. Under (b) any member can download the exact location during the gap or while the worker is down. Existing photos stay visible while the backfill cleans them.
4. **When is a photo described?** (design D6)
   - (a) Only when a contributor asks.
   - (b) Every image on upload.
   - (c) Automatically once a photo is attached to a story.

   Recommendation: **(a)**. A bulk upload of 300 photos under (b) is unmetered spend before `ai-usage-allowance` exists, for text nobody may read.
5. **How many photos in one selection?** (design D1)
   - (a) 50.
   - (b) 200.
   - (c) No limit.

   Recommendation: **(a)**. It keeps one batch to a few minutes on a phone. Members can choose again.
6. **Can a photo question be talked through with the biographer?** (design D7)
   - (a) No. Story only, until the chat path can carry an image.
   - (b) Yes, by sending the photo's description, when one exists, as context.
   - (c) Yes, as a text-only conversation about "a photo".

   Recommendation: **(a)**.
7. **Does the Google Photos picker belong in this change?** (design D9)
   - (a) A follow-on change, `google-photos-picker`.
   - (b) Here, behind a flag.

   Recommendation: **(a)**. It needs a second Google OAuth scope that Keycloak sign-ins cannot provide, server-side download with a short-lived token, and possibly app verification (unconfirmed). Its downloads drop location anyway.
