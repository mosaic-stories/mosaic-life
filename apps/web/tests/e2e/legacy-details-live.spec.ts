import { test, expect, type Page, type Route } from '@playwright/test';
import { makeEntity, makeWorld, type Entity } from '../../src/features/knowledge/testing';
import { globPath, worldPaths } from '../../src/sdk/world/testing';

/**
 * People & Places stays current while it is open.
 *
 * The API is mocked at the network layer. The event stream is a response with
 * `Content-Type: text/event-stream` that carries one event and then ends, so the
 * browser's EventSource reconnects; a long `retry:` keeps it from doing so
 * during the test. Ending a stream also makes the SDK sync once (its error
 * path), so this test shows that a changed snapshot reaches the page without a
 * reload, not that the event alone caused the sync; the unit tests separate the
 * two with a fake EventSource.
 */

const LEGACY_ID = 'legacy-1';
const MEMBER_EMAIL = 'maya@example.com';

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

const rosa = () => makeEntity({}, [{ id: 'claim-rosa' }]);
const mill = () =>
  makeEntity({ id: 'node-mill', type: 'place', name: 'Mill Street', created_at: '2026-11-20T10:00:00Z' }, [
    { id: 'claim-mill', evidence: [{ story_id: 'story-3', role: 'mentions' }] },
  ]);

async function mockApp(page: Page, world: { entities: Entity[] }) {
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    (route) => json(route, { detail: 'not mocked' }, 404),
  );
  await page.route('**/api/me', (route) =>
    json(route, { id: 'user-1', email: MEMBER_EMAIL, name: 'Maya Lee' }),
  );
  await page.route('**/api/auth/providers', (route) =>
    json(route, { active: 'google', providers: ['google'] }),
  );
  await page.route(`**/api/legacies/${LEGACY_ID}`, (route) =>
    json(route, {
      id: LEGACY_ID,
      name: 'Margaret Ellis',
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
          email: MEMBER_EMAIL,
          name: 'Maya Lee',
          username: 'maya',
          role: 'advocate',
          joined_at: '2025-01-01T00:00:00Z',
        },
      ],
    }),
  );
  await page.route('**/api/stories/**', (route) => json(route, []));
  await page.route(`**/api/legacies/${LEGACY_ID}/profile`, (route) => json(route, null));
  await page.route(globPath(worldPaths.snapshot) + '*', (route) =>
    json(route, makeWorld(world.entities)),
  );

  // The member's private "last seen" document: they were here on 10 November.
  const meta = { key: 'details.last-seen', scope: 'me', version: 1, updated_at: '2026-11-29T00:00:00Z' };
  await page.route(globPath(worldPaths.myState), (route) =>
    route.request().method() === 'PUT'
      ? json(route, meta)
      : json(route, { ...meta, value: '2026-11-10T00:00:00Z' }),
  );
}

test.describe('People & Places live updates', () => {
  test('a stream event and a changed snapshot show a new detail without a reload', async ({ page }) => {
    const world = { entities: [rosa()] };
    await mockApp(page, world);

    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    const streams: string[] = [];
    await page.route(globPath(worldPaths.events) + '*', async (route) => {
      streams.push(route.request().url());
      await gate;
      await route.fulfill({
        status: 200,
        contentType: 'text/event-stream',
        headers: { 'Cache-Control': 'no-cache' },
        body: 'retry: 3600000\nid: cursor-2\nevent: claim.proposed\ndata: {"ref":{"kind":"claim","id":"claim-mill"}}\n\n',
      });
    });

    await page.goto(`/legacy/${LEGACY_ID}?tab=details`);
    await expect(page.getByTestId('detail-card').filter({ hasText: 'Aunt Rosa' })).toBeVisible();
    await expect.poll(() => streams.length).toBe(1);
    expect(streams[0]).toContain('include=disputed');
    await expect(page.getByText('Mill Street')).toHaveCount(0);

    // A story saved elsewhere produces a new place; the stream says so.
    world.entities = [rosa(), mill()];
    release();

    const added = page.getByTestId('detail-card').filter({ hasText: 'Mill Street' });
    await expect(added).toBeVisible();
    await expect(added).toContainText('Suggested from');
    // It was gathered after the member's last visit, so it carries the quiet label.
    await expect(added.getByText('New', { exact: true })).toBeVisible();
    await expect(
      page.getByTestId('detail-card').filter({ hasText: 'Aunt Rosa' }).getByText('New', { exact: true }),
    ).toHaveCount(0);
  });
});
