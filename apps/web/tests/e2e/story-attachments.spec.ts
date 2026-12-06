import { test, expect, type Page, type Route } from '@playwright/test';
import { makeWorld } from '../../src/features/knowledge/testing';
import {
  globPath,
  worldAttachmentFixture,
  worldAttachmentWithMediaFixture,
  worldMediaFixture,
  worldMediaUploadFixture,
  worldPaths,
} from '../../src/sdk/world/testing';

/**
 * Photos on the story edit page.
 *
 * Adding a photo to a story that does not exist yet is the story's first input:
 * the draft is created first, then the photo goes through the upload sequence
 * (start upload, PUT to the presigned address, confirm, attach). Removing it
 * sends the detach and the thumbnail leaves the strip.
 *
 * The API and the storage address are mocked at the network layer.
 */

const LEGACY_ID = 'legacy-1';
const STORY_ID = 'story-new';
const MEDIA_ID = '33333333-3333-4333-8333-333333333333';
const FILENAME = 'porch.png';
// The preview server's CSP only allows this storage origin in connect-src.
const UPLOAD_HOST = 'https://s3.m5.build-it.xyz';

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
      email: 'maya@example.com',
      name: 'Maya Lee',
      username: 'maya',
      role: 'advocate',
      joined_at: '2025-01-01T00:00:00Z',
    },
  ],
};

const story = {
  id: STORY_ID,
  legacies: [{ legacy_id: LEGACY_ID, legacy_name: legacy.name, role: 'primary', position: 0 }],
  author_id: 'user-1',
  author_name: 'Maya Lee',
  author_username: 'maya',
  author_avatar_url: null,
  author_email: 'maya@example.com',
  title: 'Untitled',
  content: '',
  visibility: 'private',
  status: 'draft',
  version_count: null,
  has_draft: null,
  source_conversation_id: null,
  source_story: null,
  grown_from_responses: [],
  created_at: '2026-12-05T00:00:00Z',
  updated_at: '2026-12-05T00:00:00Z',
  favorite_count: 0,
  response_count: 0,
  reaction_heart_count: 0,
  reaction_candle_count: 0,
  reaction_smile_count: 0,
  my_reactions: [],
};

interface Calls {
  /** Every write in the order the browser sent it. */
  order: string[];
  uploadBody: { contentType: string; sizeBytes: number; filename: string; gallery?: boolean }[];
  putHeaders: Record<string, string>[];
  attachBodies: unknown[];
}

