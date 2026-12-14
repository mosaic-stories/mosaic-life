# World API

The World API is how an app reads what Mosaic Life knows about a legacy: the people, places, events and relationships gathered from its stories, the stories themselves, and a place for the app to keep its own state. It lives under `/api/world/v1/legacies/{legacy_id}` in core-api.

This page is for developers who build a client or add a write path. The design is in the `world-api-foundation` and `question-engine` OpenSpec changes (`openspec/changes/`) and in [ADR 0003](https://github.com/mosaic-stories/mosaic-life/blob/main/docs/adr/0003-postgres-knowledge-store.md). The architecture summary is in `docs/architecture/MVP-SIMPLIFIED-ARCHITECTURE.md`.

!!! warning "Experimental"
    The contract is versioned `0.x` and every operation carries `x-experimental: true`. Paths, fields and event names can change until the contract is declared stable. The five knowledge operations shipped before this change (`listNodes`, `getNode` and the three review POSTs) keep their paths and behavior.

## Operations

Every operation has an explicit `operationId`, which is also the name a generated client uses. All of them need a session cookie and legacy membership.

| operationId | Method and path (after `/api/world/v1/legacies/{legacy_id}`) | Purpose |
|---|---|---|
| `getWorld` | `GET /world` | Snapshot, conditional request or incremental sync |
| `getWaiting` | `GET /waiting` | What is waiting for the caller to look at: a count and a few names (reviewers only) |
| `listPeople` | `GET /people` | The people the caller may name as a story's teller (`advocate` and above; see [People and tellers](#people-and-tellers)) |
| `streamEvents` | `GET /events` | Server-Sent Events: tells a member that their view changed |
| `listQuestions` | `GET /questions` | Open questions for the caller (`advocate` and above) |
| `respondToQuestion` | `PUT /questions/{question_id}/response` | Mark a question answered, or put it away (`advocate` and above) |
| `startQuestionConversation` | `POST /questions/{question_id}/conversation` | Talk a question through with the biographer (`advocate` and above) |
| `listNodes` | `GET /nodes` | Paged list of gathered entities (first-slice endpoint) |
| `getNode` | `GET /nodes/{node_id}` | One entity with its claims |
| `confirmClaim` | `POST /claims/{claim_id}/confirm` | Mark a detail as right (`advocate` and above) |
| `disputeClaim` | `POST /claims/{claim_id}/dispute` | Mark a detail as not right (`advocate` and above) |
| `withdrawClaimMark` | `POST /claims/{claim_id}/withdraw` | Take the caller's mark back |
| `listAppState` | `GET /apps/{app_id}/state/` | List documents (no values) |
| `getSharedState` | `GET /apps/{app_id}/state/shared/{key}` | Read a shared document |
| `putSharedState` | `PUT /apps/{app_id}/state/shared/{key}` | Create or replace a shared document |
| `deleteSharedState` | `DELETE /apps/{app_id}/state/shared/{key}` | Remove a shared document |
| `getMyState` | `GET /apps/{app_id}/state/me/{key}` | Read the caller's private document |
| `putMyState` | `PUT /apps/{app_id}/state/me/{key}` | Create or replace a private document |
| `deleteMyState` | `DELETE /apps/{app_id}/state/me/{key}` | Remove a private document |

All World routes go through one access dependency (`world_access` in `app/routes/world_deps.py`). It answers 401 without a session and 403 for a caller who is not a member of the legacy. A legacy that does not exist also answers 403, so the two cases cannot be told apart. Bearer tokens will attach to this dependency later; today the session cookie is the only credential.

## The snapshot

`GET /world` returns everything the caller may see of one legacy in one response. It is not paged: a legacy holds hundreds to low thousands of entities.

| Field | Contents |
|---|---|
| `mode` | `full` or `delta` (see [Syncing](#syncing)) |
| `cursor` | The caller's position in the change log. Opaque; send it back as `since` |
| `legacy` | `id`, `name`, `subject_node_id` (null until a visible claim refers to the subject) |
| `viewer` | `role` and `can_review` |
| `nodes` | `id`, `type`, `name`, `created_at` |
| `claims` | `id`, `subject_node_id`, `predicate`, `object_node_id` or `object_value`, `qualifier`, `status`, `source`, `evidence`, `confirmed_by`, `my_mark` |
| `stories` | `id`, `title`, `author_id`, `visibility`, `status`, `created_at`, `attachments` (see [Media and attachments](#media-and-attachments)), `teller_person_id` (see [People and tellers](#people-and-tellers)) |
| `media` | The photos the caller may read that are in this legacy's gallery or attached to a returned story (see [Media and attachments](#media-and-attachments)) |
| `people` | The tellers of the returned stories, and no one else (see [People and tellers](#people-and-tellers)) |
| `users` | `id` and `name` for every user the items above refer to |
| `present` | Delta only: the ids of everything visible now, per collection |

Collections refer to each other by id, and every reference resolves inside the same response. There is no separate edge list: an edge is a claim whose `object_node_id` is set. A claim with `object_value` is a plain fact such as a date.

What the caller sees follows the knowledge-read rules, applied to the whole legacy:

- A claim is visible when the caller can read a story that evidences it. `evidence` lists only such stories.
- An entity is visible when a visible claim names it as subject or object.
- Members below `advocate` get `confirmed` claims only.
- `disputed` claims are left out unless the caller passes `include=disputed` and can review (`advocate` and above). For anyone else the parameter is ignored.
- Story bodies are not in the snapshot. Media the caller can read is, in `media`; see [Media and attachments](#media-and-attachments).

### Conditional requests

The response carries a weak `ETag` and `Cache-Control: private, no-cache`. The tag is a digest of the view the caller would receive, not of the legacy's version. Send it back as `If-None-Match`; if the caller's view is unchanged the answer is `304` with no body, whatever else happened in the legacy. This is deliberate: a change the caller cannot see must not be observable, so the tag is computed per caller. The cost is that a 304 still runs the snapshot queries.

## Syncing

A client that holds a snapshot asks for what changed instead of downloading it again.

1. Load once with no parameters. Keep `cursor`, the `ETag` header, and the collections.
2. To sync, call `GET /world?since=<cursor>` with `If-None-Match: <etag>`. Pass the same `include` as on the first load.
3. `304`: nothing the caller can see changed. Keep what you hold.
4. `mode: "full"`: replace everything you hold. The server answers `full` instead of an error when it cannot honor the cursor: unreadable or tampered, issued to another user or legacy, issued for a different `include`, ahead of the log, older than the oldest retained log row, or older than a change to the caller's own membership.
5. `mode: "delta"`: apply it with `present`, as below.

Applying a delta:

- Each collection holds the current form of every visible item that the change log names after the cursor, plus the items they refer to (so a claim you never held arrives with its entities and stories). Insert or replace those by `id`.
- `present` lists the ids of everything the caller can see now, in each of `nodes`, `claims`, `stories` and `users`. Keep exactly those ids and drop everything else you hold. This is how deletions and items that became hidden reach the client; a deleted item and a hidden one look the same, so a delta never says that a hidden thing existed.
- Take `legacy`, `viewer` and the new `cursor` from the response, and the new `ETag` from the header. The tag on a delta is the digest of the full view, which is what a client holds after applying it.
- If `present` names an id you do not hold and the delta did not send it, you are out of step. Fetch a full snapshot. The web SDK does this automatically, so a client stays correct even if a write path forgot to record its change.

### Cursors

A cursor is encrypted with a key derived from the session secret and carries the legacy, the user, the log version and the `include` setting. A client cannot read a counter out of it, and rotating the session secret invalidates every cursor (each client then pays for one full snapshot). Treat it as an opaque string of at most 1024 characters.

## What is waiting

`GET /waiting` tells an app, in a few hundred bytes, whether anything in one legacy is waiting for the caller, so it can invite the member without downloading the legacy's whole world. Today it reports one kind of thing: gathered details no one has reviewed.

A detail is **waiting** when it is a person, place, event or other entity of the legacy (not the legacy's own subject) whose identity claim the caller can see and that is still `proposed`. These are the details the legacy page labels "Suggested" and offers "Looks right" and "Not right" on. A detail that any member has confirmed or marked not right is no longer waiting.

| Field | Contents |
|---|---|
| `viewer` | `role` and `can_review`, as in the snapshot |
| `details.count` | How many details are waiting |
| `details.newest_at` | When the newest waiting detail was gathered; null when none |
| `details.sample` | Up to three waiting details (`id`, `type`, `name`), most recently gathered first, then by name |

- **Only reviewers are told anything.** For a member who cannot review (`admirer`, or `can_review: false`) the count is zero and the sample is empty. Members below `advocate` cannot see proposed claims at all, so nothing is disclosed.
- **Same visibility as the snapshot.** The read is built from the helpers the snapshot uses, so for the same caller its count equals the non-subject entities with a `proposed` identity claim in the snapshot, and every name is one of them. A change the caller cannot see (another member's personal story, someone else's draft) does not alter the answer.
- **Read-only.** The read writes nothing and notes no change, so a sync cursor and an open event stream are unaffected by asking.
- The response carries `Cache-Control: private, no-cache`. There is no `ETag` and no cursor; ask again when you need a fresh answer.

## Questions

`GET /questions` returns the questions Mosaic Life would like a member to answer about one legacy. The engine looks at what the member can already see, finds what is missing, and asks about it. Any surface can render the list: the web app's Overview and legacy page do today.

Questions are experimental and ship with one lens, the house lens (the subject's home and the things in it).

### Reading questions

| Parameter | Meaning |
|---|---|
| `lens` | Optional. `house` is the only value; any other value answers 422 |
| `limit` | How many to return, 1 to 20. Default 3 |

| Field | Contents |
|---|---|
| `viewer` | `role` and `can_review`, as in the snapshot. Here `can_review` means the caller may contribute |
| `questions` | Up to `limit` questions, in order |
| `has_more` | True when more questions exist beyond `limit`. There is no count, on purpose |

Each question has:

| Field | Contents |
|---|---|
| `id` | Stable identifier (see [Question identifiers](#question-identifiers)) |
| `lens` | `house`, or null for a starter that has no lens |
| `kind` | `gap` (a rule found it in the caller's view) or `starter` (a written question) |
| `text` | The question, ready to show |
| `gap` | Gap questions only: `rule`, `node_id` (the entity it concerns, when there is one) and `reason`, a written sentence saying why it is asked |
| `answer_with` | The ways to answer it: `story`, `conversation`, `recording`. A photo question (`photo_untold`) carries only `story` and `recording` |

**Who gets questions.** Only members who can add stories to the legacy: `advocate` and above. Anyone else gets an empty list and `viewer.can_review: false`, and the rules never run. A caller who is not signed in or not a member is refused as for any World read (401, 403).

**Conditional requests.** The response carries a weak `ETag` and `Cache-Control: private, no-cache`. Send the tag back as `If-None-Match`; an unchanged answer is `304` with no body. The tag changes when the caller's view changes, when the caller answers or puts away a question, and when the day changes (starters are reordered daily).

**Read-only.** The read writes no row, notes no change in the log, sends no event and calls no language model. A sync cursor or an open event stream is unaffected by asking.

### What each caller sees

Questions are derived only from the caller's own view of the legacy, the same view the [snapshot](#the-snapshot) returns. The rules are applied to that view and to nothing else, so:

- A question never names an entity the caller cannot see.
- A question never exists only because of something the caller cannot see. If the only story that describes the home is another member's `personal` story, the caller still gets the "no home described" question, and no question names that home.
- Suggested and confirmed entities count. An entity whose identity was marked not right does not, and its questions stop.

If you add a rule, build it from the view (`WorldView`) and not from a direct query on `kg_*` or stories, or you will lose this guarantee.

### Lenses

A lens is a point of view on what to ask about. Every question states its lens.

- `lens=house` returns the house rules and the starters marked `house`.
- No lens returns the house rules plus every starter, including starters that carry no lens. A starter with no lens is never returned when a lens is asked for.

Any value other than `house` is a 422. New lenses are added by extending the rules and the catalog, not the response shape.

### The house rules

Gap questions come first, in this order. Within a rule, the entity gathered most recently comes first, then by name.

| Rule | Asked when | Names an entity |
|---|---|---|
| `no_home` | No visible place has `place_type` `residence` | No |
| `home_thin` | A visible residence is evidenced by exactly one readable story. One question per residence | Yes |
| `object_untold` | A visible object is evidenced by one readable story and has no description. One question per object | Yes |
| `no_objects` | No object is visible | No |

A gap question stops being returned once its gap is filled in the caller's view: a second story about the residence ends `home_thin`, a description ends `object_untold`.

After the gap questions come the **starters**: written questions from the same catalog, used when a legacy is still thin (a favorite meal, a lesson, a place the subject loved). Their order is per member per day (a hash of the member, the date and the starter id), so two members, or the same member on two days, see different orders and nothing is stored. Gap questions keep their order from day to day.

### The catalog and wording

`services/core-api/app/config/question_catalog.yaml` holds the wording: one to three phrasings and a `reason` per rule, and the starters. `{name}` is the legacy's name and `{entity}` the place or object. A phrasing is picked from the question's identifier, so an entity always gets the same wording. Nothing is sent to a model to find or word a question. Readers are often grieving, so the catalog has to keep the gentle register: no counts, no urgency. Copy changes need review.

### Question identifiers

An `id` is `q_` followed by 20 characters of a hash of the legacy, the lens, the rule and the subject (the entity's node id, or the starter's id). It is:

- the same on every read and for every member while the gap or starter exists;
- never reveals the entity: the node id is hashed, and the entity appears only in `gap.node_id` for callers who can see it;
- a new identifier when the gap changes (a different entity, or a different rule).

Treat it as opaque. It is the key under which replies are stored, and the only thing the two writes take.

### Responses

A member can answer a question or put it away.

| `response` | Effect for that member |
|---|---|
| `answered` | The question is not returned again |
| `put_away` | The question is not returned for 30 days from the reply, then comes back if its gap still exists |

- A reply belongs to one member. It never changes what another member receives.
- The latest reply for a question replaces the earlier one, so a member can put a question away and later answer it.
- A reply is **not knowledge**. It is a row in `question_responses` (member, legacy, question identifier, response, optional story and conversation, times). It creates no entity, claim or review mark, never touches the `kg_*` tables or app state, and notes no world change. The question text is not stored; the identifier is enough to derive it again.
- A reply is accepted only for a question that is open for the caller now. Anything else answers 404, so a reply cannot be planted for an arbitrary identifier.
- One exception: attaching a photo closes its photo question, so an `answered` reply that names the caller's own story with that photo attached is also accepted for the photo's question. The server recomputes the question's identifier from each photo on the story; a `put_away`, another member's story, or a photo that is not on the named story still answers 404.

`PUT /questions/{question_id}/response` takes `{"response": "answered" | "put_away", "story_id": <uuid, optional>}` and returns `{question_id, response, story_id, conversation_id, updated_at}`. `story_id` is the story the member wrote for the question and must be their own story that belongs to the legacy.

| Code | Meaning |
|---|---|
| 401, 403 | No session, not a member, or a role below `advocate` |
| 404 | The question is not among the caller's open questions (or, for `answered`, the photo question of a photo on the named story) |
| 422 | `story_id` is not the caller's own story in this legacy, or the body is malformed |

**Export and deletion.** The data export has a `questions` section with each of the member's replies: question identifier, legacy, response, any story or conversation identifier, and times. Deleting the account removes the member's replies, and deleting a legacy removes all of its replies. Deleting a story or a conversation keeps the reply and clears the reference.

### Talking a question through

`POST /questions/{question_id}/conversation` starts a biographer conversation from a question. In one transaction it:

1. checks the question is open for the caller (404 otherwise, and then nothing is created);
2. creates a biographer conversation linked to the legacy whose first message is the question text;
3. records the question as `answered` with that conversation.

It returns `{conversation_id}`. It does not call the model. The client then opens the AI chat on that conversation with seed mode `question`:

```
POST /api/ai/conversations/{conversation_id}/seed?seed_mode=question
```

The biographer's opening reply streams from the existing seed path, with its usual limits. The status codes are 401, 403 and 404 as above.

### Observability

The read and the writes emit the spans `world.questions.read` and `world.questions.respond`, the histogram `core_api_world_questions_duration_seconds` and the counter `core_api_world_question_responses_total` (by `answered` or `put_away`; a conversation start counts as `answered`). Question text and entity names are never logged.

### Contract and client

The three operations are in the published contract, each marked `x-experimental`. After changing a question route or schema, run `just world-openapi` then `just world-sdk` and commit both generated files; see [Regenerating](#regenerating). The TypeScript client is `apps/web/src/sdk/world/questions.ts`.

## Media and attachments

A member can upload a photo for a legacy, confirm it, and attach it to one of their own stories. A story then carries its attachments, and the photo is readable through the World API by the people who may read that story. Attaching never adds a photo to the legacy's gallery.

!!! warning "Experimental"
    All seven operations below are marked `x-experimental` in the contract and can change until it is declared stable. They are in the `world-media` tag.

### Operations

All of them are under `/api/world/v1/legacies/{legacy_id}` and need a session cookie and legacy membership, as for every World route. Writes need role `advocate` or above.

| operationId | Method and path (after `/api/world/v1/legacies/{legacy_id}`) | Who may call | Status codes |
|---|---|---|---|
| `createMediaUpload` | `POST /media/uploads` | `advocate` and above | 201 created; 400 type or size not allowed; 403; 422 |
| `confirmMediaUpload` | `POST /media/{media_id}/confirm` | The uploader only, through the legacy the upload was started for | 200; 400 file missing, oversize or wrong size; 403; 404 no such upload for this member in this legacy; 422 |
| `getMediaContent` | `GET /media/{media_id}/content` | Anyone who may read the item (see [Who can read media](#who-can-read-media)) | 307 to a signed address; 403 not a member; 404 not readable in this legacy; 422 |
| `listStoryAttachments` | `GET /stories/{story_id}/attachments` | Any member who may read the story | 200; 403 not a member; 404 story not in this legacy or not readable; 422 |
| `attachMedia` | `PUT /stories/{story_id}/attachments/{media_id}` | `advocate` and above, for their own story | 200; 403 a story written by someone else; 404 story not in this legacy or another author's draft; 422 bad range, 50 attachments already, unconfirmed or not the caller's media |
| `detachMedia` | `DELETE /stories/{story_id}/attachments/{media_id}` | `advocate` and above, for their own story | 204; 403 a story written by someone else; 404 no such story or attachment; 422 |
| `getStoryAudience` | `GET /stories/{story_id}/audience` | The story's author only | 200; 403 not the author; 404 story not in this legacy or another author's draft; 422 a `legacy_ids` preview the caller is not a member of |

All seven answer 401 without a session. A 403 for a non-member or a role below `advocate` comes from the shared access check, as on the other routes.

The media item itself stays where it was when it is detached: it is not deleted, and it stays in any gallery and with its owner.

### Previewing a story's audience

`getStoryAudience` tells the author who could read a story and its files, from the current grants. Without parameters it describes the story as it stands. Two optional query parameters preview a change before it is made:

- `visibility`: `public`, `private` or `personal`, the visibility to preview.
- `legacy_ids`: repeatable; the legacies to preview sharing with, replacing the story's own. Each must be a legacy the caller belongs to, otherwise the answer is 422.

The response (`WorldStoryAudience`) has these fields:

- `only_you`: true when nobody but the author can read the story or its files through it, in the previewed state.
- `audiences`: each legacy whose members could read the story, with `legacy_id`, `legacy_name`, `member_count` and `via`. `via` is `story_legacy` when the story is shared with that legacy, or `link` when an active legacy link grants it; a `link` entry also carries `via_legacy_id`, the story's legacy whose link grants access.
- `files`: each whole file the story opens to its audience, with `media_id`, `filename`, `content_type`, `role`, `in_gallery` and `gallery_audiences` (the legacies whose gallery already holds the file).
- `derived_text`: text made from a file such as a transcript. It is always empty for now; a later change fills it.
- `audience_version`: a digest of the effective audience.

A captured story (one with an attachment in the `source` role) can never be made public: the server refuses public visibility with 422. When sharing a captured story, send the `audience_version` from a preview back as the optional `confirmed_audience` token on the story update and Evolve accept routes. If the effective audience differs from the one confirmed, the server answers 409 `audience_changed` with a refreshed preview instead of saving.

### Upload, confirm and attach

Upload is three steps. The file goes straight from the client to storage, not through core-api.

1. **Create the upload.** `createMediaUpload` records a pending item owned by the caller and returns where to send the file. The legacy is recorded as the upload's origin, and only that legacy can confirm it.
2. **PUT the file.** Send the bytes to `upload_url` with exactly the `upload_headers` returned. Send no session cookie or other credentials: the presigned URL is the authorization, and it stops working at `expires_at`.
3. **Confirm.** `confirmMediaUpload` checks that the stored file has the declared size and is within the maximum. A file that fails is removed and the request answers 400. A confirmed item is listed to its owner and can be attached. An unconfirmed item is visible only to its owner.

Then attach it to a story the caller wrote in this legacy with `attachMedia`. `role` is `source` or `illustration`. `position` is 0-based and defaults to the end of the story's list. `range` is either a span of milliseconds (`{"start_ms": 0, "end_ms": 12000}`) or one page (`{"page": 3}`). A story holds at most 50 attachments. Attaching the same item again updates its role, position or range.

A worked example, with the shapes from the contract. IDs and URLs are shortened.

Create the upload:

```http
POST /api/world/v1/legacies/{legacy_id}/media/uploads
Content-Type: application/json

{"filename": "kitchen.jpg", "content_type": "image/jpeg", "size_bytes": 2481930, "gallery": false}
```

```json
HTTP/1.1 201 Created

{
  "media_id": "3f2c9a1e-6b1d-4c1e-9f7a-2d5e8b0c4a11",
  "upload_url": "https://<bucket>.s3.<region>.amazonaws.com/...signed...",
  "upload_headers": {"Content-Type": "image/jpeg"},
  "expires_at": "2026-12-05T18:30:00Z"
}
```

PUT the file. The headers are the ones returned, and the request carries no credentials:

```javascript
await fetch(upload.upload_url, {
  method: "PUT",
  headers: upload.upload_headers,
  body: file,
  credentials: "omit",
});
```

Confirm it:

```http
POST /api/world/v1/legacies/{legacy_id}/media/3f2c9a1e-6b1d-4c1e-9f7a-2d5e8b0c4a11/confirm
```

```json
HTTP/1.1 200 OK

{
  "id": "3f2c9a1e-6b1d-4c1e-9f7a-2d5e8b0c4a11",
  "owner_id": "7d0e...",
  "content_type": "image/jpeg",
  "filename": "kitchen.jpg",
  "size_bytes": 2481930,
  "caption": null,
  "date_taken": null,
  "location": null,
  "era": null,
  "in_gallery": false,
  "content_path": "/api/world/v1/legacies/{legacy_id}/media/3f2c9a1e-6b1d-4c1e-9f7a-2d5e8b0c4a11/content",
  "created_at": "2026-12-05T18:00:00Z"
}
```

Attach it to the caller's story:

```http
PUT /api/world/v1/legacies/{legacy_id}/stories/{story_id}/attachments/3f2c9a1e-6b1d-4c1e-9f7a-2d5e8b0c4a11
Content-Type: application/json

{"role": "illustration"}
```

```json
HTTP/1.1 200 OK

{"media_id": "3f2c9a1e-6b1d-4c1e-9f7a-2d5e8b0c4a11", "role": "illustration", "position": 0, "range": null}
```

List the story's attachments. Each item carries its `media` with `content_path`:

```json
{
  "attachments": [
    {
      "media": {"id": "3f2c9a1e-...", "content_path": "/api/world/v1/legacies/{legacy_id}/media/3f2c9a1e-.../content", "...": "as WorldMedia above"},
      "role": "illustration",
      "position": 0,
      "range": null
    }
  ]
}
```

### Who can read media

A confirmed media item is readable by a signed-in user who is its owner, or a non-pending member of a legacy whose gallery holds it, or a user who may read a story the owner attached it to (drafts included, so an author-only draft shows its photos only to its author). No other relationship grants read access. Attaching never adds a photo to a gallery, so a photo attached only to a `personal` story is visible to no one else. An unconfirmed item is visible only to its owner. An item the caller may not read answers 404, not 403, so its existence is not disclosed. The same decision applies to the content route, the story attachment list, the snapshot and the event stream. Read access does not allow changing a photo's caption, date, place, era, tags or people; that stays with the owner and the gallery's members. Only the owner can delete it.

### Content addresses

`content_path` on a `WorldMedia` is the stable address of the file. It is a path, never a signed URL, so an unchanged item looks the same in every snapshot and its entity tag does not change. To show the file, request `getMediaContent` at that path and follow the redirect:

- The answer is `307` with a `Location` header holding a signed address that is valid for at most five minutes. Follow it at once and do not keep it.
- Every request is authorized again, including each range request for a video. Withdrawing the caller's last grant denies the next request immediately, even when an old signed address has not yet expired.
- The response carries `Cache-Control: private, no-store`. Do not cache the redirect, and do not share it.

### Snapshot and sync

Attachments appear on the story summaries in the [snapshot](#the-snapshot): each story's `attachments` lists `{media_id, role, position, range}` for the media the caller can read. The media itself is in the snapshot's `media` collection, with `in_gallery` telling a client whether it is also in the gallery. A media item's owner is in `users`. A story's attachments never name a media item the caller cannot read, and a media item never appears in the response unless some visible story or the gallery names it.

### Change kinds

Gallery writes note these changes for each gallery legacy the item is in. Each has `ref_type` `media`:

| Kind | Noted when |
|---|---|
| `media.created` | An item is confirmed into a gallery |
| `media.updated` | A gallery item's caption, date, place, era, tags or people change, or the item joins a legacy's gallery |
| `media.removed` | A gallery item is deleted |

`attachMedia` and `detachMedia` note `story.updated` for the story in each of its legacies, and nothing for the media item. The story's summary carries the new attachments, and the media that left the view drops out of `present`. Noting a media change as well would resend an unchanged gallery photo to members who cannot see the story.

### Capturing recordings

A contributor can record in a browser or choose an existing audio file. The following experimental operations use the same legacy prefix and session as page captures.

1. Read `getRecordingConsent` at `GET /recording-consent` before requesting microphone access. Display the current choices and limits. A member must choose `knows` or `deceased`. Store local audio only after confirmation. Upload only when the member keeps it.
2. Call `createMediaUpload` with the filename, MIME type, exact byte count, `gallery: false` and `consent: {"basis":"knows","version":1}` using the returned version and selected basis. Missing or outdated confirmation returns 422. Recording uploads always return `mode: "parts"`, `media_id`, `part_size`, `part_count` and `expires_at`.
3. Ask `signUploadParts` for up to 20 one-based numbers in `part_numbers`. PUT each slice to the returned address, keeping the response ETag including its quotes. Same-origin local uploads require the session cookie. Never forward credentials to external storage.
4. After an interruption, use `getUploadProgress` and compare each received part's number and size with the original file. Send only missing or incomplete parts. Obtain new URLs as needed. Use `abortUpload` to discard the parts and pending item. Operations on somebody else's upload return 404.
5. Send `completeUpload` the ordered `parts` array of `{number, etag}`. The server checks the assembled size, format, audio and video stream counts and measured duration. A rejected object is removed. The response includes `duration_ms`.
6. Call `createCapture` with `{"kind":"recording","media_id":"<id>"}`. Optionally supply a teller or an open `question_id`. The recording confirmation covers the recorded teller. The server records the answer when it creates the draft if the question is still open.
7. Poll `getCapture` until ready. Open `story_id` and use `listDerivedTexts` on the source to read the `transcript`. Each segment has `start_ms`, `end_ms`, text and an optional speaker label. Editing the story preserves the transcript.

When transcription is unavailable or fails, the author still receives a private draft with the recording attached. Display the returned transcript reason. Offer `retryCapture` when `can_retry` is true. A retry fills the same draft only if the author has left its body empty or kept just the question quote.

## Events

The media kinds become events on `GET /events` (see [Events](#events)):

| Event | `data` | Sent when |
|---|---|---|
| `media.created`, `media.updated` | `{"ref": {"type": "media", "id": ...}}` | A media item the member can read was added to or changed in the gallery |
| `media.removed` | `{"ref": {"type": "media", "id": ...}}` | Only when the member already held the item before it was removed. Otherwise a `sync`, or nothing |

A story attach or detach sends `story.updated` for a story the member can read, as for any story change. Treat these as "sync now", as for every event.

## Captures and background jobs

A capture turns photographed pages of writing into an author-only draft story. The member uploads each page with the operations in [Upload, confirm and attach](#upload-confirm-and-attach), makes a capture from them, and the server reads the pages and makes the draft. A client polls the capture until it is ready.

!!! warning "Experimental"
    All six operations below are marked `x-experimental` in the contract and can change until it is declared stable. They are in the `world-captures` tag.

### Operations

All of them are under `/api/world/v1/legacies/{legacy_id}` and need a session cookie and legacy membership. The writes need role `advocate` or above.

| operationId | Method and path (after `/api/world/v1/legacies/{legacy_id}`) | Purpose |
|---|---|---|
| `createCapture` | `POST /captures` | Make a capture from one to ten page images; answers 202 with the capture, `pending` |
| `getCapture` | `GET /captures/{capture_id}` | Read one of the caller's captures |
| `listCaptures` | `GET /captures` | The caller's captures, newest first, at most 20. `?open=true` leaves out those that are `ready` |
| `draftCapture` | `POST /captures/{capture_id}/draft` | Write it myself: make the draft from the pages with an empty body |
| `retryCapture` | `POST /captures/{capture_id}/retry` | Read a failed capture again |
| `listDerivedTexts` | `GET /media/{media_id}/derived-texts` | The machine-made texts of one media item |

`listCaptures` returns `{"captures": [...]}`. The other operations return a `WorldCapture`. A capture has these fields: `id`, `kind` (always `page`), `status`, `waiting_reason`, `pages` (each `{media_id, position}`, in reading order), `story_id`, `question_id`, `can_write_myself`, `can_retry`, `created_at` and `updated_at`. It carries no error text.

`createCapture` takes a `WorldCaptureCreate`:

```json
{"kind": "page", "media_ids": ["3f2c9a1e-6b1d-4c1e-9f7a-2d5e8b0c4a11", "8b41d0c2-..."]}
```

### States

`status` moves as the reading job does. `waiting_reason` is set only while `waiting`.

| `status` | What it means for a client |
|---|---|
| `pending` | Queued. No worker has picked it up yet. Keep polling |
| `working` | A worker is reading the pages. Keep polling |
| `waiting` | Reading is not available right now (`waiting_reason` is `no_provider`). The pages are kept, and the capture resumes on its own when reading is back. Show that it is waiting, and offer "write it myself" when `can_write_myself` is true |
| `ready` | The draft exists. Read `story_id`. Stop polling |
| `failed` | Reading gave up. Nothing moves until the member acts. Offer retry when `can_retry` is true, and "write it myself" when `can_write_myself` is true |

### Polling

- Poll `getCapture` about every 3 seconds until `status` is `ready`, then read `story_id`.
- Pause while the tab is hidden, and read again when it is visible.
- Do not poll a `failed` capture. It changes only when the member retries it or writes it by hand.
- A 403 or 404 is final. Stop.

The web app does this with a 3-second interval that is paused in a background tab (`CAPTURE_POLL_MS` in `apps/web/src/features/capture/hooks/useCaptures.ts`).

### Write it myself and retry

- **`draftCapture`** works only on a `waiting` or `failed` capture (`can_write_myself`). It stops the reading and makes an author-only draft with the pages attached as its source. The body is empty, or holds only the question's quote. The capture becomes `ready` with `story_id`. Any other status answers 409 and changes nothing.
- **`retryCapture`** works only on a `failed` capture (`can_retry`). It starts a fresh reading with fresh attempts, and the capture becomes `pending`. Text already read is kept, so only the unread pages are read again. Any other status answers 409 and changes nothing. It counts against the capture rate limit.

### Derived text

`listDerivedTexts` returns every text a machine made from one media item, oldest first. A `WorldDerivedText` has `id`, `kind`, `text`, `language` (when known), `segments`, `model`, `requested_by_user_id` and `created_at`. The kinds are `transcription` (a written page), `transcript` (audio) and `description` (a photo). `segments` holds timed audio segments and is null otherwise. An item with no derived text answers an empty list.

- **Who can read it.** Whoever can read the media item under `can_read_media`, which is the same rule as [Who can read media](#who-can-read-media). Anyone else gets 404, as for a media item that does not exist.
- **Never a knowledge source.** Gathering, AI retrieval and AI conversation never read derived text. It reaches knowledge only through a story a member writes or keeps from it.
- The response carries `Cache-Control: private, no-store`.

### Page limits and rules

- A capture has one to ten pages, in the order given. Each page may appear once.
- Each page must be a confirmed JPEG, PNG or WebP image that the caller uploaded to this legacy, still private: not in a gallery and not in anyone's story. Upload pages with `createMediaUpload` and `gallery: false`.
- `question_id`, when sent, must be one of the caller's open questions. The draft then begins with it as a quote.
- A page that fails any rule, or a question that is not open, answers 422. Nothing is created.
- A member may make 20 captures an hour and 60 a day. `createCapture` and `retryCapture` share this limit. Over it, the answer is 429 with `Retry-After` in seconds, and nothing is created. The limit is checked before anything is written.

### Privacy and the change log

- A capture belongs to its member. `getCapture`, `draftCapture` and `retryCapture` answer 404 for another member's capture, as for one that does not exist. `listCaptures` lists only the caller's own.
- A capture is in no member's view, so none of its operations notes a World change. The draft it makes is an ordinary author-only story.

## Photos

A photo a member uploads to a legacy is read and cleaned before anyone else can see it. This section covers what that means for a client: the hold-back, the suggestions the file offers its uploader, the operations that change a photo's details, automatic descriptions, photos on stories and questions, and the two places where other writes bring photos in (recording captures and inline story images).

!!! warning "Experimental"
    The photo operations below are marked `x-experimental` in the contract and can change until it is declared stable.

### Preparation and hold-back

Confirming a new image does not release it. The `photo.details` job reads the file, then:

- takes the date the file records and its GPS position, and turns the position into a town-level place. Coordinates are never stored.
- removes the GPS position, camera owner, body serial number and location XMP by editing the file's segments in place. The pixels are not re-encoded and stay byte-identical.
- sets `prepared_at` on the item, which releases it to others.

Until `prepared_at` is set, a new image is visible only to its uploader. The uploader sees it in their own snapshot with `preparing: true` on the `WorldMedia`. Other members do not see it in the snapshot, `media`, a content request or the event stream.

`media.created` is noted by the job at release, for each legacy whose view carries the item, and not when the upload is confirmed. A client that treats `media.created` as "sync now" therefore hears about a photo only when others can see it. Recordings are not held back: they are prepared at confirm and do not go through the job. Photos that were already in the system before the release were released by a data migration and are not held back.

When preparation fails, the photo stays with its uploader and is never released with its location:

- A file that cannot be read or cleaned safely fails the job at once.
- A storage error is retried with the worker's backoff, up to five attempts.

`getMedia` then answers `preparation_failed: true` for the uploader. `retryMediaPreparation` runs preparation again.

| operationId | Method and path (after `/api/world/v1/legacies/{legacy_id}`) | Who may call | Status codes |
|---|---|---|---|
| `retryMediaPreparation` | `POST /media/{media_id}/preparation` | The uploader, and only when preparation failed | 200; 403 a reader who is not the uploader; 404 not readable in this legacy; 409 not in the failed state (already prepared, still being prepared, or not confirmed); 422 |

### Suggestions

The file can offer its uploader two suggestions: the date it records (`taken_on`, `YYYY-MM-DD`) and a town-level place. They are shown to the uploader alone, and only until they are used or dismissed. `getMedia` returns them as `suggestions: {taken_on?, place?}`. For anyone else the field is absent, and the snapshot never carries it.

To use a suggestion, send its value as `date_taken` or `location` and name it in `dismiss` in the same `updateMediaDetails` call. To dismiss one without using it, send only `dismiss`. A dismissed suggestion is gone for good: the job reads a file once, so a later run never refills it.

### `getMedia` and `updateMediaDetails`

| operationId | Method and path (after `/api/world/v1/legacies/{legacy_id}`) | Who may call | Status codes |
|---|---|---|---|
| `getMedia` | `GET /media/{media_id}` | Anyone who may read the item in this legacy | 200; 401; 403; 404 not readable in this legacy, including another member's photo that is not yet prepared; 422 |
| `updateMediaDetails` | `PATCH /media/{media_id}/details` | The uploader, and non-pending members of a legacy whose gallery holds the item. `dismiss` is the uploader only | 200; 403 a reader who may not change it, or `dismiss` by someone else; 404; 422 |

`getMedia` is the only single-item read; use the snapshot for lists. Besides the owner-only fields above, it returns `description_status` for every caller, and `can_describe` and `can_remove_description` for the caller themselves (see [Descriptions](#descriptions)).

`updateMediaDetails` takes `caption`, `date_taken` and `location`, each of which may be `null` to clear it, and `dismiss` (`taken_on` or `place`). Only the fields sent change. A change notes `media.updated` for each gallery legacy the item is in.

### Descriptions

A photo can have one automatic description: a short plain-text account of what the image shows, written from the image alone by a Haiku model (`claude-haiku-5-5` by default). It is labelled as written by a machine, and the UI shows it under "Described automatically". It never replaces the caption, and no other model reads it.

| operationId | Method and path (after `/api/world/v1/legacies/{legacy_id}`) | Who may call | Status codes |
|---|---|---|---|
| `requestMediaDescription` | `POST /media/{media_id}/description` | The photo's owner, and `advocate` and above in this legacy or in a legacy whose gallery holds the photo | 202 with `description_status`; 403 an `admirer`; 404; 409 not a prepared photo (still being prepared, a recording or a captured page); 422; 429 over the limit, with `Retry-After` |
| `removeMediaDescription` | `DELETE /media/{media_id}/description` | The member who asked for the description, and the photo's owner | 204; 403 any other reader; 404 not readable, or no description; 422 |

- **Asking.** A request answers 202 with `description_status`. It is `queued` when this request started the work. When a description already exists (`ready`) or is on its way (`queued`, `waiting`), the answer is the current state, nothing is queued twice and the request does not count against the limit. A `failed` description can be asked again. The limit is 30 requests an hour per member.
- **States.** `description_status` is `none`, `queued`, `waiting`, `ready` or `failed`, and is the same for everyone who can read the photo. `waiting` means no image-capable provider is available yet. The job waits rather than failing, and it resumes on its own. The photo itself is unaffected.
- **Reading.** A `ready` description is read with `listDerivedTexts`, as a `description` item (see [Derived text](#derived-text)). Its `model` and `requested_by_user_id` say how it was made. The text is plain text: show it as such, and use it as the image's alternative text, falling back to the caption and then to "Photo".
- **Removing.** `removeMediaDescription` deletes the description. After that a contributor may ask for a new one.
- **Change log.** Descriptions are not in the snapshot, so asking or removing notes no World change.

### Another member's photo on a story

An author who is `advocate` or above may attach a prepared photo that another member placed in a gallery of one of the story's legacies, as an `illustration` only. The attach rule in [Upload, confirm and attach](#upload-confirm-and-attach) has this extra case, and the rules for the photo do not change:

- **It grants nothing.** The reader of the story can open the photo only if they could already read it through a gallery. A reader who cannot is not told the photo exists. The author's attachment does not make the photo public, and a photo attached only to a `personal` story is still visible to no one else.
- **The audience preview says so.** In `getStoryAudience`, a file the author does not own has `owned_by_other: true`, and its `gallery_audiences` lists the only legacies whose members can see it on the story. The web preview uses this to say that only those members can see the photo.
- **The owner keeps control.** The photo's owner may detach it from any story they can read, with `detachMedia`. The author may too. Deleting the photo removes every attachment of it.
- **Errors.** Attaching another member's photo in any role other than `illustration` is a 422. So is a photo that is in none of the story's galleries, which answers the same as one that does not exist.

### Photo questions

The house lens has one photo rule, `photo_untold`. It asks about a gallery photo that no visible story tells: one question per such photo, for any contributor who can see the photo, whoever uploaded it. Only prepared images that are not still being prepared count. Newer photos come first.

- **The question** names no entity. Its `gap.media_id` is the photo, and the snapshot's `media` collection resolves it. The question text is in the question catalog and is reviewed as copy.
- **Answer types.** A photo question offers `story` and `recording`, and not `conversation`, since the biographer cannot see the photo. Other questions are unchanged.
- **Writing.** A `story` answer opens the new-story page with the photo as a pending illustration, marked "Not attached yet". The story is created, the photo is attached with `attachMedia` as an `illustration`, and then the answer is recorded. A photo that fails to attach leaves the draft in place and shows "Try again" on that photo.
- **Saying it out loud.** A `recording` answer shows the photo above the question, and the recording capture is made with `illustrations` (below), so the photo is attached to the draft.

### Recording captures with photos

`createCapture` with `kind: "recording"` takes `illustrations`: up to ten media ids, in order, for the draft. Each must pass the attach rule above for the caller in the capture's legacy. A failure answers 422 before anything is stored. When the draft is made, each photo is attached after the recording's source, in order. A photo that no longer passes is skipped and logged, and the capture still succeeds. The draft stays author-only; the photos' own access rules still apply to everyone else. Page captures take no `illustrations`.

### Inline images become attachments

A photo used only inside a story body would otherwise have no attachment, so readers could not open it unless they were gallery members. When a story is saved, the server reads the body's image links to content (both the `/api/media/{id}/content` form and the storage form) and adds an `illustration` attachment for each inline image the author may attach under the rule above. It runs in the same transaction as the save, with no model call.

- **Add only.** Removing an image from the body does not detach it, so an edit cannot quietly change what readers can open.
- **Skipped, not failed.** An image that fails the rule, or that would take the story past 50 attachments, is skipped and counted in the log. The save still succeeds.
- **Backfill.** A one-shot job, `story.inline_backfill`, applied the same rule to existing stories in batches. Running it again adds nothing.

No client call is needed. A story's inline images appear in its `attachments` like any other.

## People and tellers

A story can name who told it. The teller is a person record: the legacy's subject, a member of the legacy, or a person without an account. Naming a teller changes only the story's byline. It grants no access: a member named as teller has exactly the access their membership already gives, and a person without an account gains none.

### `teller_person_id` on stories

Each `WorldStory` carries `teller_person_id`, the identifier of the person who told it. It resolves in the snapshot's `people` collection. When it is null, the author told the story. Clients show "Told by {teller} · added by {author}" when it is set, and the author alone otherwise.

Setting, changing or clearing a teller is written through `/api/stories` (a `teller` field on story create and update), not through the World API. The World API only reads it.

### The `people` collection

The snapshot's `people` holds the tellers of the returned stories and no one else, sorted by name then id. A teller named only on a story the caller cannot read is never in `people`, in a snapshot or in a delta, so its existence is not disclosed. Each `WorldPerson` has:

| Field | Contents |
|---|---|
| `id` | The person record's identifier |
| `name` | The display name (see below) |
| `kind` | `subject`, `member` or `person` |
| `user_id` | The linked account, for a `member` (or a subject who has one). Resolves in `users` |

`kind` is `subject` for the legacy's subject, `member` for a person linked to an account, and `person` for a person without one. Names are resolved in one place:

- `subject`: the legacy's name.
- `member`: the linked user's current name.
- `person`: the name recorded on the person record.

A delta carries `people` in `present` too, so a client drops a teller that is no longer visible, as for every other collection (see [Syncing](#syncing)).

### `listPeople`

`GET /api/world/v1/legacies/{legacy_id}/people` (`operationId` `listPeople`, tags `world-people` and `experimental`) returns the people the caller may name as a story's teller:

```json
{
  "people": [
    {"kind": "subject", "person_id": "…", "user_id": null, "name": "Eleanor Grant"},
    {"kind": "member", "person_id": "…", "user_id": "…", "name": "Sam Ortiz"},
    {"kind": "person", "person_id": "…", "name": "Rose Walsh"}
  ]
}
```

- Each entry has `kind` and `name`. `person_id` is always set for `subject` and `person`, and set for a `member` once they have a record. `user_id` is always set for a `member`, and set for a `subject` who has an account.
- The list is the same set the teller choice is validated against. It contains the legacy's subject, its non-pending members, and the people without accounts the caller can see in the legacy.
- Sorted by name, case-insensitive, then identifier.
- Only members who may add stories (`advocate` and above) receive entries. Admirers and other members below `advocate` get `{"people": []}`.
- A non-member gets `403`, as for every World route.
- It is a read. It writes nothing and notes no change. The response carries `Cache-Control: private, no-cache`.

### The `person` change kind

People changes use the change log with `ref_type` `person` and `ref_id` set to the person record. `person.updated` is not a typed event, so it reaches clients as a `sync` ("sync now"), as any change outside the typed events does. A teller change arrives as the story's `story.updated`, like any other story change.

| Kind | Noted when |
|---|---|
| `story.updated` | A story's teller is set, changed or cleared. Noted as a story fan-out, so every legacy the story belongs to hears of it |
| `person.updated` | A named person's display name changes |

A member's own rename is noted through the `users` path as `user.updated`, as before. Because a teller's name is resolved when the snapshot is computed, a rename reaches every story that names that person.

## Events

`GET /events` answers `text/event-stream`. It tells a member that their view of the legacy changed. It is meant to wake a client, not to carry the data.

| Event | `data` | Sent when |
|---|---|---|
| `story.created`, `story.updated` | `{"ref": {"type": "story", "id": ...}}` | A story the member can read appeared or changed |
| `claim.proposed`, `claim.confirmed`, `claim.disputed` | `{"ref": {"type": "claim", "id": ...}}` | A claim the member can see appeared or changed status |
| `media.created`, `media.updated`, `media.removed` | `{"ref": {"type": "media", "id": ...}}` | A photo the member can read appeared in the legacy's gallery, changed, or left their view |
| `state.updated` | `{"ref": {"type": "state", "app": ..., "scope": ..., "key": ...}}` | An app-state document the member can read was written or removed |
| `sync` | `{}` | The view changed in a way no visible reference describes: something left it, the member's role or membership changed, only a claim detail changed, or there were more than 20 typed events |

Every event has an `id`, which is a cursor. EventSource remembers the last one and sends it as `Last-Event-ID` when it reconnects.

**Treat every event as "sync now".** The simplest correct client ignores the event name and `ref` and calls `GET /world?since=...` with `If-None-Match`. Events can be coalesced into one `sync`, and a reconnect can arrive as a single `sync`, so a client that tries to patch itself from `ref` will miss cases. The conditional sync is cheap: it is a 304 when nothing visible changed.

### What the server does

- Each subscriber's view is evaluated separately. After a wake-up the server compares the member's view digest with the last one it evaluated. If it is unchanged, nothing is sent: a change the member cannot see, such as another member's `personal` story, produces no event.
- `state.updated` is the exception to the digest check, since app state is outside the snapshot. Shared documents are announced to every member; a private document only to its owner.
- A single process runs one watcher that reads `world_heads` for the subscribed legacies every 2 seconds while at least one stream is open. It starts with the first stream and stops with the last. No database session is held by an open stream between wake-ups.
- The server sends `retry: 3000`, then a `: keepalive` comment every 25 seconds, and ends the stream after 10 minutes with a `: reconnect` comment. Membership is re-checked at every wake-up, and the stream is closed for a member who was removed. A closed connection is noticed at the next heartbeat and frees its slot.
- Limits: 4 streams per user and 200 per process. Past either, the request answers `429` with `Retry-After: 30`.
- `WORLD_EVENTS_ENABLED=false` makes the endpoint answer `503`. Tunables: `WORLD_EVENTS_POLL_INTERVAL_SECONDS` (2), `WORLD_EVENTS_HEARTBEAT_SECONDS` (25), `WORLD_EVENTS_LIFETIME_SECONDS` (600), `WORLD_EVENTS_MAX_STREAMS_PER_USER` (4), `WORLD_EVENTS_MAX_STREAMS_PER_PROCESS` (200).
- Order of refusals: 401, 403, 503, 429. A non-member never learns whether streams are switched on.
- The code default for `WORLD_EVENTS_ENABLED` is `true`. `infra/config/runtime-env/staging.yaml` and `prod.yaml` set it to `"false"` until it is enabled there.

`include=disputed` on the stream makes it follow the view of a snapshot requested with `include=disputed` (honored for `advocate` and above). Use the same value on both.

### Reconnecting

- `EventSource` reconnects by itself after a dropped connection or the 10-minute end, after the `retry` delay, with `Last-Event-ID`. The server uses the id to compare the member's view with the one at that cursor, and sends a typed event, a `sync`, or nothing.
- `EventSource` cannot read the status of a failed response. On an error, sync once. If the browser has given up (`readyState` is `CLOSED`), the SDK sends one probe request to read the status: 401 or 403 stops the subscription for good, anything else falls back to syncing when the tab regains focus.
- A new `EventSource` cannot set `Last-Event-ID`, and the server reads only the header. Whenever you open a stream yourself, sync first or right after.
- On 429 and 503, do not retry on a timer. Sync when the tab regains focus and try the stream again at most every few minutes (the SDK uses 5).
- Close the stream while the tab is hidden. Over HTTP/1.1 a browser allows six connections per origin.

## App state

An app keeps JSON documents per legacy. The server never interprets a value, never writes into the knowledge tables (no foreign key runs between `app_state` and `kg_*` in either direction), and never uses a document's contents for access decisions.

- **Apps** must be registered in `app_registrations`. The table is seeded with `web`; there is no endpoint for registering an app, so a new one is added by a migration. An unregistered `app_id` answers 404. Until tokens exist the app id is a namespace, not a security boundary; the boundary is the member.
- **Scopes.** `shared` documents are readable by every member and writable by `advocate` and above. `me` documents are private: only their owner reads or writes them, in any role.
- **Keys** match `^[A-Za-z0-9][A-Za-z0-9._:-]*$`, up to 200 characters. `app_id` is 1 to 64 characters.
- **Limits.** A value is at most 64 KiB serialized as compact JSON. An app holds at most 100 documents per legacy and owner (the shared scope counts as one owner).
- **Body.** `PUT` takes `{"value": <any JSON>}` and returns `{scope, key, version, updated_at}`. `GET` returns the same plus `value`. `listAppState` returns `{"items": [...]}` without values, for every shared document and the caller's own private ones.
- **Version.** A new document is version 1 and each write adds one. `GET` and `PUT` return the version as a strong `ETag`, for example `"3"`.

### Preconditions

| Request | Effect |
|---|---|
| `PUT` with `If-Match: "3"` | Replaces only if the stored version is 3. A different version, or no document at all, answers 412 |
| `PUT` with `If-None-Match: *` | Creates only. 412 if the key exists |
| `PUT` with neither | Creates or replaces, last write wins |
| `DELETE` | Unconditional. 404 if there is no such document |

`If-Match` accepts `"3"`, `W/"3"` or a bare `3`. Any other value of `If-None-Match`, or sending both headers, answers 400. Two writers who both read version 3 cannot both succeed: the replace is a compare-and-set, and the loser gets 412 and should re-read.

### Status codes

| Code | Meaning |
|---|---|
| 401 | No session |
| 403 | Not a member; or a role below `advocate` writing or deleting a shared document |
| 404 | App not registered; or no document under the key (`GET`, `DELETE`) |
| 409 | A new key when the owner already holds 100 documents for the app and legacy |
| 412 | `If-Match` does not match, `If-Match` on a missing document, or `If-None-Match: *` on an existing one |
| 413 | Serialized value over 64 KiB |
| 422 | Malformed key or `app_id`, bad UUID, or a body without `value` |

201 on create, 200 on replace, 204 on delete. 400 covers malformed precondition headers. The 401 response is not listed per operation in the contract document, because it comes from the shared access check.

### Export and deletion

The data export gains an `apps` section: the user's own documents in every legacy and the shared documents of legacies they created. A document is removed with its legacy or its owner's account. Deleting a legacy clears its app state explicitly, so it does not depend on the database enforcing the cascade.

Every write and delete notes a `state.updated` change, addressed to its owner for `me` documents.

## Adding a write path

The change log is what drives incremental sync and events. It is filled by explicit calls, not by triggers or ORM events, so every code path that changes what a member can see of a legacy has to note its change.

### The log

`world_heads` holds one counter per legacy. `world_changes` holds one row per noted change: `legacy_id`, `version`, `kind`, `ref_type`, `ref_id` or `ref_key`, `audience_user_id` and `occurred_at`. A row says what kind of thing changed and which one. It holds no content and no actor.

When a session commits, a hook on `before_commit` advances the head of each affected legacy by one, in legacy-id order, and inserts the noted rows with that version, inside the same transaction. A rolled-back change leaves no row, and readers never see version 6 before version 5. The log is not pruned; a cursor older than the oldest row is answered with a full snapshot, so pruning can be added later.

### Calling `note_change`

```python
from app.services.world_changes import note_change

note_change(db, legacy_id, "claim.confirmed", "claim", ref_id=claim.id)
await db.commit()
```

Signature: `note_change(session, legacy_id, kind, ref_type, ref_id=None, ref_key=None, audience_user_id=None)`.

- Call it next to the write and before the commit. It only notes the change on the session; the commit hook records it. Noting the same change twice in one transaction records it once. It raises `ValueError` for an unknown `ref_type`.
- `ref_type` is one of `node`, `claim`, `story`, `user`, `legacy`, `member`, `state`, `media` or `person`. Use `ref_id` for rows with an id, and `ref_key` for references without one (an app-state document uses `"{app_id}:{scope}:{key}"`).
- `kind` names the change. Existing kinds are `story.created`, `story.updated`, `claim.proposed`, `claim.confirmed`, `claim.disputed`, `claim.updated`, `claim.removed`, `node.created`, `node.updated`, `node.removed`, `legacy.updated`, `user.updated`, `member.changed`, `state.updated`, `media.created`, `media.updated`, `media.removed` and `person.updated`. Only `story.created`, `story.updated`, `claim.proposed`, `claim.confirmed`, `claim.disputed` and the three `media.*` kinds become typed events. Any other kind that changes a member's view reaches clients as a `sync`, which is correct.
- Set `audience_user_id` only for a change that one member alone may ever see: their private app state, or their own membership (`note_member_changed` in `app/services/legacy.py` does the latter). A row with an audience is never sent to anyone else's stream or delta.
- Note a change for each legacy it affects. A story can belong to several legacies through `story_legacies`.

Two rules keep the log useful:

- A content-only autosave notes nothing. Story content is not in the snapshot, and autosave runs at typing frequency. Note changes at version boundaries, where reindexing already happens.
- When a story's visibility, status or legacy associations change, or it is deleted, the claims and entities it evidences can enter or leave members' views. Use the fan-out helper, which notes the story and then `claim.updated` and `node.updated` for everything the story evidences:

```python
from app.services.world_changes import note_story_fanout

await note_story_fanout(
    db, story.id, old_legacy_ids | new_legacy_ids, "story.updated"
)
```

Call `note_story_fanout` before the evidence rows are deleted, and pass every legacy the change touches, old and new. Evidence written in the same transaction is only found once it has been flushed.

### The test tripwire

`services/core-api/tests/world_tripwire.py` is a session listener, active in tests only. It fails a commit that touches a tracked model without a noted change for that legacy. Opt in per test:

```python
def test_confirm_notes_a_change(world_tripwire):
    world_tripwire.track(KgNode)   # reads instance.legacy_id
    world_tripwire.track(Story, lambda s: legacy_ids_of(s))
    ...
```

Fixtures such as `story_tripwire` and `knowledge_tripwire` in `tests/conftest.py` track the story and knowledge models. Use `paused()` to seed rows directly. Bulk statements (`update()`, `delete()`) never reach the ORM events and so are invisible to the tripwire; a path that uses them needs a direct test that asserts the noted change. The same goes for database cascades: `delete_user_account` notes the removals before it deletes.

!!! note
    A missed `note_change` does not corrupt anything. A full snapshot and its ETag never read the log, and the SDK falls back to a full fetch when `present` names an unknown item. What a miss costs is staleness: an open client does not hear about the change until its next focus or reconnect sync.

## The contract and the TypeScript client

### Regenerating

```bash
just world-openapi   # writes contracts/world-v1.openapi.json
just world-sdk       # writes apps/web/src/sdk/world/schema.d.ts
```

- `just world-openapi` runs `scripts/generate_world_openapi.py` under the core-api `uv` environment. It builds the OpenAPI document from the routes whose path starts with `/api/world/v1/` and from nothing else, so a new World route is picked up without editing the script. It refuses to write a document if an operation has no `operationId` or is not marked `x-experimental`. Output is deterministic (sorted keys).
- `just world-sdk` runs `npm run sdk:generate` in `apps/web`, which generates TypeScript types from the document with `openapi-typescript`. The runtime client is `openapi-fetch`.
- Give every new World route an explicit `operation_id` and `openapi_extra={"x-experimental": True}`, and keep the `/api/world/v1` prefix.
- Commit both generated files with the route change.

### What CI checks

The `world-contract` job in `.github/workflows/ci.yml` regenerates the document and the types, then fails when `contracts/` or `apps/web/src/sdk/world/schema.d.ts` differs from what is committed, or when there are untracked generated files. The error message names the command to run.

### The SDK

`apps/web/src/sdk/world/` holds the generated types and a small hand-written layer. Import from `index.ts` only.

| Module | Provides |
|---|---|
| `client.ts` | `createWorldClient`, `unwrap` (ETag, 304 as `notModified`, `WorldApiError`, `WorldConflictError` for 412) |
| `snapshotStore.ts` | `fetchWorld` (load or sync from the state you hold) and `applyWorldResponse` (merge a delta, with the full-fetch safety net) |
| `subscription.ts` | `subscribeWorldEvents`: `EventSource` while the tab is visible, sync on focus when the stream is refused |
| `appState.ts` | `createAppState`: read, write with `If-Match`, create with `If-None-Match: *`, overwrite, remove, list |
| `review.ts` | `reviewClaim` for the three review POSTs |
| `questions.ts` | `listQuestions`, `respondToQuestion` and `startQuestionConversation` |

Two rules are enforced by ESLint in `apps/web/.eslintrc.cjs`: only files under `src/sdk/world/` may name a `/api/world` path, and that directory imports nothing from the rest of the app, so it can move to `packages/sdk` later.

### The web consumer

People & Places (`apps/web/src/features/knowledge/`) is the first client. `useWorld` holds the snapshot as TanStack Query data under `['world', legacyId]` and calls `fetchWorld`, so every refetch is a conditional sync. `useWorldLive` subscribes to events and refetches on every event, and when the SDK asks for a sync. `heldMarks` keeps a claim's optimistic mark when a sync arrives while it is being saved. `useNewSince` keeps the private document `details.last-seen` (app `web`, scope `me`) that drives the "New" label.
