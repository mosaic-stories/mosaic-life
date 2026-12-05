import { test, expect, type Page, type Route } from '@playwright/test';
import { makeEntity, makeWorld, STORIES, type Entity } from '../../src/features/knowledge/testing';
import { globPath, worldPaths } from '../../src/sdk/world/testing';

/**
 * Overview's card of gathered details waiting to be looked at.
 *
 * The API is mocked at the network layer: the signed-in member, the legacy
 * list, the waiting read and the World snapshot of the legacy page.
 */

const LEGACY_ID = 'legacy-1';
const LEGACY_NAME = 'Margaret Ellis';

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

const detail = (id: string, type: 'person' | 'place', name: string, claim = {}): Entity =>
  makeEntity({ id: `node-${id}`, type, name }, [
    { id: `claim-${id}`, evidence: [{ story_id: 'story-1', role: 'mentions' }], ...claim },
  ]);

const legacy = {
  id: LEGACY_ID,
  name: LEGACY_NAME,
  birth_date: '1940-01-01',
  death_date: '2020-01-01',
  biography: null,
  visibility: 'private',
  created_by: 'user-2',
  created_at: '2025-01-01T00:00:00Z',
  updated_at: '2025-01-01T00:00:00Z',
  story_count: 0,
  current_user_role: 'advocate',
  members: [
    {
      user_id: 'user-1',
      email: 'maya@example.com',
      name: 'Maya Lee',
      username: 'maya',
      role: 'advocate',
      joined_at: '2025-01-01T00:00:00Z',
    },
  ],
};

/** A legacy with one confirmed detail and two suggested ones; the card names the suggested. */
const ENTITIES = [
  detail('1', 'place', 'Mill Street', { status: 'confirmed', confirmed_by: ['u2'] }),
  detail('2', 'person', 'Aunt Rosa'),
  detail('3', 'place', 'the lake house'),
];

async function mockApp(page: Page, { waiting }: { waiting: boolean }) {
  // Anything not mocked below answers 404 instead of reaching a real backend.
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    (route) => json(route, { detail: 'not mocked' }, 404),
  );
  await page.route('**/api/me', (route) =>
    json(route, { id: 'user-1', email: 'maya@example.com', name: 'Maya Lee' }),
  );
  await page.route('**/api/auth/providers', (route) =>
    json(route, { active: 'google', providers: ['google'] }),
  );
  await page.route('**/api/legacies/?scope=*', (route) =>
    json(route, { items: [legacy], counts: { all: 1, created: 0, connected: 1 } }),
  );
  await page.route('**/api/stories/?scope=*', (route) =>
    json(route, { items: [], counts: { all: 0, mine: 0, shared: 0 } }),
  );
  await page.route((url) => url.pathname === '/api/activity/feed', (route) =>
    json(route, { items: [], next_cursor: null, has_more: false }),
  );
  await page.route((url) => url.pathname === '/api/favorites', (route) =>
    json(route, { items: [], total: 0 }),
  );
  await page.route(`**/api/legacies/${LEGACY_ID}`, (route) => json(route, legacy));
  await page.route('**/api/stories/**', (route) => json(route, []));
  await page.route(`**/api/legacies/${LEGACY_ID}/profile`, (route) => json(route, null));

  await page.route(globPath(worldPaths.waiting) + '*', (route) =>
    json(route, {
      viewer: { role: 'advocate', can_review: true },
      details: waiting
        ? {
            count: 2,
            newest_at: '2026-11-20T10:00:00Z',
            sample: [
              { id: 'node-2', type: 'person', name: 'Aunt Rosa' },
              { id: 'node-3', type: 'place', name: 'the lake house' },
            ],
          }
        : { count: 0, newest_at: null, sample: [] },
    }),
  );
  // The one question Overview asks, for the legacy the member contributes to.
  await page.route(globPath(worldPaths.questions) + '*', (route) =>
    json(route, {
      viewer: { role: 'advocate', can_review: true },
      questions: [
        {
          id: 'q_starter',
          lens: null,
          kind: 'starter',
          text: 'What made Margaret laugh?',
          gap: null,
          answer_with: ['story', 'conversation'],
        },
      ],
      has_more: false,
    }),
  );
  await page.route(globPath(worldPaths.snapshot) + '*', (route) =>
    json(route, makeWorld(ENTITIES, { stories: STORIES })),
  );
}

