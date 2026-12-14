# Capture, Tellers and Circles: Platform Direction, Part Two

Dec 5, 2026 · @Joe Hewitt

**Status:** direction agreed with the owner on 2026-12-05. Nothing here is approved for implementation. Each phase becomes OpenSpec changes that carry their own open questions.

## Purpose

This document picks up where the [Platform Direction Brief](../2026-10-platform-direction/brief.md) and [ADR 0003](../../adr/0003-postgres-knowledge-store.md) leave off. The knowledge layer, the World API and the question engine have shipped. This says what comes next and why, in enough detail to plan each phase.

Like the brief, it states intent. Where it and the repo disagree, the repo is the fact. Every shape below is a draft to correct against the code.

## The direction

The web app is how people will use the engine for now. Other apps come later, on the same contract. So the next work makes the web app a better place to tell, keep and connect stories, and grows the engine underneath as it goes.

Today the engine takes in one thing: text typed by a signed-in member. Three phases change that, in this order:

1. **Capture.** A recording, an uploaded audio file, a photographed letter or a photo becomes a story draft, and the original is kept with the story.
2. **Connect and curate.** Stories about the same moment, place or person are shown together, by who told them. Members merge and correct what was gathered. Named groups of people ("circles") give a family or a group of friends their own view, inside one legacy and across several.
3. **Spend and keys.** AI use is metered per member, with an allowance, and members can bring their own key.

The Memory House and the second world move behind these three. The House's first version shows photos in frames and audio on a phonograph, and the world snapshot carries neither today. Capture is its prerequisite, and fuller legacies give it rooms worth walking through.

The owner's framing for the product is a storytelling platform with hints of scrapbooking and social networking. Capture and tellings serve the storytelling. Originals kept with their stories serve the scrapbook. Tellers, tellings and circles are the social part.

## Terms

| Term | Meaning |
| --- | --- |
| Source | An original that a story comes from or carries: a recording, a photographed page, a photo. Stored as media. |
| Derived text | Text a machine made from a source: a transcript of audio, a transcription of a written page, a description of a photo. |
| Attachment | The link between a story and a source, with a role (the story came from it, or it illustrates the story). |
| Author | The signed-in member who entered a story and controls it. Unchanged from today. |
| Teller | The person whose account or words a story is. Often the author. Sometimes a grandparent who was recorded, or the legacy's own subject in a letter they wrote. |
| Telling | One person's story of a moment that someone else has also told. |
| Circle | A named group of people that a legacy's subject belonged to: a family, a group of friends, a workplace. |

## Principles

These add to the brief's nine and continue its numbering.

10. **The story stays the unit of authorship, visibility and evidence.** Sources and derived text attach to stories. Knowledge is gathered from stories only, never straight from a transcript. ADR 0003 decision 7 therefore stands unchanged: a claim is visible only through a story the caller may read.
11. **New captures start private.** A newly uploaded source and its text are visible only to the uploader through draft review. Choosing a legacy gives the capture a home. Sharing a story or explicitly adding a file to a gallery grants an audience. If the owner uses the same file in several places, its audience includes everyone entitled to open it through any of those places.
12. **The original is kept and its text is faithful.** Derived text says only what the source says. The polished story never replaces the source or its text.
13. **The teller is not always the author.** The author holds the account and the edit rights. The teller is whose telling it is. Both are shown.
14. **Differing accounts stay side by side.** Two people remembering a year differently is content. It is never settled by a vote. Review marks are for what the system gathered wrongly.
15. **Grouping is not access.** A circle shows a viewer only what they could already read, legacy by legacy. It grants nothing until a later change says otherwise.
16. **Nothing is lost for lack of AI.** With no provider configured, or no allowance left, the source is still stored and the member can type the story. Derivation waits.
17. **People who never signed up are protected.** A record of a living person without an account is visible only where a member used it. There is no directory of such people. Whoever records someone confirms that person knows.
18. **Capture is part of the contract.** Uploading a source and following its progress work for a client that is not a browser, so a recorder app needs no private path.
19. **People can tell who will see what.** A draft says “Only you can see this.” Before sharing, name the audience, including linked legacies with access, and identify which files and transcripts readers can open. Show an existing gallery audience beside its photo. Phase 1 defers public publishing of new captures.
20. **People can take their contributions home and remove them.** The author or uploader can download a copy that works offline and take down their contributions. A person named or recorded by someone else can request correction, redaction or removal without opening an account.
21. **Access follows the viewer on every surface.** Apply the same grants to content, thumbnails, metadata, search, counts, World sync, questions and AI context. On a grant change, recompute what the viewer can see. Revocation denies fresh reads immediately. A media download URL already issued expires within five minutes of issuance.

