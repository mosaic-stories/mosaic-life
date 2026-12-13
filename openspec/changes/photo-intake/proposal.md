## Status

Approved by the owner on 2026-12-13, after the proposal was re-checked against the code that `story-attachments`, `story-told-by`, `page-to-story` and `recording-to-story` shipped to production. The decisions are recorded under [Owner decisions](#owner-decisions). Group 4.1 (description prompt) and 7.1 (question copy) remain `[owner]` review gates in tasks.md.

## Why

Families keep their memories in photos long before anyone writes them down. Today a photo enters Mosaic Life one file at a time. Its date and place are typed by hand, even when the file already carries them. A photo with no story just sits in the gallery, and only the person who uploaded it can put it on a story. [Capture, Tellers and Circles](../../../docs/design/2026-12-capture-and-circles/design.md#capture) names photo intake as the last capture change of Phase 1: many photos at once, dated and placed, and "a photo with no story becomes a question of its own." The [Phase 1 planning frame](../../../docs/design/2026-12-capture-and-circles/phase-1-plan.md) places it after `story-attachments` (A) and `page-to-story` (C), whose attachments, jobs and image input it uses. It also builds on `recording-to-story` (D), which added "Say it out loud" to every question.

## What Changes

- **Many photos at once.** The legacy's Media section accepts a selection of up to 50 photos. Each file shows its own progress and uploads on its own. A failed file can be retried or dropped without touching the rest. Uploads go through the World API operations from `story-attachments`, into the legacy's gallery.
- **The date and place a photo carries.** After a photo is stored, the server reads the date it was taken and its GPS position from the file. The date becomes a suggestion. The position becomes a town-level place name ("near Dayton, Ohio"), found offline with no outside service. Both are offered only to the person who uploaded the photo, who can use or dismiss them. Nothing becomes a fact until a member uses it, because a phone photo of an old print carries the day it was re-photographed.
- **Exact location never stays.** Exact coordinates are not stored. GPS and camera-owner fields are removed from every stored image, including pages captured from letters, keeping its pixels and orientation. The earlier object version is deleted from versioned storage. A new photo is shown only to its uploader until this has run. Existing images are cleaned the same way in the background.
- **A description on request.** A contributor can ask for a short description of a photo. The low-cost model writes it from the image alone. It says only what can be seen, never guesses who someone is, and is kept as derived text beside the photo. It is labelled as written by a machine, is used as the image's alt text, and can be removed and asked for again. With no AI provider or no allowance, the request waits, and nothing else about the photo is affected.
- **Any member can tell the story of a gallery photo.** An author may attach a photo another member placed in the gallery of the story's legacy to their own story, as an illustration. This grants no access: readers who cannot see that gallery see no trace of it, and the audience preview says so. The photo's owner can detach it from any story they can read, and deleting it removes it everywhere.
- **Inline photos become attachments.** A photo placed inside a story body is attached to that story as an illustration when its author could attach it by hand. This runs once for existing stories and then on every save, adding only. Without it those photos would look untold.
- **Photo questions.** The question engine gains a house-lens rule, `photo_untold`, for each gallery photo the caller can see that is attached to no story the caller can read. The card shows the photo and asks for its story. "Tell the story of this photo" opens the edit page with the photo, which is attached when the draft is created. "Say it out loud" opens the recorder with the photo, and the recording's draft carries it. "Talk it through" is not offered, because the biographer cannot see the photo. Answer types become per question.
- **Google Photos stays out.** Picking from Google Photos moves to a follow-on change, `google-photos-picker`. Apple Photos already works through the device's own picker.

## Capabilities

### New Capabilities

- `photo-intake`: selecting and uploading many photos, per-file progress and failure, reading the date and place a file carries, the suggestions and who sees them, removing location from stored images and holding a new photo back until that is done, the cleanup of existing images, descriptions on request with their visibility, labelling, removal and waiting state, and inline story images becoming illustration attachments (backfill and on save).

### Modified Capabilities

- `story-attachments`: the attach rule allows a gallery photo of the story's legacy owned by another member, as an illustration, granting nothing. The photo's owner keeps control of it on other members' stories.
- `media-access`: an attachment by someone other than the owner grants no read access, and an image is readable only by its owner until prepared.
- `world-questions`:
  - The house lens gains `photo_untold`, and the fixed order includes it.
  - Answer types are per question. A photo question is answered by `story` or `recording`, and names its photo.
  - A new requirement says photo questions follow media and story visibility.
- `question-cards`:
  - A photo question card shows the photo and offers "Tell the story of this photo" in place of "Write about it".
  - "Talk it through" and "Say it out loud" are offered only when the question can be answered that way. "Say it out loud" carries a photo question's photo to the draft.
- `story-authoring`:
  - The create-affordance requirement covers a photo question opening the edit page with its photo, still without writing.
  - A new requirement says photos shown before the first input are attached when the draft is created.
- `recording-capture`: a recording capture can name photos to attach to its draft.

`media-upload-integrity`, `story-access` and `world-snapshot` are not modified. The snapshot's rules already cover media and attachments. This change only adds the hold-back to the media rule they use.

## Impact

- **Backend.**
  - New `app/services/photos/`, holding the file reader, the place lookup, location removal, inline-image parsing and the description prompt.
  - Three job kinds registered with C's registry: `photo.details`, `photo.describe` and the one-shot `story.inline_backfill`. A `requeue` helper in `app/jobs/`.
  - Two schema migrations: the file-details columns on `media`, and `captures.illustration_media_ids`.
  - Two data migrations that insert job rows: one per existing image, and the single inline backfill job.
  - `StorageAdapter.write_bytes`, which deletes the replaced S3 version.
  - Media confirm queues `photo.details` for images. `media.created` is noted at preparation instead of confirm for images.
  - The hold-back in `can_read_media` and `readable_media_filters`. The wider attach rule and owner detach in `services/attachments.py`. Non-owner attachments in the view (`world_snapshot.py`) and the preview (`story_audience.py`).
  - Inline-image sync after each of the six story content writes.
  - `app/data/geonames/`: a trimmed GeoNames town table under CC BY 4.0, with attribution.
  - The question engine gains the `photo_untold` rule, a catalog entry, `media_id` on the gap, and answer types per rule.
- **AI.**
  - Descriptions use `claude-haiku-5-5` through C's `generate()` with image input, gated by C's `llm_images` provider check.
  - Each one writes an `ai_usage_events` row.
  - A new rate-limit bucket, `photo_describe` (30 an hour).
  - No other model calls. Reading file details calls no model.
- **Contract.** New experimental World operations: `getMedia`, `updateMediaDetails`, `retryMediaPreparation`, `requestMediaDescription` and `removeMediaDescription`. `WorldMedia.preparing`, `WorldQuestionGap.media_id` and `illustrations` on recording `createCapture` are added. `attachMedia` and `detachMedia` change rules, not shapes. Regenerated `contracts/world-v1.openapi.json` and `apps/web/src/sdk/world/schema.d.ts`.
- **Web.**
  - A new bulk uploader and `useGalleryUpload` hook in `features/media/` replace `MediaUploader` in the legacy Media section. A `putUploadWithProgress` is added to the World SDK.
  - The details panel gains suggestions, a "still preparing" state and the description, replacing the "AI Insights / Coming soon" placeholder.
  - `QuestionCard` gains a photo variant and shows "Talk it through" only when the question allows it.
  - `StoryEditPage` takes photos from navigation state into `AttachmentStrip` as pending tiles. `RecordingPage` shows the photo and sends it with the capture.
  - The audience preview says when a photo on the story is visible only to its gallery's members.
  - A "Credits" section on the About page.
- **Dependencies.** Pillow, already added by C. No new service, no geocoding API, no new infrastructure.
- **Cost.**
  - A description is one image plus a short answer on the low-cost tier, about $0.002–0.004 each at current Haiku-class prices, to confirm at apply time.
  - Reading details is CPU plus one object read, rewrite and version delete per image, run one at a time by the jobs worker.
- **Docs.** A photos section in `apps/docs/docs/developer-guide/world-api.md`. A new credits page in the docs site.

## Non-goals

- Google Photos, Facebook or other library imports (follow-on `google-photos-picker`).
- HEIC and RAW files. iOS Safari already turns HEIC into JPEG for this upload control. Desktop browsers get a calm message asking for a JPEG.
- Video.
- Turning a photo's date or place into knowledge-layer events or places. Knowledge is gathered from stories only (principle 10). A photo's place reaches the knowledge layer when someone tells its story.
- Recognizing faces or naming the people in a photo. Tagging people stays manual.
- Descriptions for every photo automatically, descriptions in AI conversation context, and talking a photo through with the biographer. Each needs the image or its text in the chat path, which is a later change.
- A gallery photo becoming readable to a story's readers through the story. Attaching another member's photo grants nothing. Widening that is a separate audience decision.
- A "choose from the gallery" picker on the edit page, and photos on page captures.
- A "remove from gallery" operation. Only deleting a photo exists today.
- Albums, sorting by date taken, or a timeline of photos.
- Raising the 10 MB image cap.
- Bedrock guardrails on `generate()`.

## Owner decisions

On 2026-12-13 the owner chose the recommended option for decisions 1–7, chose 8b against the recommendation, and chose 9a. Options and reasoning are in design.md.

1. **The date a photo carries** (design D2). **(a) A suggestion to the uploader**, who uses or dismisses it. Not chosen: (b) fill `date_taken` when empty; (c) ignore it.
2. **A photo's GPS position** (design D3). **(a) A town-level name from an offline GeoNames table**, offered to the uploader only, with GPS removed from the file and no coordinates stored. Not chosen: (b) a hosted reverse geocoder; (c) remove with no suggestion; (d) leave the file alone.
3. **Holding a new photo back** (design D4). **(a) Yes.** Only the uploader sees it until its location is removed. Not chosen: (b) visible at once.
4. **When a photo is described** (design D6). **(a) Only when a contributor asks.** Not chosen: (b) every image on upload; (c) on first attachment.
5. **Photos per selection** (design D1). **(a) 50.** Not chosen: (b) 200; (c) no limit.
6. **"Talk it through" on a photo question** (design D8). **(a) No**, until the chat path can carry an image. Not chosen: (b) seed with the description; (c) a text-only conversation.
7. **Google Photos picker** (design D12). **(a) A follow-on change, `google-photos-picker`.** Not chosen: (b) here, behind a flag.
8. **Whose photos get a photo question** (design D7). Raised by the re-check: `story-attachments` let an author attach only their own media, so a question about someone else's photo could never be answered by attaching it. **(b) Any gallery photo.** Any author may attach a gallery photo of the story's legacy to their own story as an illustration, granting nothing, with the owner able to detach it. Not chosen: (a) the uploader's own photos only (recommended, keeping A's rule untouched); (c) record the photo on the response without attaching it.
9. **"Say it out loud" on a photo question** (design D8, D9). Raised by the re-check: `recording-to-story` offers it on every question. **(a) Yes.** The recording capture names the photo, and its draft attaches it. Not chosen: (b) writing only.
