## Context

See proposal.md for motivation. The state this design starts from, checked against the code on `develop`:

- **Overview** (`apps/web/src/pages/DashboardPage.tsx`) already loads the member's legacies with `useLegacies('all')`. That list (`GET /api/legacies?scope=all`) holds every legacy the member belongs to, newest created first, not paged, each with `current_user_role`. The main column shows `StoryPromptCard`, My Legacies and recent stories; the right column shows quick actions, activity and favorites.
- **People & Places** (`features/knowledge/`) holds one legacy's World snapshot as query data under `['world', legacyId]` and derives its list with `selectDetails`. A detail is an entity with a visible identity (`is_a`) claim, other than the legacy's subject. It is labelled "Suggested" while that claim is `proposed`. Reviewers see "Looks right" and "Not right" on every detail in the main list. The list is alphabetical within four groups and pages 50 at a time on the client. `viewer.can_review` in the snapshot decides whether controls show; the section never inspects a role.
- **The legacy page** selects a section from `?tab=`; People & Places is `?tab=details`.
- **The World API** is legacy-scoped: every route sits under `/api/world/v1/legacies/{legacy_id}` and uses one access dependency, `world_access`. The platform brief lists cross-legacy queries as out of scope for v1.
- **A snapshot read** runs seven queries and serializes the whole visible world of the legacy. A conditional request that answers 304 still runs those queries. Responses are not compressed. A legacy is sized at hundreds to low thousands of entities (ADR 0003).
- **Event streams** are limited to four per user and are closed while the tab is hidden. Each open stream costs the server one view digest per wake-up.
- **Production** is one core-api task with one worker on 0.5 vCPU and a `db.t4g.micro`.
- **The web query cache** is in memory, with a default stale time of five minutes. A hard page load starts with nothing held.
- The story prompt card is a separate feature (`features/story-prompts`) with its own API. The brief expects the question engine to replace or extend it.

Constraints: apps read the knowledge layer only through the World API; a new World route means regenerating the contract and the client types in the same PR; roles and visibility are never widened; copy is for people who are often grieving; PRs stay under 400 lines.

## Goals / Non-Goals

**Goals:**

- A member who opens Overview learns, without opening each legacy, where gathered details wait for a first look, and gets there in one step.
- What the card says equals what the legacy page offers for review, for that member, under the existing rules.
- Overview stays light: no whole-world downloads on the landing page, no stream.
- Open questions can join the same card later without reshaping it.

**Non-Goals:**

- Everything in the proposal's non-goals.
- A general "inbox" or notification system.
- Changing how the snapshot, sync or events work.

## Decisions

Each decision lists the options considered. The owner answered proposal Open Questions 1 to 8 on 2026-11-29; D1, D2, D6 and D7 say which option was chosen, and the rest follow from them.

### D1: Where the card's information comes from

This is proposal Open Question 1. The options are lettered as in the proposal.

**Option (b), chosen: a small legacy-scoped read.** `GET /api/world/v1/legacies/{legacy_id}/waiting` returns only what an invitation needs (D3). The web app asks it once per legacy (D4).

- Stays inside the World API's shape: under a legacy, on `world_access`, so the access decision and the contract rules apply unchanged.
- One or two small queries per legacy and a response of a few hundred bytes.
- Follows the brief's first principle: when an app needs something the API lacks, the API grows, and the first-party app gets no private shortcut.
- The question engine can add open questions to the same response (D8).
- Cost: one new operation in an experimental contract, and a second statement of "what is waiting" on the server that must stay in step with what the legacy page derives from the snapshot (D2 covers how).

**Option (a): read each legacy's existing snapshot and derive the card on the client.** `useQueries` over `worldQuery` for each legacy, then `selectDetails`.

- No backend or contract change.
- Agreement with the legacy page is automatic: same data, same selector, same cache entry. A review on the legacy page patches the very entry Overview reads.
- Names are already there.
- Cost: every Overview visit runs the seven snapshot queries for each legacy checked, and a hard load downloads each whole snapshot. For a legacy with a few hundred details that is likely a few hundred kilobytes uncompressed (an estimate; `core_api_world_snapshot_bytes` has the real figure). Today a snapshot is read only when someone opens People & Places; this would make the landing page the main source of snapshot load on a single 0.5 vCPU worker.
- It must therefore check few legacies (six at most), so the card can miss a legacy that has something waiting.
- When open questions arrive, the card needs a second fan-out or the light read after all.