## Current state of the repo

As of commit `ecfd640`.

| Area | What exists today | Gap for this direction |
| --- | --- | --- |
| Stories | One `author_id`, a user. Visibility `public`, `private` (members of an associated legacy) or `personal` (author only). `source_story_id` links a story that grew from a response back to the story it answered. | No teller. No way to add a telling except through a response. |
| Media | `models/media.py`: images only (`allowed_content_types` in `config/settings.py`), 10 MB cap, free-text `date_taken` and `location`. Linked to legacies, people and tags. | No audio. No link from a story to media except an inline image in the body. `ai_description` and `ai_insights` columns exist and nothing writes them. |
| Media access | `_check_media_access` in `services/media.py`: the owner, or any non-pending member of an associated legacy. | Broader than story access. See principle 11. |
| Knowledge | `kg_nodes` per legacy (person, place, event, object), matched by normalized name. `kg_claims` with evidence that must be a story. `merged_into_id` exists; no merge operation does. | No page per entity. No merge, rename or hand-added detail. |
| Review | Any standing "not right" mark sets a claim to `disputed`, which removes it from default listings and AI context. | Fits extraction errors. Does not fit two members who remember differently. |
| People | `persons` is the identity behind each legacy's subject (`legacies.person_id`) and can back a knowledge entity (`kg_nodes.person_id`). `services/person.py` finds match candidates by name and dates. | Users have no link to `persons`. Nothing represents a living person without an account. |
| Groups | `legacy_members` holds a role per member. `relationships` holds each member's own description of who the subject is to them. `legacy_link` joins two legacies about the same person, with read grants. | No named group inside a legacy. Nothing spans legacies about different people. |
| World API | Snapshot carries entities, claims, story summaries (`id`, `title`, `author_id`, `visibility`, `status`, `created_at`) and users. | No media, attachments or tellers. Every read is scoped to one legacy. |
| Questions | House lens, four rules, written phrasings, no model call. Answered by a story or a biographer conversation. | Cannot be answered out loud. No question starts from a photo. |
| AI | `providers/registry.py` picks one provider per instance from env. `adapters/bedrock.py` formats text-only messages for the Converse API. Limits cover request frequency and concurrency. `token_count` on AI messages is not always filled. | No image input. No transcription. No per-member spend record, allowance or key. |
| Background work | In-process `BackgroundTasks`, lost when a task is replaced on deploy. | No jobs table. ADR 0003 decision 9 names one. |
| Export | Media metadata for the member's own uploads. Binaries are not bundled. | When the recording is the heirloom, an export without it is not ownership. |
| Voice | An approved design from March 2026 in `docs/plans/` for realtime conversation on a separate WebSocket service. No code. | Predates the lean runtime. Not part of these phases. |

## The model

### People: one identity for subjects, tellers and circles

Tellers and circle members can be people with no account, and circles span legacies. Both need an identity that is not tied to one legacy or to having signed in. `persons` already plays that part for legacy subjects.

```
              user (has an account)
                    ┆  no link today
                    ▼
 legacy ───────▶  person  ◀─────── knowledge entity (per legacy)
 (its subject)     ▲   ▲
                   │   └────── circle (its people)       new
                   └────────── story (told by)           new
```

The lean is to make `persons` the one identity behind all four, and to give a user a person record when they first need one. That covers the case the "11:30 club" raises: a friend who is a member today and is memorialized later is the same person throughout.

### Capture

```
 capture                 derive                  author                  know
┌─────────────┐      ┌────────────────┐      ┌────────────────┐     ┌─────────────────┐
│ recording   │─────▶│ transcript     │─────▶│ story draft    │────▶│ people, places, │
│ audio file  │─────▶│ transcript     │      │ teller preset, │     │ events, things  │
│ written page│─────▶│ transcription  │─────▶│ source attached│     │ (gathered from  │
│ photo       │─────▶│ description    │      │ member reviews │     │  the story)     │
└─────────────┘      └────────────────┘      └────────────────┘     └─────────────────┘
  media, new kinds     new: jobs table,        existing editor        existing
                       derived text, adapters  + attachments
```

