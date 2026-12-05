import { test, expect } from '@playwright/test';
import type { Page } from '@playwright/test';

const destinations = [
  { label: 'Overview', path: '/my/overview' },
  { label: 'Legacies', path: '/my/legacies' },
  { label: 'Stories', path: '/my/stories' },
  { label: 'Media', path: '/my/media' },
  { label: 'Conversations', path: '/my/conversations' },
];

async function mockApi(page: Page, signedIn: boolean) {
  // Registered first so the specific routes below win.
  await page.route((url) => url.pathname.startsWith('/api/'), (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route('**/api/legacies/?scope=*', (route) =>
    route.fulfill({ json: { items: [], counts: { all: 0, created: 0, connected: 0 } } }),
  );
  await page.route('**/api/stories/?scope=*', (route) =>
    route.fulfill({ json: { items: [], counts: { all: 0, mine: 0, shared: 0 } } }),
  );
  await page.route((url) => url.pathname === '/api/activity/feed', (route) =>
    route.fulfill({ json: { items: [], next_cursor: null, has_more: false } }),
  );
  await page.route((url) => url.pathname === '/api/favorites', (route) =>
    route.fulfill({ json: { items: [], total: 0 } }),
  );
  await page.route('**/api/auth/providers', (route) =>
    route.fulfill({ json: { active: 'google', providers: ['google'] } }),
  );
  await page.route('**/api/me', (route) =>
    signedIn
      ? route.fulfill({ json: { id: 'user-1', email: 'maya@example.com', name: 'Maya Lee' } })
      : route.fulfill({ status: 401, json: { detail: 'Unauthorized' } }),
  );
}

test.describe('Navigation', () => {
  for (const viewport of [
    { width: 375, height: 812 },
    { width: 360, height: 800 },
  ]) {
    test(`mobile bottom bar lists five destinations that fit a ${viewport.width} px phone`, async ({ page }) => {
      await mockApi(page, true);
      await page.setViewportSize(viewport);
      await page.goto('/my/overview');

      const bar = page.getByRole('navigation', { name: 'My Mosaic' });
      const links = bar.getByRole('link');
      await expect(links).toHaveCount(5);
      await expect(links).toHaveText(destinations.map((d) => d.label));

      const overflow = await page.evaluate(() => ({
        viewportWidth: window.innerWidth,
        documentScrollWidth: document.documentElement.scrollWidth,
      }));
      expect(overflow.documentScrollWidth).toBeLessThanOrEqual(overflow.viewportWidth + 1);

      // A label is clipped if it is wider than itself or sticks out of its column.
      const clipped = await bar.getByRole('link').evaluateAll((anchors) =>
        anchors
          .filter((a) => {
            const label = a.querySelector('span');
            if (!label) return true;
            const box = label.getBoundingClientRect();
            const column = a.getBoundingClientRect();
            return (
              label.scrollWidth > label.clientWidth ||
              box.left < column.left - 0.5 ||
              box.right > column.right + 0.5
            );
          })
          .map((a) => a.textContent),
      );
      expect(clipped).toEqual([]);

      // Labels keep a gap to both screen edges.
      const edgeGaps = await bar.getByRole('link').evaluateAll((anchors) =>
        anchors.map((a) => {
          const box = a.querySelector('span')!.getBoundingClientRect();
          return { left: box.left, right: window.innerWidth - box.right };
        }),
      );
      for (const gap of edgeGaps) {
        expect(gap.left).toBeGreaterThanOrEqual(4);
        expect(gap.right).toBeGreaterThanOrEqual(4);
      }

      for (const { label, path } of destinations) {
        await bar.getByRole('link', { name: label }).click();
        await expect(page).toHaveURL(new RegExp(`${path}$`));
        await expect(bar.getByRole('link', { name: label })).toHaveAttribute('aria-current', 'page');
      }
    });
  }

  test('desktop header has one My Mosaic link that leads back to Overview', async ({ page }) => {
    await mockApi(page, true);
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto('/settings/profile');

    const header = page.locator('nav').first();
    const link = header.getByRole('link', { name: 'My Mosaic' });
    await expect(link).toBeVisible();
    await expect(header.getByRole('button', { name: /explore/i })).toHaveCount(0);
    await expect(header.getByRole('link', { name: /explore|community/i })).toHaveCount(0);
    await expect(header.getByRole('button', { name: /community/i })).toHaveCount(0);

    await link.click();
    await expect(page).toHaveURL(/\/my\/overview$/);
    await expect(link).toHaveAttribute('aria-current', 'page');
  });

  test('retired URLs show the public home page to a visitor', async ({ page }) => {
    await mockApi(page, false);

    for (const path of ['/explore/legacies', '/community']) {
      await page.goto(path);
      await expect(page).toHaveURL(/\/$/);
      await expect(page.getByRole('heading', { name: 'Explore Legacies' })).toBeVisible();
    }
  });

  test('the old gallery URL opens the legacy Media section', async ({ page }) => {
    await mockApi(page, true);
    await page.route('**/api/legacies/legacy-1', (route) =>
      route.fulfill({
        json: {
          id: 'legacy-1',
          name: 'Margaret Ellis',
          birth_date: '1940-01-01',
          death_date: '2020-01-01',
          biography: null,
          visibility: 'private',
          created_by: 'user-1',
          created_at: '2025-01-01T00:00:00Z',
          updated_at: '2025-01-01T00:00:00Z',
          story_count: 0,
          current_user_role: 'creator',
          members: [],
        },
      }),
    );

    await page.goto('/legacy/legacy-1/gallery');
    await expect(page).toHaveURL(/\/legacy\/legacy-1\?tab=media$/);
    await expect(page.getByRole('heading', { name: 'Media Gallery', level: 2 })).toBeVisible();
    await expect(page.getByText('No photos yet')).toBeVisible();
  });
});