const card = (page: Page) => page.getByRole('region', { name: 'Gathered from stories' });

test.describe('Overview: gathered details', () => {
  test('lists a legacy with the names of its details and no number', async ({ page }) => {
    await mockApp(page, { waiting: true });
    await page.goto('/my/overview');

    await expect(card(page)).toBeVisible();
    await expect(card(page)).toContainText(`${LEGACY_NAME}: Aunt Rosa and the lake house`);
    await expect(card(page).getByRole('button', { name: `Not now for ${LEGACY_NAME}` })).toBeVisible();
    expect(await card(page).innerText()).not.toMatch(/\d/);
  });

  test('"Take a look" opens People & Places, and its line leads to the same names', async ({ page }) => {
    await mockApp(page, { waiting: true });
    await page.goto('/my/overview');

    await card(page).getByRole('link', { name: `Take a look at ${LEGACY_NAME}` }).click();
    // The link names the waiting details so the section can reveal them.
    await expect(page).toHaveURL(
      new RegExp(`/legacy/${LEGACY_ID}\\?tab=details&waiting=node-2%2Cnode-3$`),
    );
    // Confirmed first, at the top.
    await expect(page.getByRole('region', { name: 'Confirmed' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Confirmed' }).getByRole('heading', { name: 'Mill Street' })).toBeVisible();

    await page.getByRole('link', { name: 'Go to them' }).click();
    await expect(page.getByRole('heading', { name: 'Suggested from stories' })).toBeFocused();
    const suggested = page.getByRole('region', { name: 'Suggested from stories' });
    await expect(suggested.getByRole('heading', { name: 'Aunt Rosa' })).toBeVisible();
    await expect(suggested.getByRole('heading', { name: 'the lake house' })).toBeVisible();
  });

  test('with nothing waiting there is no card and no word that the member is finished', async ({ page }) => {
    await mockApp(page, { waiting: false });
    await page.goto('/my/overview');

    await expect(page.getByRole('heading', { name: 'My Legacies' })).toBeVisible();
    await expect(page.getByText(LEGACY_NAME).first()).toBeVisible();
    await expect(card(page)).toHaveCount(0);
    await expect(page.getByRole('heading', { name: 'Gathered from stories' })).toHaveCount(0);
    expect(await page.locator('body').innerText()).not.toMatch(
      /caught up|all done|finished|nothing (left|waiting|to review)|no details/i,
    );
  });

  test('shows one question for the legacy', async ({ page }) => {
    await mockApp(page, { waiting: true });
    await page.goto('/my/overview');

    const question = page.getByRole('region', { name: `A question about ${LEGACY_NAME}` });
    await expect(question).toContainText('What made Margaret laugh?');
    await expect(card(page)).toBeVisible();
  });

  test('no navigation item carries a badge or a count', async ({ page }) => {
    await mockApp(page, { waiting: true });
    for (const viewport of [
      { width: 1280, height: 800 },
      { width: 375, height: 812 },
    ]) {
      await page.setViewportSize(viewport);
      await page.goto('/my/overview');
      await expect(card(page)).toBeVisible();

      // Header, sidebar and bottom bar: navigation landmarks and the header.
      const bars = page.locator('header, nav, aside');
      expect(await bars.count()).toBeGreaterThan(0);
      for (const text of await bars.allInnerTexts()) expect(text).not.toMatch(/\d/);
      await expect(page.locator('nav [role="status"], nav [data-badge], nav [class*="badge" i]')).toHaveCount(0);
      await expect(page.locator('nav [aria-label]').evaluateAll((els) =>
        els.map((el) => el.getAttribute('aria-label') ?? '').filter((label) => /\d/.test(label)),
      )).resolves.toEqual([]);
    }
  });

  test('at 375 pixels wide the page does not scroll sideways', async ({ page }) => {
    await mockApp(page, { waiting: true });
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto('/my/overview');
    await expect(card(page)).toBeVisible();

    const widths = await page.evaluate(() => ({
      viewport: window.innerWidth,
      document: document.documentElement.scrollWidth,
    }));
    expect(widths.document).toBeLessThanOrEqual(widths.viewport + 1);
  });
});
