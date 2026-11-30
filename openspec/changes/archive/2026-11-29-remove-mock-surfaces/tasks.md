## 1. Approval

- [x] 1.1 Record the owner's answers to proposal questions 1 to 3 in proposal.md. If an answer differs from the recommendation, update the spec delta, design and tasks to match. Verify with `npx -y @fission-ai/openspec@latest validate remove-mock-surfaces --strict`. *Done 2026-11-29: all three recommendations accepted; the Digital Twin removal is now definite in the spec delta, design decision 6 and task 2.2; strict validation passes.*

## 2. Remove Community (one PR; about 30 lines changed, 950 deleted)

- [x] 2.1 Delete `apps/web/src/features/community/`, the `community` route and its lazy import in `routes/index.tsx`, and the Community entry in `lib/navigation.ts`. Update `lib/navigation.test.ts` and `components/navigation/BottomTabBar.test.tsx` for two sections, and add a router test that `/community` resolves to home for a signed-in member and for a visitor. Verify with those Vitest files.
- [x] 2.2 Remove the Community section from How It Works: `pages/HowItWorks/CommunitySection.tsx`, its use in `index.tsx`, and `CommunityGuideline`, `ExampleCommunity` and `exampleCommunities` in `howItWorksData.ts`. Remove the Digital Twin as well: its `personaDetails` entry, and the "Use The Digital Twin" row and the closing tip's mention in `AIPersonasSection.tsx` (reword the tip so it still reads as a sentence). Add a page test asserting no community section, member counts or "Digital Twin" text render. Verify with that test.
- [x] 2.3 Remove the Community and Explore Legacies links from `components/Footer.tsx` and add a footer test asserting both are absent. Verify with that test.
- [x] 2.4 Drop `/community` from the sitemap page list and the robots `Allow` lines in `services/core-api/app/routes/seo.py`, and change `tests/routes/test_seo.py` to assert it is absent from both. Verify with `uv run pytest tests/routes/test_seo.py` and `just validate-backend`.
- [x] 2.5 Search `apps/web/src` and `services/core-api/app` for remaining references to the removed feature and confirm only ordinary prose uses of the word remain. Verify with `just validate-all` and `npm run test`.

## 3. Remove Explore and Personal, reshape navigation (one PR; about 250 lines changed, 160 deleted)

- [x] 3.1 Delete `pages/Explore{Legacies,Stories,Media,People}Page.tsx`, `routes/ExploreLayout.tsx`, `pages/PersonalPage.tsx`, and their routes and lazy imports. Extend the router test: `/explore`, `/explore/people` and `/my/personal` resolve to home for a signed-in member and for a visitor. Verify with that test and with `pages/PublicHomePage.test.tsx` still passing (the Explore Legacies grid stays).
- [x] 3.2 Replace the section model in `lib/navigation.ts` with the five My Mosaic destinations per design decision 1, point `routes/MyMosaicLayout.tsx` at it, and rewrite `lib/navigation.test.ts`. Verify with that test.
- [x] 3.3 Replace the desktop `SectionSwitcher` with a single My Mosaic link shown to signed-in members and active on `/my/*`. Update `components/header/AppHeader.test.tsx` to cover the link, its active state, and its absence for visitors. Verify with that test.
- [x] 3.4 Rewrite `BottomTabBar` to list the five destinations with an active state, and delete `MobileNavSheet.tsx`. Rewrite `BottomTabBar.test.tsx`. Add a Playwright case (mocking `/api/me` as the existing specs do) at 375 × 812: the bar does not overflow, all five labels are visible, and each item opens its page. Verify with the Vitest file and the Playwright spec.
- [x] 3.5 Verify the PR as a whole with `just validate-frontend`, `npm run test` and `npm run test:e2e`.

## 4. Replace the mock gallery (one PR; about 80 lines changed, 400 deleted)

- [x] 4.1 Replace the `legacy/:legacyId/gallery` route with a redirect to `/legacy/:legacyId?tab=media`. Delete `features/media/components/MediaGallery.tsx`, its export in `features/media/index.ts`, and `lib/mockData.ts`. Add a router test for the redirect. Verify with that test and a search showing no importer of `mockData` remains.
- [x] 4.2 Point media items at `/legacy/{id}?tab=media` in `features/activity/components/RecentActivitySection.tsx`, `components/dashboard/SidebarActivity.tsx`, `features/favorites/components/FavoritesSection.tsx` and `components/dashboard/SidebarFavorites.tsx`. Add or extend a component test for each asserting the destination. Verify with those tests.
- [x] 4.3 Verify the PR as a whole with `just validate-frontend` and `npm run test`.

