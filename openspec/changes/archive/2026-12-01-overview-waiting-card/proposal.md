## Why

Signed-in navigation is now My Mosaic only, and nothing on Overview tells a member that the people around a legacy have something to do together. The details gathered from stories wait for review inside each legacy's People & Places section, where a member finds them only by opening the right legacy and the right tab. `remove-mock-surfaces` (archived 2026-11-29, [proposal](../archive/2026-11-29-remove-mock-surfaces/proposal.md)) removed the mock Community tab and named this follow-on in its non-goals: a knowledge-layer surface on Overview, "for example a 'waiting for you' review card". This change proposes that card. It sits between items 2 and 3 of [ADR 0003's follow-on list](../../../docs/adr/0003-postgres-knowledge-store.md#follow-on-changes), and it is shaped so the question engine (item 3) can put open questions in the same place.

## What Changes

- **A card on Overview.** A member sees, for each legacy where they are allowed to review, that details gathered from stories are waiting for a first look, with a few of their names. Each entry opens that legacy's People & Places section.
- **Same rules as the legacy page.** The card names only details the member could mark on that legacy's page. Members who cannot review (`admirer`) see nothing for that legacy. Roles and story visibility are applied by the World API exactly as they are today; nothing is widened.
- **Quiet by design.** When nothing is waiting there is no card: no "all caught up" line, no score, no number, no badge in navigation. A member can put a legacy's entry away with "Not now".
- **A small World API read** (design D1, option (b)): one new legacy-scoped, read-only operation that says what is waiting for the caller in one legacy. The web app asks it for each of the member's legacies.
- **People & Places puts confirmed details first.** The section lists confirmed details, then the details no one has looked at yet, under two headings. When both are present, one quiet line at the top links down to the second part, so a member arriving from the card reaches those details in one step. Today the two are mixed in one alphabetical list that pages 50 at a time.
- **Fresh without streams.** The card asks again when the member returns to Overview or to the tab, and after they review something. It opens no event stream.

Nothing here is breaking. No schema change, no migration, no new flag.

## Capabilities

### New Capabilities

- `overview-waiting`: what the Overview page tells a member is waiting for them across their legacies. Which legacies and details it names, where each entry leads, what it shows when nothing is waiting, how it behaves with many legacies, how current it is, and its calm-presentation rules. Open questions from the question engine join this capability later.
- `world-waiting`: the World API read that says what is waiting for the caller in one legacy. What it returns, who receives what, its agreement with the snapshot, and the rule that it is read-only and never signals hidden changes.

### Modified Capabilities

- `legacy-knowledge-review`: two added requirements. Confirmed details are listed before the details no one has reviewed, and a reviewer can reach the second part in one step.

`legacy-knowledge` is not modified; its visibility and review rules are applied unchanged. `app-navigation` is not modified; no destination is added. `world-contract` (in flight in [`world-api-foundation`](../world-api-foundation/proposal.md), not yet a living spec) needs no new requirement: its rules for the published document, the generated client and the shared access decision cover the new operation as written.

## Non-goals

- Reviewing details on Overview. The card invites and links; marking stays on the legacy page.
- A notification, email, or badge in navigation. The archived "New" label rule (no count, nothing on the tab) stays as it is.
- Anything for members who cannot review, and anything for visitors.
- A view of People & Places that shows only the details needing a look. The owner chose an order, not a filter (Open Question 8).
- Open questions, the question engine, or any change to the story prompt card's behavior. This change only leaves room for them (design D8).
- A World API list of the caller's legacies. The web app keeps using its existing legacy list to know which legacies to ask about.
- An event stream on Overview, or any change to stream limits.
- Bearer tokens, scopes, or any change to how World routes decide access.
- Changing what the snapshot returns, or retiring any existing World operation.

## Open Questions

All eight were answered by the owner on 2026-11-29. No questions are outstanding. The options considered are kept for the record.

1. **How does the card get its data?** (design D1)
   - (a) The web app reads each legacy's existing World snapshot and counts from it. No API change, and agreement with the legacy page is automatic. Every Overview visit then downloads the whole world of each legacy, so the number of legacies checked must be capped low.
   - (b) A new legacy-scoped read, `GET .../legacies/{legacy_id}/waiting`, that returns only what the card needs. The web app asks it per legacy. Small responses, one cheap query each; the World API stays legacy-scoped. Costs one new operation in the contract and a test that keeps it in step with the snapshot.
   - (c) One new read that spans the caller's legacies. One request however many legacies there are. It is the first World route that is not under a legacy, which the platform brief lists as out of scope for v1, and it needs its own access rule.
   → Decision: **(b)** A new legacy-scoped read; the web app asks it per legacy.
2. **What counts as waiting?**
   - (a) A detail no member has marked yet (it is labelled "Suggested" on the legacy page). Once anyone marks it, it is no longer waiting for anyone. This makes review a shared job.
   - (b) A detail this member has not marked themselves, even if someone else confirmed it. Every reviewer is asked about every detail.
   → Decision: **(a)** A detail waits while no member has marked it.
3. **Does the card show names, numbers, or both?**
   - (a) Names only: "Aunt Rose, the lake house and others". No number anywhere. This matches the rule on the legacy page that no count is presented as a goal.
   - (b) Names and a plain number: "Aunt Rose, the lake house and 2 more".
   - (c) A number only: "4 details".
   → Decision: **(a)** Names only, no number.
4. **Wording.**
   → Decision: the draft is approved as written.
   - Heading: "Gathered from stories"
   - Line under it: "These came up in stories. If they're familiar, you can say whether they look right."
   - Per legacy: "{legacy name}: Aunt Rose, the lake house and others", with the link "Take a look"
   - Put away: "Not now"
   - More legacies: "Show more"
   - The draft's three strings for a narrowed view of People & Places fell away with question 8. The strings that replace them are listed there.
5. **Where does the card sit, relative to the story prompt card?**
   - (a) In the main column directly below the story prompt card, above My Legacies. Writing stays the first invitation.
   - (b) It replaces the story prompt card whenever something is waiting.
   - (c) In the right column, under Quick Actions.
   → Decision: **(a)** Directly below the story prompt card.
6. **What appears when nothing is waiting?**
   - (a) Nothing. The card is absent.
   - (b) A quiet line such as "Nothing needs a look right now."
   → Decision: **(a)** No card at all.
7. **Can a member put the card away?** Some details stay unmarked because no one remembers; without a way to put them away the card repeats itself on every visit.
   - (a) "Not now" on each legacy's entry. It hides that entry on this device until newer details are gathered for that legacy.
   - (b) No control. The entry stays until someone marks the details.
   - (c) "Not now" that follows the member across devices, stored as World app state. One more request per legacy on every Overview visit.
   → Decision: **(a)** "Not now", remembered per device.
8. **What does the member see on arriving at People & Places?**
   - (a) The section opens showing only the details no one has looked at yet, with "Show everything" to return to the full list.
   - (b) The section opens as it is today. The member finds the "Suggested" details by scanning the alphabetical list.
   → Decision: **neither.** The section shows what is already confirmed first, followed by the details that still need feedback. Two follow-up answers the same day settle the rest:
   - The card's link opens the section at the top. When both parts are present, one quiet line there says some details further down haven't been looked at yet and links to them. No number. (Set aside: scrolling straight to the second part, and no link at all.)
   - The two parts are headed "Confirmed" and "Suggested from stories", the words each detail already carries. (Set aside: "Still to look over".)
   - Strings: the line "Some details further down haven't been looked at yet." with the link "Go to them". The link's two words are a draft the owner can change when reviewing the group 4 PR.
   - Design D7 reads the order as the section's layout on every visit, not a mode entered from the card.

## Impact

**Backend** (`services/core-api`)
- New `app/services/world_waiting.py`: the waiting read, built from the visibility helpers in `knowledge_read.py`.
- `app/schemas/world.py`: the response model. New `app/routes/world_waiting.py` on the shared `world_access` dependency.
- `app/observability/metrics.py`: one histogram.
- No Alembic revision. No call to `note_change`: the operation reads and writes nothing (design D3).

**Contract and SDK**
- `contracts/world-v1.openapi.json` and `apps/web/src/sdk/world/schema.d.ts` regenerated (`just world-openapi`, `just world-sdk`); one hand-written SDK function.
- `apps/docs/docs/developer-guide/world-api.md`: the operation table and a short section.

**Frontend** (`apps/web`)
- `src/features/knowledge/`: a hook that asks for each legacy, the card component, and the two-part order in `KnowledgeSection`.
- `src/pages/DashboardPage.tsx`: the card's placement. `src/lib/navigation.ts`: the link's path.
- Vitest files for each, one new Playwright spec, and the two existing People & Places specs updated for the new order.

**Operations and cost**: no infrastructure, flags or environment variables. Each Overview visit adds one small request per legacy the member can review (capped; design D4).

**In-flight work**: builds on `world-api-foundation`, whose code is merged; its open tasks are the staging and production stream switches and the archive, none of which this change depends on.