async function mockApp(page: Page): Promise<Calls> {
  const calls: Calls = { order: [], uploadBody: [], putHeaders: [], attachBodies: [] };
  let attached = false;

  const media = worldMediaFixture({
    id: MEDIA_ID,
    filename: FILENAME,
    content_type: 'image/png',
    size_bytes: PNG.length,
  });

  // Anything not mocked below is a 404, so a stray call is visible.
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
  await page.route(`**/api/legacies/${LEGACY_ID}`, (route) => json(route, legacy));
  await page.route(`**/api/legacies/${LEGACY_ID}/profile`, (route) => json(route, null));

  // The legacy API: draft create, autosave, read.
  await page.route('**/api/stories/**', (route) => json(route, []));
  await page.route(`**/api/stories/${STORY_ID}`, (route) => json(route, story));
  await page.route(`**/api/stories/${STORY_ID}/edit-session/close`, (route) => json(route, {}));
  await page.route((url) => url.pathname === '/api/stories/', (route) => {
    if (route.request().method() === 'POST') {
      calls.order.push('POST story (create draft)');
      return json(route, story, 201);
    }
    return json(route, []);
  });

  // World API: snapshot, questions, and the media and attachment writes.
  await page.route(globPath(worldPaths.snapshot) + '*', (route) => json(route, makeWorld([])));
  await page.route(globPath(worldPaths.questions) + '*', (route) =>
    json(route, { viewer: { role: 'advocate', can_review: true }, questions: [], has_more: false }),
  );
  await page.route(globPath(worldPaths.mediaContent) + '*', (route) =>
    route.fulfill({ status: 200, contentType: 'image/png', body: PNG }),
  );
  await page.route(globPath(worldPaths.mediaUploads), (route) => {
    const request = route.request();
    if (request.method() !== 'POST') return json(route, { detail: 'not mocked' }, 404);
    calls.order.push('POST createMediaUpload');
    calls.uploadBody.push(request.postDataJSON());
    return json(
      route,
      worldMediaUploadFixture({
        media_id: MEDIA_ID,
        upload_url: `${UPLOAD_HOST}/bucket/${MEDIA_ID}?sig=abc`,
        upload_headers: { 'Content-Type': 'image/png' },
      }),
      201,
    );
  });
  await page.route(globPath(worldPaths.mediaConfirm), (route) => {
    if (route.request().method() !== 'POST') return json(route, { detail: 'not mocked' }, 404);
    calls.order.push('POST confirmMediaUpload');
    return json(route, media);
  });
  await page.route(globPath(worldPaths.storyAttachments) + '*', (route) => {
    if (route.request().method() !== 'GET') return json(route, { detail: 'not mocked' }, 404);
    return json(route, {
      attachments: attached ? [worldAttachmentWithMediaFixture({ media })] : [],
    });
  });
  await page.route(globPath(worldPaths.storyAttachment), (route) => {
    const request = route.request();
    if (request.method() === 'PUT') {
      calls.order.push('PUT attachMedia');
      calls.attachBodies.push(request.postDataJSON());
      attached = true;
      return json(route, worldAttachmentFixture({ media_id: MEDIA_ID }));
    }
    if (request.method() === 'DELETE') {
      calls.order.push('DELETE detachMedia');
      attached = false;
      return route.fulfill({ status: 204 });
    }
    return json(route, { detail: 'not mocked' }, 404);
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
    calls.order.push('PUT presigned upload');
    calls.putHeaders.push(request.headers());
    return route.fulfill({ status: 200, headers: cors, body: '' });
  });

  return calls;
}

test.describe('Photos on a story', () => {
  test('adding a photo creates the draft first, then uploads and attaches; removing detaches', async ({
    page,
  }) => {
    const calls = await mockApp(page);

    await page.goto(`/legacy/${LEGACY_ID}/story/new`);
    const strip = page.getByRole('region', { name: 'Story photos' });
    await expect(strip.getByRole('button', { name: 'Add photos' })).toBeVisible();

    // Nothing is written until the first input.
    await page.waitForTimeout(500);
    expect(calls.order).toEqual([]);

    // Choose a photo through the (hidden) file input.
    await strip.getByTestId('attachment-file-input').setInputFiles({
      name: FILENAME,
      mimeType: 'image/png',
      buffer: PNG,
    });

    // The photo appears in the strip, under its remove control.
    const remove = strip.getByRole('button', { name: `Remove photo ${FILENAME}` });
    await expect(remove).toBeVisible();
    await expect(strip.getByRole('img', { name: FILENAME })).toBeVisible();

    // The draft came first, then the upload sequence in order.
    expect(calls.order).toEqual([
      'POST story (create draft)',
      'POST createMediaUpload',
      'PUT presigned upload',
      'POST confirmMediaUpload',
      'PUT attachMedia',
    ]);
    expect(calls.uploadBody[0]).toMatchObject({
      filename: FILENAME,
      content_type: 'image/png',
      size_bytes: PNG.length,
      gallery: false,
    });
    expect(calls.putHeaders[0]!['content-type']).toBe('image/png');
    expect(calls.attachBodies[0]).toEqual({ role: 'illustration' });

    // Removing the photo detaches it and the thumbnail goes.
    await remove.click();
    await expect(strip.getByRole('img', { name: FILENAME })).toHaveCount(0);
    await expect(remove).toHaveCount(0);
    expect(calls.order.at(-1)).toBe('DELETE detachMedia');
    expect(calls.order.filter((entry) => entry === 'DELETE detachMedia')).toHaveLength(1);
  });
});
