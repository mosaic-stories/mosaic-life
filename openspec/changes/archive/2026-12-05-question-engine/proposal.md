## Why

A legacy's knowledge layer can now be read whole, synced and watched ([`world-api-foundation`](../archive/2026-12-05-world-api-foundation/proposal.md)), but nothing uses it to invite contribution. The only invitation in the product is the story prompt: 14 static templates in `config/prompt_templates.yaml`, picked at random, with no idea what a legacy already holds. The [Platform Direction Brief](../../../docs/design/2026-10-platform-direction/brief.md#question-engine) names the question engine as its most reusable piece. It looks at what a legacy is missing and asks about it, so any surface can render the same contribution loop: a list in the web app now, empty shelves in the Memory House later. This change is item 3 in [ADR 0003's follow-on list](../../../docs/adr/0003-postgres-knowledge-store.md#follow-on-changes), house lens first.

## What Changes

- **Questions read.** A new experimental World API read returns the open questions for one legacy, for the caller, under a lens. Each question carries a stable identifier, its text, why it is being asked (the gap it would fill, naming the entity when there is one) and the ways it can be answered. Only members who can contribute stories (`advocate` and above) receive questions.
- **Gap finding over what the caller can see.** Questions come from rules applied to the caller's own world view, the same view the snapshot returns. A question never names an entity the caller cannot see. The house lens ships with four rules (no home described, a home told in only one story, an object mentioned only in passing, no objects at all) plus a set of written "starter" questions for legacies that are still thin.
- **Written questions, no model call.** Question text comes from a reviewed catalog of written phrasings with the subject's and entity's names filled in. Nothing is sent to a language model to find or phrase a question (Open Question 1).
- **Answering.** A member answers by writing a story or by talking it through with the biographer. Writing opens the existing edit page seeded with the question, as prompt cards do today. Talking it through starts a biographer conversation seeded with the question, as the prompt card's "Discuss" does today. Whatever the story says reaches the knowledge layer through the existing gathering and review path (Open Question 2).
- **Responses.** A member's answer or "Not now" is kept per member, so a question stops being offered to them on every device and in every app. Responses are in the data export and are removed with the account or the legacy.
- **Story prompts are replaced.** The Overview prompt card and the legacy page's prompt widget become question cards that draw from the engine. The 14 templates move into the starter catalog. `/api/prompts/*`, the `story_prompts` table and the `features/story-prompts` module are removed. This also fixes the legacy page widget, which today creates a conversation, a story and an evolution session on "Write a Story", against the `story-authoring` spec (Open Question 3). **BREAKING** for the internal `/api/prompts/*` routes only, whose sole client is the web app.
- **Overview.** The question card takes the story prompt's place at the top of Overview. The waiting card stays about review, and `getWaiting` gains no `questions` field (Open Question 4).

## Capabilities

### New Capabilities

- `world-questions`: the World API read of a legacy's open questions and the writes that answer them. Who receives questions, how they are derived from the caller's view, the house lens rules and starters, ordering, stable identifiers, responses and how long "Not now" lasts, the biographer handoff, export and deletion, and the contract operations.
- `question-cards`: how the web app shows questions. The Overview card, the legacy page widget, what each control does, what "Write about it" and "Talk it through" open, and the calm-presentation rules.

### Modified Capabilities

- `story-authoring`: the create-affordance requirement names question cards where it named prompt cards. The rule that they open the edit page without writing is unchanged, and now covers the legacy page widget too.
- `overview-waiting`: the requirement that other parts of Overview never wait for the waiting card names the question card where it named the story prompt.

`world-waiting`, `world-snapshot`, `world-events` and `legacy-knowledge` are not modified. The engine reads the view they define and adds no event kind.

## Impact

- **Backend.** New `app/services/questions/` (catalog, rules, ranking), `app/routes/world_questions.py` and the `question_responses` table with its migration. The catalog file `app/config/question_catalog.yaml` replaces `prompt_templates.yaml`. Removed: `routes/prompts.py`, `services/story_prompts.py`, `models/story_prompt.py`, `schemas/story_prompt.py`, `config/prompt_templates.py` and the `story_prompts` table (dropped in a separate migration). Export (`routes/settings.py`) and account deletion gain question responses.
- **AI.** No new model call. The biographer handoff reuses the existing seed path (`POST /api/ai/conversations/{id}/seed`) with a renamed seed mode.
- **Contract.** New operations in `contracts/world-v1.openapi.json`, regenerated types in `apps/web/src/sdk/world/schema.d.ts`. Additive; experimental.
- **Web.** New `features/questions/`. Replaces `StoryPromptCard` on `DashboardPage` and `StoryPromptWidget` in `LegacySidebar`. `StoryEditPage` carries a question identifier from navigation state, so the first draft save can record the answer.
- **Docs.** A questions section in `apps/docs/docs/developer-guide/world-api.md`.
- **Cost.** No new infrastructure or model spend. Each questions read computes the caller's world view, a fixed seven queries. The Overview card makes one such read.

## Non-goals

- Other lenses (map, timeline, constellation, voice). The `lens` parameter exists, and only `house` is accepted.
- Members proposing facts directly as claims, and answering with media. Claims without a story need a visibility rule that ADR 0003 decision 7 does not yet give them. Proposed follow-on: `member-claims` (Open Question 2). Media answers join with the Memory House, which is the first surface to show media.
- Asking members to resolve suggested or disputed details as questions. Review stays with People & Places and the waiting card.
- Phrasing or ranking questions with a language model. Possible later behind the same read if the written catalog proves repetitive (Open Question 1).
- A question event kind. Clients refetch questions when the event stream reports any change, or when they regain focus.
- Personalizing questions by the member's relationship to the subject, and question text for people who are not members.
- A dedicated questions section on the legacy page. The sidebar widget is the list for now.
- Bearer tokens, the general legacy-scoped persona door, and a World read of conversations. The handoff returns a conversation identifier that the web app opens with its existing AI chat.

## Open Questions

All resolved by owner decision on 2026-12-05, taking the recommended option in each case (answered per design decision D1–D9). No questions outstanding. The options considered are kept for the record.

1. **Where does question text come from?** (design D1) (a) Written phrasings per rule and starter, with names filled in, and no model call. (b) Rules find the gaps and the low-cost model (`claude-haiku-5-5`) phrases them, cached per gap, with the written text as fallback. (c) The model reads the caller's view and proposes questions. Recommendation: **(a)**.
   → Decision: **(a)** Written phrasings, no model call.
2. **Which answers does this change accept?** (design D3) (a) Story and biographer conversation only. Direct claims move to a follow-on `member-claims` change, which settles claim visibility without a story. (b) Also direct claims, carried by a short story written from the answer so the existing visibility rule holds. (c) Also direct claims with their own visibility rule. `world-api-foundation` said claim writes would "arrive with the question engine's answer flow", so (a) moves that promise to the next change. Recommendation: **(a)**.
   → Decision: **(a)** Story and biographer conversation only; direct claims move to `member-claims`.
3. **What happens to story prompts?** (design D4) (a) Replace them. The templates become starters, both cards move to the engine, and the routes, table and module are removed. (b) Keep both side by side. (c) Keep the prompt service, but have it draw from the engine. Recommendation: **(a)**.
   → Decision: **(a)** Story prompts are replaced.
4. **Where do questions appear on Overview?** (design D6) (a) A question card replaces the story prompt card, and the waiting card is unchanged. (b) The waiting card gains a questions line (the room left by `overview-waiting-card` design D8), and the prompt card goes away. (c) Both. Recommendation: **(a)**. This departs from D8's note that questions would join the waiting card.
   → Decision: **(a)** The question card replaces the story prompt card; the waiting card is unchanged.
5. **How long does "Not now" last?** (design D7) (a) 30 days for that member, then the question may return if it is still open. (b) Until the question's gap changes. (c) For good. Recommendation: **(a)**.
   → Decision: **(a)** "Not now" lasts 30 days.
6. **Do gap questions name suggested entities, or only confirmed ones?** (design D2) (a) Suggested and confirmed, never disputed. (b) Confirmed only. Recommendation: **(a)**. Only reviewers receive questions, and they already see suggested details.
   → Decision: **(a)** Suggested and confirmed entities, never disputed (decided with D2).
7. **What happens to the non-house templates?** (design D9) Life lessons, funny moments and the rest do not fit the house lens. (a) Keep them as starters with no lens: shown when the caller asks for no lens (both cards do), and left out under `lens=house`. (b) Drop them. Recommendation: **(a)**.
   → Decision: **(a)** Non-house templates stay as starters with no lens.