**Option (c): one read that spans the caller's legacies**, for example `GET /api/world/v1/me/waiting`.

- One request and one query plan however many legacies the member has; no cap, no fan-out code in the client. This is the simplest client.
- It is the first World route not under a legacy. It needs a second access dependency (session only, then each membership's own rules), the `world-contract` rule that every operation refuses non-members of *the* legacy has to be reworded, and the token design that attaches to `world_access` later gains a second place to attach.
- The brief lists cross-legacy queries as out of scope for v1. This read would not combine knowledge across legacies (each legacy is answered under its own rules), but it does open a caller-scoped category of route, and that is a contract decision bigger than this card.

| | (a) snapshots | (b) per-legacy read | (c) spanning read |
|---|---|---|---|
| API change | none | one operation under a legacy | one operation outside any legacy, new access rule |
| Requests per Overview visit | one per legacy checked | one per legacy checked | one |
| Server work per legacy | seven queries, whole world serialized | access check plus one or two small queries | one or two small queries |
| Agreement with the legacy page | by construction | by a parity test (D2) | by a parity test (D2) |
| Legacies it can cover | about six | 24 (D4) | all |
| Room for open questions | second fan-out | a sibling field | a sibling field |
| Size, with D7 | 4 PRs, frontend only | 6 PRs | 6 PRs |

**Why (b):** it keeps Overview light and keeps v1 legacy-scoped. Option (c) becomes the better choice once caller-scoped World routes are wanted; the server function behind (b) is what (c) would call per membership, so moving later is additive. Option (a) remains the fallback if the change ever needs to shrink to frontend only, accepting the load and the cap.

**Set aside:** adding a waiting count to the existing `/api/legacies` list. It is one request and no new route, but it is a private, non-World path to knowledge, which is exactly what the platform rule forbids.

### D2: What "waiting" means, and keeping it equal to the legacy page

This is proposal Open Question 2, decided (a): a detail is waiting when no member's mark stands on it.

In the terms the code uses: an entity of the legacy, other than the legacy's subject, whose identity claim is visible to the caller and has status `proposed`, for a caller who can review. This is the set the legacy page labels "Suggested" and offers controls for. Relationship facts are not counted separately; review acts on the identity claim, and so does this.

Under Open Question 2 (b) the set would instead be details where the caller's own mark is absent, `confirmed` ones included. The read's shape does not change; only the filter and the wording do.

Keeping the two statements equal (options (b) and (c) of D1):

- The server builds the read from the same helpers the snapshot uses (`_visible_claims_where`, `readable_story_filters`, the identity predicate, the subject rule), not from new SQL of its own.
- A parity test runs the snapshot's visibility matrix (another member's personal story, another author's draft, mixed evidence, an admirer, a disputed identity, a confirmed identity, the subject) and asserts that the read's number and names equal what `compute_world_view` yields for the same caller. The test fails if either side changes alone.
- The end-to-end check compares the card with the "Suggested from stories" part of People & Places in the running app.

### D3: Shape of the read

`GET /api/world/v1/legacies/{legacy_id}/waiting`, operation name `getWaiting`, marked experimental.

```json
{
  "viewer": { "role": "advocate", "can_review": true },
  "details": {
    "count": 4,
    "newest_at": "2026-11-29T18:02:11Z",
    "sample": [
      { "id": "…", "type": "person", "name": "Aunt Rose" },
      { "id": "…", "type": "place", "name": "The lake house" },
      { "id": "…", "type": "object", "name": "Her recipe tin" }
    ]
  }
}
```

- `viewer` is the snapshot's viewer object, so a client decides nothing from a role.
- `sample` holds at most three details, most recently gathered first, then by name. Newest first makes the card change as stories arrive; alphabetical would show the same three names until someone marks them.
- `newest_at` is the gathering time of the newest waiting detail, null when none. The web app uses it to order legacies and for "Not now" (D6).
- `count` is returned even though the card states no number (Open Question 3). The API reports; each surface decides what to say. A house could draw four empty frames.
- A member who cannot review receives `can_review: false`, a count of zero and an empty sample. Members below `advocate` cannot see `proposed` claims at all, so nothing is disclosed.
- Refusals are the shared ones: 401 without a session, 403 for a non-member or a legacy that does not exist.
- `Cache-Control: private, no-cache`. No ETag and no cursor: the body is a few hundred bytes and there is nothing to resume.
- **Read-only.** The operation writes nothing, so there is no `note_change` call and nothing for the change-log tripwire to see. A test asserts that the legacy's head does not move and that an open stream receives no event.
- Hidden changes are not signalled because every field is computed from what the caller can see now; nothing in the response depends on the change-log version.

Under D1 (c) the same object is returned per legacy, in a list, with the legacy's identifier and name added.

### D4: Asking for many legacies

For D1 (b):

- The web app takes the legacies from the list Overview already loads. It skips entries whose `current_user_role` is `admirer`. This is a hint that saves requests, never a grant: what is shown depends only on the read's own `can_review`, and a wrong hint costs one request or one visit's delay.
- It asks for at most 24 legacies, newest created first (the list's order). One query per legacy, each with its own cache entry; the browser limits how many run at once.
- A request that fails is retried once (the app default) and then that legacy is left out. No error is shown; the card is an invitation, and a missing invitation is harmless.
- The card lists the three legacies whose waiting details are newest and offers "Show more" for the rest.
- A member who can review in more than 24 legacies has the rest left unchecked. This is stated in the `overview-waiting` spec. D1 (c) is the remedy if such members appear.

For D1 (a) the cap would be six and the hint is needed for the same reason. For D1 (c) there is no fan-out; the server orders and caps the list.

### D5: Staying fresh without a stream

- The answers are treated as stale after 60 seconds. Returning to Overview, or to the browser tab, asks again for stale entries (TanStack Query's mount and focus refetch).
- When a review action settles anywhere in the app, that legacy's entry is marked stale at once, so the card is right when the member comes back from the legacy page.
- No timer and no `EventSource`. A stream per legacy would exceed the four-per-user limit at five legacies, would take streams away from the People & Places tab that needs them, and would cost the server a view digest per subscriber per wake-up for a card that is glanced at.
- The worst case is a card that still lists a legacy another member finished reviewing less than a minute ago, or while the tab stayed in front. Following it lands on the section as it then is: confirmed details, and no line about details further down (D7).

### D6: The card

Proposal Open Questions 3 to 7, as decided.

- **Placement:** main column, directly below `StoryPromptCard`, above My Legacies.
- **Nothing to show:** the component renders nothing while loading, on failure, when nothing is waiting, and when every entry is put away. No skeleton: most visits have nothing to show, and a skeleton that resolves to nothing is noise.
- **An entry:** the legacy's picture and name; up to three detail names from `sample`, followed by "and others" when `count` exceeds them; the link "Take a look"; and "Not now". No number is shown.
- **Link target:** `/legacy/{id}?tab=details`, the section as every member opens it (D7).
- **"Not now":** remembered on the device, per signed-in user and legacy, as the `newest_at` and `count` seen at that moment. The entry stays hidden while the read reports nothing newer and nothing more. This is interface state like the saved theme, not knowledge and not World app state. It does not follow the member to another device; Open Question 7 (c) is the alternative, at one more request per legacy.
- **Accessibility:** a labelled section with a heading; each link and each "Not now" names its legacy for assistive technology; everything is reachable by keyboard.
- **Words:** no `claim`, `dispute` or `entity`; the copy approved in Open Question 4.

### D7: Arriving at People & Places

Proposal Open Question 8. The owner chose neither option offered: People & Places shows what is already confirmed first, followed by the details that still need feedback.

- **Two parts.** The section splits the main list it already derives from the snapshot by the status of each detail's identity claim: "Confirmed", then "Suggested from stories". Each part keeps today's grouping by kind and order by name. A part with nothing in it is not drawn, heading included. "Marked as not right" stays the collapsed group at the end. No API change.
- **Paging.** Each part pages 50 at a time on its own. With one shared page counter, the second part would sit behind "Show more" in any legacy with more than 50 confirmed details.
- **Reaching the second part.** When both parts are present and the member can review, one line at the top reads "Some details further down haven't been looked at yet." with the link "Go to them". The link moves the page and keyboard focus to the second part's heading. It states no number.
- **The card's link** is the plain section address. The member lands at the top, as the owner chose, and is one step from what the card named. No URL parameter is added.
- **Marking.** "Looks right" moves a detail from the second part to the first. The confirmation message with Undo stays where it is, as it does today when "Not right" moves a detail out of the list.
- **Every visit.** The order is the section's layout whenever it is opened, not a mode entered from the card. That is this design's reading of the decision; it gives members one layout to learn.
- **Members who cannot review** receive confirmed details only, so they see one part and no line, as today.

Set aside by the owner:

- **A narrowed view** (option (a)): the link opens the section filtered to suggested details, with "Show everything".
- **No change to the section** (option (b)). In a legacy with 300 details, four suggested ones can sit on any of six pages of an alphabetical list.
- **For the landing:** scrolling the card's link straight to the second part, and landing at the top with no line.

### D8: Room for the question engine

- **API.** The response's `details` object gains a sibling, `questions`, with the same three facts: how many are open for the caller, when the newest appeared, and a few to show. Adding a field is not a breaking change under the `0.x` contract. If the question engine instead ships its own per-legacy summary, the web hook merges the two.
- **Web.** The hook returns, per legacy, a list of waiting items tagged by kind. Today there is one kind (`details`); `questions` becomes a second line in the same entry with its own link. The card component does not know where an item came from.
- **Specs.** `overview-waiting` owns the card and `world-waiting` owns the read; the question engine adds requirements to both instead of creating a parallel card.
- **Story prompt.** Whether the card and the story prompt merge is a question for that change, when the prompt itself is being rebuilt.
- **Tone.** The calm-presentation rule in `overview-waiting` applies to anything that joins the card.

Under D1 (a) none of this carries over: questions would need their own fan-out.

### Observability

- Span `world.waiting.read` with `legacy_id`, `can_review` and `count`.
- Metric `core_api_world_waiting_duration_seconds` (histogram).
- Log event `world.waiting.served` with `legacy_id`, `user_id`, `can_review` and `count`. Detail names are never logged.
- The existing request log fields (`path`, `status`, `latency_ms`) show how many of these an Overview visit makes.

## Risks / Trade-offs

- [The read and the legacy page drift apart, so the card names something the page does not offer] → Shared helpers, the parity test in D2, and the end-to-end comparison. The definition is deliberately narrow: one predicate, one status.
- [Overview adds a burst of requests on every visit] → Each is an access check plus one or two small queries; legacies marked `admirer` are skipped; the fan-out is capped at 24; duration is a metric. D1 (c) is the remedy if it matters.
- [The card repeats itself over details no one can judge] → "Not now" hides an entry until something newer is gathered; there is no badge and no count.
- [A count in the API invites a later surface to show a score] → The `overview-waiting` calm rule binds the web app, and the brief's eighth principle binds every surface.
- [Detail names appear on Overview, outside the legacy page] → They are shown to the same member under the same visibility rule, and only for legacies where that member can review.
- [The card appears after the page has drawn and pushes My Legacies down] → It sits below the story prompt, the responses are small, and on a return visit the cached answer is drawn at once.
- ["Not now" does not follow the member across devices] → Accepted for this change; Open Question 7 (c) is the alternative.
- [The role hint from the legacy list is out of date] → The list is refetched with Overview; a hint never grants anything, and the read decides.
- [The card is briefly out of date] → Arriving to find nothing left shows the section with its confirmed details and no line about details further down; nothing looks broken (D7).
- [In a legacy with many confirmed details the suggested ones sit far down the page] → Each part pages on its own, so they are always on the page, and the line at the top links to them (D7).
- [Reordering a section that shipped this week unsettles reviewers, and "Looks right" now moves a detail away from the pointer] → The confirmation message with Undo stays in place; "Not right" already moves a detail out of the list. The existing component tests and Playwright scenarios are updated, not rewritten.
- [`world-api-foundation` is not archived, so `world-snapshot` and `world-contract` are not living specs yet] → This change adds two new capabilities and one added requirement to `legacy-knowledge-review`; it modifies nothing in flight, so the order of archiving does not matter.

## Migration Plan

No data changes: no table, column, migration or backfill, so there is no data rollback to plan.

1. Ship the waiting read's service function with its parity tests. Nothing calls it.
2. Ship the route with the regenerated contract and client types, the SDK call and the guide section. Nothing in the web app calls it yet.
3. Ship the two-part order in People & Places. It stands on its own.
4. Ship the web hook, then the card on Overview.

**Rollback:** revert the Overview PR to remove the card. The read can stay; it is additive and marked experimental. The two-part order can stay or be reverted on its own; it touches no data. Reverting the route PR also reverts the contract and the types, which CI checks together.

## Open Questions

Deferrable; none changes the specs or the task breakdown.

- Should `getWaiting` accept a time so an app can ask only for what is new since the member last looked? The "New" label's `details.last-seen` document would supply it.
- Should "Not now" move to World app state once a second app (the Memory House) wants to honor it?
- Should JSON responses be compressed at nginx? This matters more under D1 (a); `world-api-foundation` already lists it as the first lever for snapshot size.
