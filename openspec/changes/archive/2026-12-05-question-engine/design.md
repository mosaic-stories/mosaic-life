## Context

- **Knowledge.** `kg_nodes` holds four entity types: person, place, event and object. `attrs` keeps what extraction found: `place_type` (city, residence, workplace, school or other), `location`, `object_type`, `description`, `event_type` and `date`. Claims are `is_a` (identity) plus four relationship predicates from a person to the subject. Nothing yet says where an object was kept or when someone lived somewhere. Evidence rows tie claims to stories (`set_at` for places, `references` for objects and events).
- **The caller's view.** `compute_world_view` (`services/world_snapshot.py`) returns what one member may see of a legacy in a fixed seven queries. That covers nodes, claims with readable evidence only, and story summaries. Members below `advocate` see confirmed claims only. Disputed claims are left out unless a reviewer asks for them. `WorldNode` carries no `attrs`.
- **Story prompts today.** All static. There are 14 templates in 6 categories with `{name}` as the only placeholder. A `story_prompts` row per user holds one active prompt, which rotates every 24 h or on shuffle. The legacy is chosen as the one where the user last wrote or talked. `POST /api/prompts/{id}/act` creates a biographer conversation with the prompt as its first user message (`discuss`), or that plus a draft story and an evolution session (`write_story`). The Overview card's "Write a Story" only navigates, with `seedQuote`. The legacy sidebar widget calls `act('write_story')`, which writes three records on navigation and breaks `story-authoring`'s create-affordance requirement. No living spec covers prompts.
- **Answer targets.** The edit page accepts `state.seedQuote` and creates the draft on first input. Evolve is entered deliberately from the edit page. `POST /api/ai/conversations/{id}/seed?seed_mode=story_prompt` streams the biographer's opening for a seeded conversation, under the `chat_message` rate-limit bucket.
- **Contributors.** Creating a story requires `advocate` or above in the legacy (`_ensure_contributor_access`). `KnowledgeAccess.can_review` is the same threshold.
- **Overview.** `StoryPromptCard`, then `WaitingCard`, then My Legacies, then recent stories. `overview-waiting-card` design D8 left room for a `questions` sibling in `getWaiting`.

## Goals / Non-Goals

**Goals:**

- One server-side read that any surface can render: open questions for one legacy, one member and one lens.
- Visibility by construction: questions are derived only from the caller's view.
- Stable question identifiers, so a member's answer or "Not now" holds across devices and apps.
- Retire the story prompt feature without losing its templates or its "Discuss" path, and fix the sidebar widget's writes on navigation.
- No new model spend, infrastructure or event kind.

**Non-Goals:** as listed in the proposal. The main ones: other lenses, direct claim answers, media answers, model-written questions, and a question event kind.

## Decisions

### D1: Where question text comes from (Open Question 1)