- **One pipeline.** A recording made in the browser, an audio file uploaded from elsewhere and a photographed page all enter the same way: upload the source, queue a job, store the derived text, open a draft. Transcription does not need to be live.
- **Attachments.** A story gains a list of attached media, each with a role. The link should be able to carry a range (seconds of audio, or one page of several) so that one long recording can later back several stories. The first version need not fill it.
- **Sharing a passage.** A playback range points into the full recording. In Phase 1, say “Readers can open the full recording and transcript” when both are available. Offer excerpt-only sharing once storage, downloads and derived text can all serve just the selected passage.
- **Derived text is its own record.** It is kept beside the source with its kind, language, the model that produced it and, for audio, timed segments with speaker labels when the provider gives them. It is visible to whoever can see the source.
- **The draft.** It opens as the derived text, lightly tidied and in the teller's words, as an author-only draft. The member reviews it before anyone else sees it. Shaping it further is what the existing Evolve workspace is for.
- **Jobs.** A jobs table in PostgreSQL, claimed with row locks, worked by a loop inside core-api. A job survives a deploy and retries safely. This is the first real use of ADR 0003 decision 9.
- **Adapters.** Reading a page can use the model path already in place once it accepts image input. Transcribing audio is a new adapter whose default is "none", with a hosted choice and a self-hosted one. Provider limits differ, so the adapter owns splitting long files.
- **Uploads.** Audio needs a much higher size cap than 10 MB and an upload that can resume.
- **Photos.** Selecting many at once, and reading the date and place a photo already carries, turn photos into the start of events and places. On the web, Apple Photos is the device's own picker. Google allows access only through its picker flow, where the user chooses the photos to hand over.
- **Questions.** A question can be answered out loud. A photo with no story becomes a question of its own.

### Told by

A story carries an optional teller. When it is empty, the author is the teller.

- The teller is a person: a member, someone without an account, or the legacy's own subject. A letter the subject wrote is a story told by them.
- Wherever the author is shown, the teller is shown: "Told by Rose Walsh · added by Joe Hewitt".
- Stories can be listed and filtered by teller. Circles group tellers.
- The author's rights do not change. Naming a teller grants that person nothing.
- A teller who is a member is told when they are named and can remove their name.
- Someone without an account can reach a privacy contact from the public site. Verify the requester's relationship to the material privately. For a group interview, review the affected passage and the other speakers' contributions, then explain the outcome. Removing a byline, redacting a transcript and withdrawing a recording are distinct outcomes.

### Tellings

"Add your telling" on a story starts a new story linked to it. The lean is to reuse `stories.source_story_id`, which already records that a story grew from a response to another. Tellings of a telling point at the first story, so a moment has one anchor and a flat list.

A reader sees the tellings of a moment together, each under its teller's name. A summary of where they agree and differ may follow later on the lower-cost model tier. It describes the differences and never picks one.

### Places, events and curation

Each person, place, event and keepsake gets a page listing the stories that mention it, grouped by teller. Within one legacy the data is already there: every claim lists its evidence stories.

Members who can review also get the tools to tidy what was gathered:

- **Merge** two entries that are the same ("Grandma Rose" and "Rose"), using the redirect already on `kg_nodes`.
- **Rename** an entry.
- **Add a detail by hand.** This is the deferred `member-claims` work. A claim with no evidence story is invisible under ADR 0003 decision 7, so the change must say what stands as evidence for a detail typed by a member.
- **"According to".** Where two claims give different values for the same fact, show both with the tellers of their stories. `claim_key` already hashes the object value, so both can exist.

### Circles

A circle is a named group of people that a legacy's subject belonged to. The same idea serves two views:

| View | Example | What it shows |
| --- | --- | --- |
| Inside one legacy | "The Hewitts" and "Work friends" on Karen's legacy | Karen's stories as told by the people of that circle |
| Across legacies | "The Walshes", holding the legacies of several siblings; "The 11:30 club", friends keeping the legacies of members who have died | The circle's people, the legacies it holds, and their stories together |

A circle that appears on Karen's legacy can also hold other legacies. It is one thing seen from two sides.

- **A lens first.** A circle groups and filters. It grants no access (principle 15). A circle's page is the union of what the viewer can already read in each legacy it holds, computed by the rules each legacy has today.
- Label that action “View family stories.” Filter people, legacy names, counts and cross-legacy matches by what the viewer may discover. For a large circle, page through authorized rows in the database, applying access rules before counts and page boundaries. Keep the full World snapshot for clients that need to sync.
- **An audience later.** "Share this with the Hewitts only" changes who may read a story. That is the named-circles audience the sharing roadmap expected, and it needs its own change to the authorizer.
- **Joining takes two yeses.** A legacy joins a circle when someone who manages the legacy and someone who manages the circle both agree, as legacy links work today.
- **Legacy links stay.** They join two legacies about the same person and grant reads. Circles join legacies about different people and grant nothing.
- **The same thing in two legacies.** A wedding can be an event in two siblings' legacies. Entities stay per legacy. A member who can see both may mark them as the same, and a circle's view joins them only for viewers who can see both.

