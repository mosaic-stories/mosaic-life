import { test, expect, type Page, type Route } from '@playwright/test';
import { makeWorld } from '../../src/features/knowledge/testing';
import {
  globPath,
  worldMediaFixture,
  worldMediaUploadFixture,
  worldPaths,
} from '../../src/sdk/world/testing';

/**
 * Adding several photos to a legacy's gallery at once.
 *
 * Three files chosen together each go through the upload sequence (start
 * upload with `gallery: true`, PUT to the presigned address, confirm). Each row
 * ends as "Added", and the gallery list is read again after the confirms.
 *
 * The API and the storage address are mocked at the network layer.
 */

const LEGACY_ID = 'legacy-1';
const MEMBER_EMAIL = 'maya@example.com';
// The preview server's CSP only allows this storage origin in connect-src.
const UPLOAD_HOST = 'https://s3.m5.build-it.xyz';
const FILENAMES = ['porch.png', 'garden.png', 'kitchen.png'];

// A valid 1x1 PNG.
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
  'base64',
);

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

const legacy = {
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
};

interface Calls {
  creates: { filename: string; gallery?: boolean }[];
  puts: string[];
  confirms: string[];
  /** Times the gallery list was read. */
  listReads: number;
}

async function mockApp(page: Page): Promise<Calls> {
  const calls: Calls = { creates: [], puts: [], confirms: [], listReads: 0 };
  const ids = new Map<string, string>();

  // Anything not mocked below is a 404, so a stray call is visible.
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
  await page.route(`**/api/legacies/${LEGACY_ID}`, (route) => json(route, legacy));
  await page.route(`**/api/legacies/${LEGACY_ID}/profile`, (route) => json(route, null));
  await page.route('**/api/stories/**', (route) => json(route, []));
  await page.route(globPath(worldPaths.snapshot) + '*', (route) => json(route, makeWorld([])));

  // The gallery list: empty until every photo is confirmed.
  await page.route(
    (url) => url.pathname === '/api/media/',
    (route) => {
      calls.listReads += 1;
      return json(route, []);
    },
  );
  await page.route('**/api/favorites/**', (route) => json(route, { favorites: {} }));

  await page.route(globPath(worldPaths.mediaUploads), (route) => {
    const request = route.request();
    if (request.method() !== 'POST') return json(route, { detail: 'not mocked' }, 404);
    const body = request.postDataJSON() as { filename: string; gallery?: boolean };
    calls.creates.push(body);
    const mediaId = `00000000-0000-4000-8000-00000000000${calls.creates.length}`;
    ids.set(mediaId, body.filename);
    return json(
      route,
      worldMediaUploadFixture({
        media_id: mediaId,
        upload_url: `${UPLOAD_HOST}/bucket/${mediaId}?sig=abc`,
        upload_headers: { 'Content-Type': 'image/png' },
      }),
      201,
    );
  });
  await page.route(globPath(worldPaths.mediaConfirm), (route) => {
    if (route.request().method() !== 'POST') return json(route, { detail: 'not mocked' }, 404);
    const mediaId = route.request().url().split('/media/')[1]!.split('/')[0]!;
    calls.confirms.push(mediaId);
    return json(
      route,
      worldMediaFixture({ id: mediaId, filename: ids.get(mediaId), content_type: 'image/png' }),
    );
  });

  // The presigned storage address. A cross-origin PUT is preflighted, so answer
  // OPTIONS as storage would.
  const cors = {
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'PUT, OPTIONS',
    'access-control-allow-headers': '*',
  };
  await page.route(`${UPLOAD_HOST}/**`, (route) => {
    const request = route.request();
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    calls.puts.push(request.url());
    return route.fulfill({ status: 200, headers: cors, body: '' });
  });

  return calls;
}

test.describe('Bulk photo upload', () => {
  test('three photos chosen together are each stored and listed as added', async ({ page }) => {
    const calls = await mockApp(page);

    await page.goto(`/legacy/${LEGACY_ID}?tab=media`);
    await page.getByRole('button', { name: /upload/i }).first().click();

    const input = page.getByLabel('Photo files');
    await expect(input).toBeAttached();
    const readsBefore = calls.listReads;
    await input.setInputFiles(
      FILENAMES.map((name) => ({ name, mimeType: 'image/png', buffer: PNG })),
    );

    // Every file ends as "Added", and the batch is summarised in one status line.
    const rows = page.getByRole('list', { name: 'Photos being added' }).getByRole('listitem');
    await expect(rows).toHaveCount(3);
    for (const name of FILENAMES) {
      await expect(rows.filter({ hasText: name })).toContainText('Added');
    }
    await expect(page.getByRole('status')).toContainText('All of your photos are added.');

    // Each file started a gallery upload, was sent to storage, then confirmed.
    expect(calls.creates.map((c) => c.filename).sort()).toEqual([...FILENAMES].sort());
    expect(calls.creates.every((c) => c.gallery === true)).toBe(true);
    expect(calls.puts).toHaveLength(3);
    expect(calls.confirms).toHaveLength(3);

    // The gallery list was read again after the confirms.
    await expect.poll(() => calls.listReads).toBeGreaterThan(readsBefore);
  });
});