## 5. Delete the unreachable mock search (one PR; deletions only, about 700 lines)

- [x] 5.1 Delete `components/SearchBar.tsx`, `components/MyLegacies.tsx` and `components/MyLegacies.test.tsx`. Verify with a search showing no importer of either component remains, then `just validate-frontend` and `npm run test`.

## 6. End-to-end verification

- [x] 6.1 Drive the running compose stack and record here what was observed. Signed out: `/community` and `/explore/legacies` show the public home page; How It Works and the footer do not mention Community; `/sitemap.xml` and `/robots.txt` do not list `/community`; the home page still lists public legacies. Signed in at desktop width: the header shows one My Mosaic link, the sidebar lists five destinations, the link returns to Overview from a legacy page, and `/community`, `/explore/people` and `/my/personal` land on Overview. Signed in at 375 px: the bottom bar shows five items and each opens its page. With a legacy that has uploaded media: favorite a photo, open it from Overview favorites and from recent activity, and open `/legacy/{id}/gallery` directly; each shows that legacy's real Media section.

## Validation evidence: group 2, 2026-11-29

- `just validate-all`: backend Ruff, format and MyPy passed; frontend ESLint and TypeScript passed.
- `npm run test` in `apps/web`: 96 files, 577 tests passed. `uv run pytest tests/routes/test_seo.py`: 6 passed.
- New tests: `routes/retiredRoutes.test.tsx` (`/community` resolves to Overview for a member and to the public home page for a visitor), `pages/HowItWorks/HowItWorks.test.tsx`, `components/Footer.test.tsx`, and `test_robots_txt_omits_community`. `routes/index.tsx` now exports `routes` so the router can be tested with a memory router.
- Reference sweep: no hits in `services/core-api/app`. In `apps/web/src` the remaining hits are ordinary prose, the new absence assertions, and the unreachable `SearchBar.tsx` / `MyLegacies.tsx` and Explore stubs that groups 3 and 5 delete.
- Running compose stack, signed out: `http://localhost:5173/community` lands on `/` with the public home page and its Explore Legacies grid; How It Works shows no Community section, member counts or Digital Twin, and lists three personas under "Three Unique Conversation Styles"; the footer's Platform column holds only Create a Legacy and How It Works. After restarting `core-api` (it was serving stale source), `/robots.txt` and `/sitemap.xml` on `localhost:8080` no longer mention `/community`.
- Not driven in the running app: the signed-in redirect to Overview (covered by the router test; part of task 6.1).
- Beyond the task text: `AppHeader.test.tsx` had one assertion that expected a Community button; it now asserts its absence. The persona heading count changed from "Four" to "Three".

## Validation evidence: group 3, 2026-11-29

- `just validate-frontend`: ESLint and TypeScript passed. `npm run test` in `apps/web`: 96 files, 582 tests passed.
- Playwright, whole suite against the compose dev server (`localhost:5173`, temporary config with no preview server): 26 passed, including the four new cases in `tests/e2e/navigation.spec.ts`.
- Retired URLs: `/community`, `/explore`, `/explore/people` and `/my/personal` reach Overview for a member and the public home page for a visitor through the existing catch-all; no route was added (`routes/retiredRoutes.test.tsx`, and the visitor case in Playwright).
- Desktop, signed in with mocked API: the header shows one My Mosaic link beside the logo, marked current under `/my`; from `/settings/profile` it returns to Overview. The sidebar lists Overview, Legacies, Stories, Media and Conversations. Checked by Playwright and by screenshot.
- Mobile, signed in with mocked API, at 375 x 812 and 360 x 800: the bottom bar lists the five destinations, each opens its page in one tap and is marked current, the page does not scroll horizontally, and no label is clipped. Checked by Playwright and by screenshot.
- Bottom bar sizing: labels are 10 px with an 8 px inset on each side of the bar. The first attempt at 11 px left "Conversations" flush against the right edge at 375 px and off-screen at 360 px. It now measures 68.7 px wide with 9.5 px to the edge at 375 px and 8.0 px at 360 px. The 360 px case was added to the spec; the app-navigation requirement names 375 px only.
- Not done: a signed-in session against the real API (the Playwright cases mock `/api/me` and list endpoints); part of task 6.1.

## Validation evidence: group 4, 2026-11-29