- **(a) Written phrasings, no model call.** `app/config/question_catalog.yaml` holds, for each rule, one to three phrasings with `{name}` (the legacy's name) and `{entity}` placeholders, plus the starter questions. The text is reviewed like copy. The rule and the entity choose the phrasing deterministically.
- **(b) Rules plus model phrasing.** Rules find gaps. `claude-haiku-5-5` phrases each one, with the entity's readable evidence summaries as context, and the result is cached per `(legacy, question key)`. The written text is the fallback. It needs a cache table, a rate-limit bucket, a prompt-safety review and a story-text input that must be filtered per caller.
- **(c) Model proposes questions** from the serialized view. Most varied, least predictable. Its output must be checked against the view to keep names visible, and it costs a model call per read or per change.

**Recommendation: (a).** The audience is grieving, and written text is the only option whose tone can be reviewed before anyone reads it. It needs no rate limiting, it is deterministic in tests, and it keeps the read cheap enough for Overview. The catalog keys phrasings by rule, so (b) can be added later behind the same read without changing the contract.

### D2: Where questions are computed, and what is stored

- **(a) Computed per read from the caller's view, with only responses stored.** The read calls `compute_world_view` for the caller, adds one query for `attrs` of the visible place and object nodes, runs the lens rules and starters, removes questions the caller has answered or put away, and ranks the rest.
- **(b) A materialized `questions` table**, refreshed after each knowledge change by a background step. The read is faster, but it needs a per-caller visibility filter on stored questions, a refresh path on every write that changes a view, and a jobs table that does not exist yet.
- **(c) A TypeScript library in the SDK** computes questions from the snapshot on the client. No new endpoint, but every app depends on the web SDK, and stable identifiers and responses still need the server.

**Recommendation: (a).** Visibility comes free, because rules only see what the caller sees, and nothing goes stale. The view costs seven queries however large the legacy is. Under Open Question 6 (a), the view's default status scope applies: suggested and confirmed, never disputed. Under (b) of that question, the rules filter to confirmed claims.

**Question identifier:** `q_` followed by the first 20 characters of base32(sha256(`legacy_id|lens|rule|node_id or starter_id`)). It is stable while the gap exists, does not reveal the entity, and is the same for every member.

### D3: Answers (Open Question 2)

- **(a) Story or biographer conversation.**
  - "Write about it" navigates to `/legacy/:id/story/new` with `seedQuote` (the question text) and `questionId` in navigation state. Nothing is written on navigation. When the edit page creates the draft on first input, it records an `answered` response with the story identifier.
  - "Talk it through" calls the World discuss operation (D8).
  - What the story says reaches knowledge through the existing extraction and review path, as `proposed` claims.
- **(b) Also direct claims, carried by a short story.** The answer text becomes a short story with a visibility the member chooses. A member claim (`source_kind = member`) cites it as evidence, so ADR 0003 decision 7 holds unchanged. This needs new predicates (for example `lived_at`, `kept_at`) and a claim-write path with tests across snapshot, sync and events.
- **(c) Also direct claims with their own visibility.** This changes `legacy-knowledge`'s core visibility rule.

**Recommendation: (a).** Under (a) a question changes nothing in the knowledge layer by itself, which keeps this change to reads, one small table and two writes. (b) is the likely shape of `member-claims`, and it belongs in a change that also defines the predicates the House needs.

### D4: Story prompts (Open Question 3)

- **(a) Replace them.**
  - The 14 templates move into the catalog as starters. `meals_traditions` gets `lens: house`; the rest get no lens (D9).
  - Both prompt cards become question cards.
  - The prompt routes, service, model, schema, loader, templates file and web module are removed.
  - A final migration drops `story_prompts`. Its downgrade recreates the empty table; prompt history is not carried over, because it never fed anything.
  - The seed mode `story_prompt` is renamed `question`, and both the server and web change in one PR.
- **(b) Keep both.** That leaves two invitation cards on Overview that disagree about what to ask, and the sidebar widget keeps writing on navigation.
- **(c) The prompt service draws from the engine.** This keeps a non-World endpoint for a first-party surface, against the brief's "no private shortcuts".

**Recommendation: (a).**

### D5: Ordering and variety

- **Order.** Gap questions first, by rule priority: `no_home`, `home_thin`, `object_untold`, `no_objects`. Within a rule, the entity whose identity claim was gathered most recently comes first, then name, then id. Starters follow.
- **Starters** rotate deterministically per member per day: sort by sha256(`user_id|date|starter_id`). Different members see different starters, and a member sees a fresh order each day, with no stored rotation.
- **Paging.** `limit` defaults to 3 (maximum 20). The response says whether more questions exist (`has_more`), never how many.
- **"Another question"** on a card shows the next one in the response. When the end is reached, it fetches with a larger limit, and it never writes. It replaces the prompt card's server-side shuffle.

### D6: Overview (Open Question 4)

- **(a) A question card replaces the story prompt card.**
  - It shows one question from one legacy: the legacy where the member most recently wrote, among legacies where they are `advocate` or above.
  - That legacy is chosen in the web app from the legacy list Overview already loads, with `updated_at` as the fallback. The rule moves from `select_legacy` into the client.
  - `getWaiting` and the waiting card are unchanged.
- **(b) The waiting card gains a questions line**, using D8's room, and the prompt card goes away. The waiting read then runs the engine for up to 24 legacies on every Overview visit, which is 24 world views.
- **(c) Both.**

**Recommendation: (a).** One read per visit instead of up to 24. Review and contribution stay distinct invitations, and the top of Overview keeps its current shape. Under (b), the `overview-waiting` and `world-waiting` specs would gain requirements, as D8 described.

### D7: Responses (Open Question 5)

Table `question_responses`:

| Column | Notes |
|---|---|
| `user_id` | FK `users`, `ON DELETE CASCADE`; part of the primary key |
| `legacy_id` | FK `legacies`, `ON DELETE CASCADE`; part of the primary key |
| `question_key` | String(32); part of the primary key |
| `response` | `answered` or `put_away` (check constraint) |
| `story_id` | FK `stories`, `ON DELETE SET NULL` |
| `conversation_id` | FK `ai_conversations`, `ON DELETE SET NULL` |
| `created_at`, `updated_at` | |

- **Writes.** Writing a response upserts it, so the latest one wins. `answered` hides the question from that member for good. `put_away` hides it for 30 days from `updated_at` under (a). Under (b), the key would need a gap fingerprint. Under (c), `put_away` behaves like `answered`.
- **Not knowledge.** The table is not a `kg_*` table and not app state. It is the engine's own record of one member's replies. It notes no change in the world change log, because it changes nothing any other member sees.
- **Export.** It adds a `questions` section of the member's responses, including the question key, response, story or conversation identifier and time. The question text is not stored, so it is not exported.
- **Deletion.** Account and legacy deletion cascade through the foreign keys. A test covers each.

### D8: The biographer handoff

- **Operation.** `POST /api/world/v1/legacies/{legacy_id}/questions/{question_id}/conversation` (`startQuestionConversation`).
  - It re-derives the caller's open questions. If the question is not among them, it answers 404.
  - Otherwise it creates a biographer conversation linked to the legacy, inserts the question text as the first user message, records an `answered` response with the conversation identifier, and returns `{conversation_id}`.
  - This is the same work as `act('discuss')`. The web app then opens `/legacy/:id?tab=ai&conversation=…&seed=question`, and the AI chat streams the opening through the existing seed endpoint, unchanged apart from the renamed mode.
- **Recording a written answer.** `PUT /api/world/v1/legacies/{legacy_id}/questions/{question_id}/response` (`respondToQuestion`) with body `{response: "answered" | "put_away", story_id?}`.
  - The story must be one the caller authored and that belongs to the legacy (otherwise 422).
  - A key that does not match one of the caller's current questions answers 404, so responses cannot be planted for arbitrary keys.
- **Access.** Both operations use `world_access` and require `advocate` or above (403 otherwise, like story creation).

### D9: Lens and starters (Open Question 7)

- **The `lens` parameter** is optional and accepts `house`; any other value answers 422.
  - With `lens=house`, the read returns house rules and house starters.
  - With no lens, it returns house rules and every starter, which is what the cards ask for.
  - Each question carries its `lens` (null for a starter with no lens).
- **House starters** are `meals_traditions` plus new written routines, for example "What was on {name}'s kitchen table every morning?" and "Which chair was always {name}'s?". The catalog is validated at load: unique ids, known rules, only known placeholders. A test fails on a malformed entry.

### Rules (house lens)

Each rule sees the caller's view plus `attrs` for its visible place and object nodes.

| Rule | Gap | Names an entity | Example phrasing |
|---|---|---|---|
| `no_home` | No visible place has `place_type = residence` | No | "Where did {name} call home?" |
| `home_thin` | A visible residence is evidenced by exactly one readable story | Yes | "What do you remember about {entity}? Which room did everyone end up in?" |
| `object_untold` | A visible object is evidenced by one readable story and has no `description` | Yes | "Tell us about {entity}. Where was it kept?" |
| `no_objects` | No visible object nodes | No | "What's something of {name}'s you'd know anywhere?" |

Each question includes a `gap` object: `{rule, node_id | null, reason}`. `reason` is a written sentence from the catalog, such as "No home has been described yet", and it serves as the provenance the brief asks surfaces to show.

### Contract

- `listQuestions`: `GET …/questions?lens=&limit=`. Returns `{viewer, questions: [{id, lens, kind: gap|starter, text, gap?, answer_with: ["story", "conversation"]}], has_more}`.
  - It carries an ETag computed from the caller's view digest, their responses and the date (the date changes starter order), and answers 304 on a match.
  - It sends `Cache-Control: private, no-cache`.
  - Members below `advocate` get 200 with an empty list and `viewer.can_review` false, the same pattern as `getWaiting`.
- `respondToQuestion` and `startQuestionConversation` as in D8.
- All three are marked `x-experimental`, tagged `world-questions`, and generated into the SDK. `just world-openapi` and `just world-sdk` regenerate them, and the `world-contract` CI job enforces it.

### Observability

- **Spans:** `world.questions.read` (attributes `legacy_id`, `lens`, `count`, `gap_count`) and `world.questions.respond` (`legacy_id`, `response`). The discuss path reuses `ai.stream` for the opening.
- **Metrics:** `core_api_world_questions_duration_seconds` (histogram), and `core_api_world_question_responses_total{response}` (counter).
- **Logs:** `world.questions.served` (`legacy_id`, `user_id`, `lens`, `count`, `rules` as a list of rule names) and `world.questions.responded` (`legacy_id`, `user_id`, `question_key`, `response`). Question text and entity names are never logged.

## Risks / Trade-offs

- [Written questions feel repetitive] → One to three phrasings per rule chosen by entity, daily starter rotation, and "Not now". D1 (b) can be added behind the same read.
- [Extraction rarely sets `place_type = residence`, so `no_home` keeps firing after a home has been described] → The phrasing invites a story either way. The rule checks only visible residences. Verification records how often `place_type` is set on staging data. If it is rarely set, widen the rule to places evidenced with `set_at` by at least two stories.
- [A gap question names a suggested entity that turns out to be wrong] → Only reviewers receive questions, and they see the same suggestion labelled in People & Places. If the identity claim is disputed, the entity leaves the view and the question disappears. Open Question 6 (b) avoids it at the cost of fewer questions.
- [Computing the view on each read is heavier than the prompt's single-row read] → Seven queries plus one, one read per Overview visit, and 304 on repeats. The duration metric shows the cost. D2 (b) remains the lever.
- [Moving legacy choice to the client changes which legacy the Overview card asks about] → The rule is the same in spirit (most recent writing). Members with one legacy see no difference.
- [Dropping `story_prompts` loses prompt history] → It fed nothing and is not in the export. The drop ships in its own PR after the cards have moved, and its downgrade restores the empty table.
- [Renaming the seed mode breaks a tab left open across the deploy] → The server accepts both names for one release, then drops `story_prompt` in the removal group.
- [Questions read as a to-do list] → No counts, no badges, no progress shown. "Not now" is always available. `question-cards` carries a calm-presentation requirement, and the brief's eighth principle applies.
- [Responses could be used to infer that a hidden gap exists] → Responses are accepted only for the caller's current questions, which come from the caller's view.

## Migration Plan

1. Catalog and rules ship as pure functions with tests. Nothing calls them.
2. The `question_responses` migration, with export and deletion. Additive.
3. The read, respond and conversation routes, with the regenerated contract and types. Nothing in the web app calls them yet.
4. Web: the questions feature, then the legacy sidebar widget, then the Overview card. Each replaces its prompt counterpart in the same PR.
5. Removal: prompt routes, service, model, loader, templates and web module, the old seed-mode name, then a separate migration dropping `story_prompts`.

**Rollback:**
- Reverting either card PR restores its prompt card, because the prompt routes stay until step 5.
- The responses table is additive. Its downgrade drops it, losing only answers and "Not now" marks.
- After step 5, rolling back means reverting the removal PRs. The drop migration's downgrade recreates an empty `story_prompts`, and prompts start fresh.

## Open Questions

Owner decisions (proposal 1–7, design D1–D9) were made on 2026-12-05: the recommended option throughout. Deferrable, with no effect on specs or tasks:

- Should a member's responses move to a shared form, so "Not now" from one member hides a question for others?
- When `member-claims` lands, should gap questions offer a one-line claim answer beside "Write about it"?
- Should `listQuestions` accept a `since` time for the House, so it can show only new shelves?