### Spend and keys

- **A ledger from the first job.** Every model call and every derivation writes a row: who triggered it, for which legacy, the operation, the provider and model, the units (tokens, seconds of audio, images) and whose key paid. It is recorded from the first capture change even though nothing enforces it yet.
- **An allowance.** Each member has a monthly allowance set by the instance. A self-hosted instance defaults to no limit. When it runs out, sources are still stored and derivation waits.
- **A member's own key.** Keys are stored encrypted and never returned. The provider is chosen per request instead of per instance.
- **Who pays.** The member who triggers the work: the uploader for a transcript, the author for knowledge gathered when they save, the person chatting for a conversation.
- **Other members' words.** AI context includes stories by other members. A member's key sends those to a provider that member chose, outside the instance's guardrails. The instance should list which providers a key may use, and a legacy's managers should be able to turn member keys off for that legacy.
- Before sending context, check the caller's current read access and each contributing legacy's provider policy. Explain which provider receives the words. Cover queued work and revoked access in the proposal, including the fate of any provider-held copies.

### Contract, export and deletion

- The world snapshot gains media, attachments and tellers, each visible by the story rules. Capture operations join the published contract. Every new write that changes what a member sees notes a change, as CLAUDE.md requires.
- A circle read is the first World read that spans legacies. The brief ruled out cross-legacy queries except through legacy links; this is the planned exception, built as a union of per-legacy views.
- “Download my contributions” produces an archive of the member's stories, their source files as retained, derived text and a machine-readable index linking them. Include attribution and, as circles arrive, the member's own circle data. Scope the archive to their contributions and protect other people's data. The downloaded copy opens after sign-out and account deletion.
- Removing a story detaches its sources. Show the owner where a file is still shared and offer to withdraw their file everywhere. Leaving a legacy ends that membership. Closing a legacy removes its associations while preserving contributors' independently owned work. Closing an account removes its owner's contributions. Offer a management handover when the departing member created a shared legacy. Resolve the no-successor case before launch.
- Stop serving withdrawn material, cancel pending derivations and update evidence, search and sync. Record storage cleanup durably before database references disappear, retry failures, and verify completion. Explain the retention periods for object versions, backups, provider copies and temporary exports, and ensure a restore cannot republish withdrawn material. A copy someone already downloaded is outside the platform's control.

## Phases

Each row is a candidate OpenSpec change with a working name. Planning a phase may merge, split or reorder its rows. Per the owner's standing rule, every change states its web app changes.

### Phase 1: Capture

| Working name | Delivers | New in the engine | In the web app |
| --- | --- | --- | --- |
| `story-attachments` | Photos and files belong to a story, not only to a legacy | Story-to-media link with roles; source visibility rule; media and attachments in the snapshot and export | Attach photos to a story; attachments on the read and edit pages |
| `story-told-by` | A story names who told it | Teller on a story; person records for people without accounts | "Told by" on edit, read and cards; filter by teller |
| `page-to-story` | A photographed letter becomes a draft with the page kept beside it | Jobs table and worker; derived text; image input on the model path; first ledger rows | "Add a letter or page"; review with the page beside the text |
| `recording-to-story` | A recording or audio file becomes a draft with the audio kept beside it | Audio media; large resumable upload; transcription adapter | Record or upload; player with transcript; "Say it out loud" on question cards |
| `photo-intake` | Many photos at once, dated and placed | Read date and place from files; optional Google picker; photo questions | Bulk upload; "Tell the story of this photo" |
| `story-photo-gallery-and-details` (proposed 2026-12-13, on hold) | A photo added in a story can be opted into a gallery and gets the same details and description as a gallery photo | Add and remove a photo from a gallery; owner-only description for a photo in no gallery | "Add to gallery" and "Remove from gallery"; the story's photo viewer opens the shared details |
| `export-archive` (working name) | A member can download their contributions and leave a shared legacy | Archive generation and retriable cleanup on the jobs worker; legacy stewardship on account closure | Download, review what will be removed, and hand over management |

### Phase 2: Connect and curate