- `just validate-frontend`: ESLint and TypeScript passed. `npm run test` in `apps/web`: 96 files, 587 tests passed.
- Playwright, whole suite against the compose dev server (`localhost:5173`, temporary config with no preview server): 27 passed, including the new gallery case.
- Redirect: `/legacy/{id}/gallery` ends on `/legacy/{id}?tab=media` for a member and for a visitor (`routes/retiredRoutes.test.tsx`). The route is no longer wrapped in `ProtectedRoute`; the legacy page enforces access. In Playwright, with a mocked legacy that has no media, the legacy page opens on its "Media Gallery" section and shows the real empty state "No photos yet", not sample photos.
- Links: `legacyMediaPath` in `lib/navigation.ts` is the single definition used by the redirect and the four link sites. `SidebarActivity.test.tsx` and `SidebarFavorites.test.tsx` each gained a case asserting a media item leads to `/legacy/{id}?tab=media`.
- `RecentActivitySection.tsx` and `FavoritesSection.tsx` have no importer anywhere in `apps/web/src`. Their links were repointed for consistency and no test file was written for them. They are unreachable code outside this change's scope.
- Reference sweep: the only remaining `/gallery` hits are the redirect route and its tests; nothing imports `mockData` or `MediaGallery`.
- Not done: a real favorited photo or media activity entry opened against the real API (task 6.1). The local database has no public legacy, so a signed-out check against real data was not possible either.

## Validation evidence: group 5, 2026-11-29

- Importer check before deleting: the only references to `SearchBar` and `MyLegacies` were each other and `MyLegacies.test.tsx`; no barrel export, story or lazy import. After deleting, the sweep finds none.
- Deleted `components/SearchBar.tsx`, `components/MyLegacies.tsx` and `components/MyLegacies.test.tsx` (677 lines). Nothing else changed.
- `just validate-frontend`: ESLint and TypeScript passed. `npm run test` in `apps/web`: 95 files, 586 tests passed (one file and one test fewer, both from the deleted test). Playwright, whole suite against the compose dev server: 27 passed.
- Newly orphaned and left in place: `features/legacy/components/LegacyMultiSelect.tsx` is now referenced only by its re-export in `features/legacy/index.ts` and a stale mock in `StoryReadPage.test.tsx`.

## Validation evidence: task 6.1, signed-out part, 2026-11-29

Driven in the running compose stack on branch `chore/remove-unreachable-search`, which contains groups 2 to 5.

- `localhost:5173/community`, `/explore/legacies` and `/my/personal` each land on `/` and show the public home page. The header holds only the logo and Sign In.
- The home page still has its Explore Legacies section. The local database has no public legacy, so it shows "No legacies to explore yet"; a populated grid was not observed here (covered by `PublicHomePage.test.tsx` and `responsive-overflow.spec.ts`).
- How It Works shows no Community section, member counts or Digital Twin, and lists three personas under "Three Unique Conversation Styles". The footer's Platform column holds only Create a Legacy and How It Works.
- `localhost:8080/robots.txt` and `/sitemap.xml` do not mention `/community`.
- `/legacy/{unknown id}/gallery` redirects to `/legacy/{id}?tab=media` and shows the real "Legacy Not Found" page, not sample photos.
- The signed-in checks could not be driven from the desktop app's browser pane: the app's signed-in address, `https://mosaic.m5.build-it.xyz`, serves its scripts (curl gets 200) but the pane blocks them (`net::ERR_BLOCKED_BY_CLIENT`), and Claude in Chrome was not connected. The owner ran them instead; see the next section.

## Validation evidence: task 6.1, signed-in part, 2026-11-29

Checked by the owner in their own browser, signed in at `https://mosaic.m5.build-it.xyz`, with the compose dev server serving branch `chore/remove-unreachable-search` (groups 2 to 5). The owner reported that all six checks pass; no further detail was given, so the list below is the checklist that was confirmed, not separately observed output.

- Desktop header and sidebar: one My Mosaic link beside the logo; the sidebar lists Overview, Legacies, Stories, Media and Conversations.
- Way back: from a legacy page, the My Mosaic link returns to Overview.
- Retired URLs: `/community`, `/explore/people` and `/my/personal` each land on Overview.
- Mobile bar at 375 px: five items, and each opens its page.
- Favorites and activity: on a legacy with an uploaded photo, the favorited photo opened from Overview favorites and from recent activity shows that legacy's Media section.
- Gallery URL: `/legacy/{id}/gallery` for that legacy opens the same Media section with its real photos.

## Workflow follow-up

- Archive the change with `/opsx:archive` after the last PR merges; this creates the `app-navigation` living spec.
- Mark seed 03 items 1 to 3 and the Personal part of item 6 as done in `docs/design/2026-07-ui-review/specs/03-navigation-ia.md`.
