## Context

See proposal.md for motivation. The facts that shape the approach:

- **One config drives three navigations.** `SECTIONS` in `apps/web/src/lib/navigation.ts` feeds the desktop `SectionSwitcher` in the header, the mobile `BottomTabBar` (a tab with sub-items opens `MobileNavSheet`), and the sidebars in `MyMosaicLayout` and `ExploreLayout`. All three show only to signed-in members.
- **One section is left after the removals.** A switcher with one option and a tab bar with one tab are what the change has to resolve.
- **The router already has a catch-all.** `path: '*'` redirects to `/`, and `/` sends a signed-in member to `/my/overview` and a visitor to the public home page, which carries the Explore Legacies grid.
- **The legacy page selects a section from the URL.** `?tab=media` opens the real `MediaSection`.
- **The gallery is mock for every legacy.** `MediaGallery.tsx` reads `lib/mockData.ts` and falls back to the first sample legacy for any id. Four components link real media items to it: `RecentActivitySection`, `SidebarActivity`, `FavoritesSection`, `SidebarFavorites`.
- **Crawler listings are code.** `services/core-api/app/routes/seo.py` builds the sitemap and robots rules; `tests/routes/test_seo.py` asserts `/community` is present.
- **Two components are unreachable.** Nothing imports `components/MyLegacies.tsx`, which is the only user of `components/SearchBar.tsx` and its fabricated results.

## Goals / Non-Goals

**Goals:**

- Nothing reachable in the app or advertised to crawlers is mock.
- The shell reads as designed for one section, not as a three-section shell with two missing.
- No backend contract, schema or dependency change.

**Non-Goals:**

- Moving the My Mosaic sidebar into the header, or any other layout redesign.
- Renaming Conversations or reconciling it with its page title (seed 03 item 4).
- Server-side redirects for the retired URLs.

## Decisions

### 1. Navigation with one section (owner selected Option A on 2026-11-29)

**Option A: flatten (selected).** The section model goes away; the navigation config is the five My Mosaic destinations.

- Desktop: the centered switcher becomes one My Mosaic link, active on `/my/*`. It stays because legacy, story and settings pages have no sidebar and need a labelled way back.
- Mobile: the bottom bar lists the five destinations directly. `MobileNavSheet` is deleted. Five items is the usual ceiling for a bottom bar, and every destination becomes one tap instead of two.
- Cost: `BottomTabBar` and `SectionSwitcher` are rewritten (about 100 lines between them) with their tests.

**Option B: keep the section model with one entry.** Config-only change. The desktop header shows a one-option segmented control and mobile shows one tab that opens a sheet. Least code, but it leaves the shell looking unfinished, which is what this change exists to fix.

**Option C: no header navigation on desktop.** Mobile as in A; on desktop the logo is the only way back to Overview. Cleanest header, but the route back from a legacy page is implicit.

A second section, if one returns, reintroduces a switcher in its own change.

### 2. Retired URLs use the existing catch-all; only the gallery gets an explicit redirect

Deleting the routes for `/community`, `/explore/*` and `/my/personal` is enough: the catch-all already sends them to `/`. Tests pin the behavior so a later router change cannot turn them into error pages.

- *Alternative: an explicit redirect per path.* More lines for the same result.
- *Alternative: nginx 301s.* Better for search engines, but it adds deploy surface. Deferred (see Open Questions).

The gallery differs because it has a meaningful target and real inbound links: `/legacy/:legacyId/gallery` redirects to `/legacy/:legacyId?tab=media`. The redirect is not wrapped in `ProtectedRoute`; the legacy page already enforces access.

### 3. Media links go straight to the Media section

The four components build `/legacy/{id}?tab=media` themselves and do not rely on the redirect. The redirect exists for bookmarks.

### 4. Mock code is deleted, not flagged

Owner decision for Community (2026-11-29), applied to the other mocks for the same reason: the code is presentational with hardcoded data, a flag would keep it compiled and tested for no user, and git history keeps it. Deleted: `features/community/`, `pages/Explore*Page.tsx`, `routes/ExploreLayout.tsx`, `pages/PersonalPage.tsx`, `features/media/components/MediaGallery.tsx` and its export in `features/media/index.ts`, `lib/mockData.ts`, `components/SearchBar.tsx`, `components/MyLegacies.tsx` and its test.

### 5. What stays

`GET /api/legacies/explore`, `useExploreLegacies`, the public home grid, `explore` in the reserved usernames, `features/user-search` (people search lives under Conversations), and `MediaGalleryHeader` (used by the real `MediaSection`).

### 6. Public copy

- How It Works loses the whole Community section and its data and types in `howItWorksData.ts`. The Digital Twin goes too (proposal question 3): its entry in `personaDetails`, and the "Use The Digital Twin" row and the closing tip's mention in `AIPersonasSection.tsx`. The other persona copy is left for seed 04.
- The footer loses the Community link and the Explore Legacies link. The second goes because it navigates to `/`, which for a signed-in member is Overview. The rest of the footer belongs to seed 03's footer slice.

### 7. Crawler listings

Drop `/community` from the sitemap's static pages and from the robots `Allow` lines. No `Disallow` is added: it would stop crawlers from seeing that the page is gone.

### 8. Observability

No new spans, metrics or log fields; the change adds no server operation. The existing `legacy.explore` log line is unchanged.

### 9. PR sizing

The 400-line target is read here as added plus modified lines. Three of the four PRs are mostly whole-file deletions (about 950 lines for Community, 400 for the gallery and 700 for the unreachable search); each lists its deleted files in the description so review is of what remains.

## Risks / Trade-offs

- [Signed-in members lose the only entry labelled Explore] → Nothing was behind it. Public legacies stay reachable by link and from the signed-out home page; production had one public legacy on 2026-11-29.
- ["Conversations" may clip in a five-item bar at 375 px] → A Playwright check at 375 × 812 is part of the mobile task; reduce label size or truncate there. The label is not renamed in this change.
- [Search engines may keep `/community` indexed for a while] → It resolves to home. Server-side redirects can follow if Search Console shows it matters.
- [Deleting `SearchBar` removes the only global search UI in the tree] → It was unreachable and returned invented results. People search remains under Conversations.
- [Two of the four PRs touch `navigation.ts` and its tests in sequence] → Accepted so Community can ship alone if the rest is delayed.

## Migration Plan

No data migration. Each PR deploys through the normal release path (`develop` to staging, `main` to production). Rollback is a revert of the PR; nothing is persisted and no flag or environment value changes.

## Open Questions

- Whether `/community` and `/explore` need server-side 301s in `apps/web/nginx.conf`. This can be answered after release from Search Console data and does not change the specs or tasks here.