| Working name | Delivers | New in the engine | In the web app |
| --- | --- | --- | --- |
| `knowledge-curation` | A page per person, place, event and keepsake; tidy what was gathered | Merge, rename, hand-added details; "according to" | Entity pages; merge and edit controls for reviewers |
| `story-tellings` | Several tellings of one moment, read together | Telling link; tellings in the snapshot | "Add your telling"; side-by-side reading |
| `legacy-circles` | Named groups inside one legacy | Circles and their people | Circle views on the legacy page |
| `shared-circles` | A circle that holds several legacies | Circle-to-legacy joins; cross-legacy read; "same as" between entities | A page per circle |

### Phase 3: Spend and keys

| Working name | Delivers | New in the engine | In the web app |
| --- | --- | --- | --- |
| `ai-usage-allowance` | Members see what they use; the instance sets a limit | Allowance check over the ledger; waiting state for jobs | Usage in Settings; a calm "waiting" notice |
| `member-ai-keys` | Members bring their own key | Encrypted keys; provider per request; allowed-provider list | Keys in Settings; legacy switch for managers |

### Later, named but not designed here

- **Recorder app.** A phone app that records and stores without a connection and uploads when it can. It needs token auth, which ADR 0003 decision 8 deferred until an outside app is planned. Until then, phone recording works in the mobile browser while online.
- **Circles as an audience.** Sharing a story with one circle.
- **Realtime voice with personas.** Needs a new proposal under the lean runtime; the March design assumed infrastructure that is gone.
- **Memory House**, then a second world definition.
- **Subscription.** The ledger and allowance make it possible.

## Open decisions

The attachment and teller selections below were recorded on 2026-12-05. Later proposals present options for the remaining decisions.

| Decision | Options | Lean |
| --- | --- | --- |
| Public discovery and sharing | Invitation-only capture sharing; a separate public publishing action. For private legacy subjects, scope name matching to authorized viewers or allow explicit opt-in to broader discovery | Selected for Phase 1: only the author or a named legacy audience may see a new capture. A private legacy subject is discoverable outside existing grants only if its family opts in. |
| Withdrawal and retention | Reauthorize each file read or allow a short, bounded signed-link lifetime. Choose cleanup deadlines for live objects, old versions, backups and providers | Selected: deny new reads immediately and cap issued media download links at five minutes. Storage and backup retention windows remain open for the departure proposal. |
| Departure from a shared legacy | Handover to a willing manager; if none accepts, archive the shared space or close it with a way for contributors to recover their work | Offer handover. Decide the fallback and timing without making another person's acceptance a condition of account deletion. |
| Teller identity | A `persons` record; a knowledge entity; a typed name | A `persons` record. It spans legacies and already backs subjects and entities. |
| Users and `persons` | Link every user; link on first need; never | On first need, when a user is named as a teller or joins a circle. |
| Naming a member as teller | No notice; notify with removal; require consent first | Selected: notify when first readable and honor removal permanently on that story. For a person without an account require contributor confirmation and offer a public contact for private review. |
| Draft from a recording | Raw transcript; lightly tidied; written up by AI | Lightly tidied and faithful. The raw text stays with the source. |
| One recording, many stories | One draft; AI proposes splits; member splits by hand | One draft first. Keep a range on the attachment so splitting can follow. |
| Who sees derived text | Whoever sees the source; the owner only | Whoever sees the source, under principle 11. |
| Jobs worker | Loop inside core-api; separate ECS task | Inside core-api, claiming rows with locks. No new service. |
| Transcription provider | Amazon Transcribe; a model on Bedrock; a Whisper-compatible endpoint; none | An adapter with "none" as default, Transcribe hosted, a Whisper-compatible endpoint for self-hosting. Confirm what Bedrock offers at proposal time. |
| Recording consent | What the recorder confirms about keeping voices, sending them for transcription and sharing the result, and when a fresh confirmation is needed | Explain each intended use in plain language. Store what was confirmed with the source. Review the wording and the request process before accepting recordings. |
| Telling link | Reuse `source_story_id`; hang tellings on an event entity; a new "moment" record | Reuse `source_story_id`. It works with extraction off and needs no new noun. |
| Evidence for a hand-added detail | Require a story; allow a source; allow a short note | Open. This is why `member-claims` was deferred. |
| Differing accounts and review marks | Keep one "not right"; add "I remember it differently" | Keep "not right" for gathering errors. Point differing memories to "Add your telling". |
| Who manages a legacy's circles | Legacy admins; any contributor; members place themselves | Admins create circles. Members choose which they belong to. |
| Seeding circles | From each member's recorded relationship; by hand only | Open. Depends on whether members treat that relationship as private. |
| Legacy links and circles | Keep both; fold links into circles | Keep both. They do different jobs. |
| Same thing across legacies | "Same as" links confirmed by a member; shared entities; match at read time | "Same as" links between per-legacy entities. |
| Who pays for AI work | The member who triggers it; the legacy's creator; a key held by the legacy | The triggering member. A legacy-held key can follow. |
| Member keys and others' words | Any provider; an allowed list; allowed list plus a legacy switch | Allowed list plus a legacy switch. |
| Recorder app form | Installable web app; native app | Decide when it is planned. Principle 18 keeps both cheap. |
| Recording the order change | Amend ADR 0003; a new ADR; leave it to this document | A short ADR when the first Phase 1 change is approved. |

