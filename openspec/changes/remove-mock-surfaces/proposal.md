## Why

The web app is about to be shown to a broader group, and several surfaces reachable from primary navigation are mock data or placeholders: the Community tab (invented groups and member counts, including a grief-support circle a visitor appears to have already joined), the four Explore pages, the Personal page, and a media gallery route that shows hardcoded photos when a member opens a real favorite. The July 2026 UI review recorded these as its third headline finding ([`00-review-summary.md`](../../../docs/design/2026-07-ui-review/00-review-summary.md) §C, seed [`03-navigation-ia.md`](../../../docs/design/2026-07-ui-review/specs/03-navigation-ia.md)); the owner decided on 2026-11-29 to remove both tabs rather than finish or hide them.

## What Changes

- **BREAKING (UI)**: remove the Community section. Delete `features/community`, its route, the How It Works "Community" section, the footer link, and the `/community` entries in the sitemap and robots rules.
- Remove "The Digital Twin" from the How It Works persona copy (open question 3).
- **BREAKING (UI)**: remove the Explore section. Delete the four stub pages and `ExploreLayout`. The public home page keeps its Explore Legacies grid, and `GET /api/legacies/explore` and `useExploreLegacies` stay.
- Remove the Personal placeholder from the My Mosaic sidebar and routes.
- Replace the mock gallery at `/legacy/:legacyId/gallery` with a redirect to the legacy's real Media section, and point media items in activity and favorites at that section.
- Reshape the signed-in navigation for a single section (design decision 1): one My Mosaic link in the desktop header and the five My Mosaic destinations directly in the mobile bottom bar.
- Delete code that only served the mocks: `lib/mockData.ts`, and the unreachable `components/SearchBar.tsx` and `components/MyLegacies.tsx` with their fabricated search results.
- Retired URLs (`/community`, `/explore/*`, `/my/personal`) land on home, not an error page.

## Capabilities

### New Capabilities

- `app-navigation`: which destinations the web app offers from its header, sidebar, mobile bar and footer; where retired URLs resolve; where media items in activity and favorites lead; and which routes the sitemap and robots rules list.

### Modified Capabilities

None. `legacy-access` already governs which legacies are eligible for explore results, and that API behavior does not change.

## Non-goals

- Building a real Community feature or a real Explore section. Explore returns with phase 4 of the sharing roadmap or when public content justifies it.
- A signed-in page for browsing public legacies. The API stays; only the signed-out home page calls it.
- The rest of seed 03: the People / AI Conversations split, the in-app footer, dead social icons and the hardcoded year, and progressive disclosure on hubs.
- Any knowledge-layer surface in place of the removed tabs (for example a "waiting for you" review card on Overview). That is a follow-on change once this one lands.
- Changing `GET /api/legacies/explore`, reserved usernames, or any schema.

## Open Questions

Decided by the owner on 2026-11-29: Community is deleted, not flagged (seed 03 Q1); no Explore tabs ship for the MVP (Q2); whether Explore is public is moot (Q5).

1. **Navigation with one section.** Design decision 1 offers three shapes. Recommendation: Option A (single My Mosaic link on desktop, five destinations in the mobile bottom bar).
   → Decision: Option A (owner, 2026-11-29).
2. **Personal.** The page is a one-sentence placeholder and seed 03 PR 1 removes it, but no decision was recorded. Recommendation: remove it here.
   → Decision: Remove it here (owner, 2026-11-29).
3. **How It Works persona copy.** The same page describes "The Reporter" and "The Digital Twin"; the shipped personas are biographer, friend, colleague and family (`services/core-api/app/config/personas.yaml`), and the platform brief rules out speaking in the person's voice. Fix that here, or leave it to a copy change under seed 04? Recommendation: leave the rewrite to seed 04, but remove the Digital Twin card in this change because it promises something the product will not do.
   → Decision: Remove the Digital Twin card and its two mentions in this change; the rest of the persona copy, including "The Reporter", waits for seed 04 (owner, 2026-11-29).

## Impact

- **Web** (`apps/web`): `lib/navigation.ts`, `routes/index.tsx`, `routes/ExploreLayout.tsx`, `components/navigation/*`, `components/header/AppHeader.tsx`, `components/Footer.tsx`, `pages/Explore*Page.tsx`, `pages/PersonalPage.tsx`, `pages/HowItWorks/*`, `features/community/*`, `features/media/components/MediaGallery.tsx`, `lib/mockData.ts`, the four activity and favorites components that link to the gallery, and their tests. Roughly 2,000 lines deleted.
- **API** (`services/core-api`): `routes/seo.py` and `tests/routes/test_seo.py` only. No endpoint, schema or migration changes.
- **Docs**: seed 03 gets its Q1, Q2 and Q5 decision lines recorded. `CLAUDE.md` does not name these tabs.
- **Operations**: none. No flags, environment variables or infrastructure.