## Risks

1. **People without accounts.** Person records and recordings of living people who never agreed to anything are the most sensitive data this adds. Principle 17 has to be a tested rule, not copy.
2. **Sources leaking through the media rule.** If `story-attachments` ships without changing media access, a private recording is open to every member of the legacy.
3. **The dispute rule meeting real disagreement.** One member's "not right" hides a detail from everyone. As more tellers arrive, that will be used to settle family arguments unless tellings give a better outlet.
4. **Member keys.** They move other members' stories to a provider one member chose, and they bypass the instance's guardrails.
5. **Export.** An export that omits the recordings fails the brief's ownership principle on the feature that matters most.
6. **In-process jobs.** A loop inside core-api shares memory and CPU with requests on a small task. The jobs it runs should mostly wait on a provider, not compute.
7. **Circle disputes.** Who belongs to "The Hewitts", and who may remove someone, is family politics. The rules should be few and the copy calm.
8. **Size.** Phase 1's first three capture changes deliver a usable loop for evaluation. The offline archive, withdrawal and shared-legacy departure flow belong in the launch scope even if audio or bulk intake slips.

## Corrections to earlier documents

- **ADR 0003, follow-on changes.** Items 4 and 5 (Memory House, second world) now follow the three phases here.
- **The brief, phased plan.** Phases 4 and 5 move the same way. Its World API table listed `POST .../media`; attachments and capture are that row, now designed.
- **Voice design, March 2026** (`docs/plans/2026-03-22-voice-implementation-design.md`). Its transcript-to-draft idea survives in `recording-to-story`. Its realtime service does not carry over as written.
- **Sharing roadmap.** Named circles were expected as an audience. They arrive first as a lens, and the audience step is still to come.

## Outside facts checked on 2026-12-05

Confirm each before a proposal relies on it.

- Amazon Transcribe batch showed $0.006 per minute in us-east-1, about $0.18 for a 30-minute recording ([pricing](https://aws.amazon.com/transcribe/pricing/)). It also announced a synchronous API in November 2026 ([announcement](https://aws.amazon.com/about-aws/whats-new/2026/11/amazon-transcribe-sync-api/)).
- No speech-to-text model on Bedrock was confirmed from AWS's own pages.
- Google Photos removed library-wide read scopes on 2025-03-31. Reading a user's existing photos goes through the Picker API ([updates](https://developers.google.com/photos/support/updates)).

## Planning a phase

Start a planning session by reading this document, the brief and ADR 0003 in full, then propose the phase's changes one at a time with `/opsx:propose`. For each change, confirm the relevant rows of "Current state" against the code, answer the open decisions it touches with options and a recommendation, and state its web app changes. The principles above are constraints, not options.

Each proposal carries the following checks into its affected spec deltas and verification tasks.

- **Audience and withdrawal.** Identify the owner, teller, viewers and any outside processor. Test what a second account sees before sharing, after sharing and after revocation. Cover indirect disclosures such as a circle count, an AI answer or a cached World view.
- **Departure.** For every new record or file, specify what goes into the member's archive, what happens when the owner or a named person asks for removal, and what other contributors retain. Apply this to circle membership and AI usage records as those phases arrive.
- **Usability.** Ask a person who rarely uses a computer to predict the audience before sharing and to find the withdrawal and download controls without coaching. Compare their prediction to what the second account can actually open.
- **Scale.** State the largest legacy, memberships per viewer and concurrent work the change is designed to handle. Benchmark a large active legacy and a viewer spanning many legacies under mixed read and capture traffic. Record p95 read latency, oldest waiting capture, peak memory and database connections against agreed targets. Use those results to decide when to page a read or move the worker to a separate ECS task.
