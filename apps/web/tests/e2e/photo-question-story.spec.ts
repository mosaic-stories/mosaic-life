import { test, expect, type Page, type Route } from '@playwright/test';
import { makeWorld } from '../../src/features/knowledge/testing';
import {
  globPath,
  worldAttachmentFixture,
  worldAttachmentWithMediaFixture,
  worldMediaDetailFixture,
  worldMediaFixture,
  worldPaths,
} from '../../src/sdk/world/testing';

/**
 * Telling the story of a photo from a photo question.
 *
 * The question card opens the edit page with the photo in router state. The
 * photo shows among the story's photos as "Not attached yet" and nothing is
 * written until the member types. The first input creates the draft, attaches
 * the photo as an illustration, then records the answer. A photo removed before
 * typing is never attached, and a failed attach keeps the draft and offers a
 * retry. The API is mocked at the network layer.
 */

const LEGACY_ID = 'legacy-1';
const STORY_ID = 'story-new';
const MEDIA_ID = '55555555-5555-4555-8555-555555555555';
const QUESTION_ID = 'q_photo';
const QUOTE = 'Do you know the story behind this photo?';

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
  attachBodies: unknown[];
}

async function mockApp(page: Page, options: { failAttach?: () => boolean } = {}): Promise<Calls> {
  const calls: Calls = { order: [], attachBodies: [] };
  let attached = false;
  const media = worldMediaFixture({ id: MEDIA_ID, filename: 'porch.png', content_type: 'image/png' });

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

  await page.route(globPath(worldPaths.snapshot) + '*', (route) => json(route, makeWorld([])));
  await page.route(globPath(worldPaths.questions) + '*', (route) =>
    json(route, { viewer: { role: 'advocate', can_review: true }, questions: [], has_more: false }),
  );
  await page.route(globPath(worldPaths.questionResponse), (route) => {
    if (route.request().method() !== 'PUT') return json(route, { detail: 'not mocked' }, 404);
    calls.order.push('PUT question response');
    return json(route, {
      question_id: QUESTION_ID,
      response: 'answered',
      story_id: STORY_ID,
      conversation_id: null,
      updated_at: '2026-12-05T00:00:00Z',
    });
  });
  await page.route(globPath(worldPaths.mediaContent) + '*', (route) =>
    route.fulfill({ status: 200, contentType: 'image/png', body: PNG }),
  );
  await page.route(globPath(worldPaths.media), (route) =>
    json(route, worldMediaDetailFixture({ ...media, caption: 'Karen on the porch' })),
  );
  await page.route(globPath(worldPaths.storyAttachments) + '*', (route) => {
    if (route.request().method() !== 'GET') return json(route, { detail: 'not mocked' }, 404);
    return json(route, {
      attachments: attached ? [worldAttachmentWithMediaFixture({ media })] : [],
    });
  });
  await page.route(globPath(worldPaths.storyAttachment), (route) => {
    const request = route.request();
    if (request.method() !== 'PUT') return json(route, { detail: 'not mocked' }, 404);
    if (options.failAttach?.()) return json(route, { detail: 'nope' }, 500);
    calls.order.push('PUT attachMedia');
    calls.attachBodies.push(request.postDataJSON());
    attached = true;
    return json(route, worldAttachmentFixture({ media_id: MEDIA_ID }));
  });

  return calls;
}

/** Open the new-story page the way the question card does: client-side, with router state. */
async function openFromPhotoCard(page: Page) {
  await page.goto('/about');
  await page.evaluate(
    ({ path, state }) => {
      window.history.pushState({ usr: state, key: 'photo-card', idx: 1 }, '', path);
      window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state }));
    },
    {
      path: `/legacy/${LEGACY_ID}/story/new`,
      state: { seedQuote: QUOTE, questionId: QUESTION_ID, attachMediaIds: [MEDIA_ID] },
    },
  );
  const strip = page.getByRole('region', { name: 'Story photos' });
  await expect(strip).toBeVisible();
  return strip;
}

test.describe('Tell the story of a photo', () => {
  test('shows the photo unattached, writes nothing until typing, then attaches and answers', async ({
    page,
  }) => {
    const calls = await mockApp(page);
    const strip = await openFromPhotoCard(page);

    await expect(strip.getByRole('img', { name: 'Karen on the porch' })).toBeVisible();
    await expect(strip.getByText('Not attached yet')).toBeVisible();
    await expect(page.getByText(QUOTE)).toBeVisible();

    // No write before the first input.
    await page.waitForTimeout(500);
    expect(calls.order).toEqual([]);

    await page.getByLabel('Story title').fill('The porch');

    await expect(strip.getByText('Not attached yet')).toHaveCount(0);
    await expect(page).toHaveURL(new RegExp(`/legacy/${LEGACY_ID}/story/${STORY_ID}/edit$`));
    await expect(strip.getByRole('img', { name: 'porch.png' })).toBeVisible();
    expect(calls.order).toEqual([
      'POST story (create draft)',
      'PUT attachMedia',
      'PUT question response',
    ]);
    expect(calls.attachBodies).toEqual([{ role: 'illustration' }]);
  });

  test('a photo removed before typing is not attached', async ({ page }) => {
    const calls = await mockApp(page);
    const strip = await openFromPhotoCard(page);

    await strip.getByRole('button', { name: 'Remove photo Karen on the porch' }).click();
    await expect(strip.getByText('Not attached yet')).toHaveCount(0);

    await page.getByLabel('Story title').fill('The porch');
    await expect(page).toHaveURL(new RegExp(`/story/${STORY_ID}/edit$`));
    expect(calls.order).toEqual(['POST story (create draft)', 'PUT question response']);
  });

  test('a failed attach keeps the draft and text, and Try again attaches the photo', async ({
    page,
  }) => {
    let fail = true;
    const calls = await mockApp(page, { failAttach: () => fail });
    const strip = await openFromPhotoCard(page);

    await page.getByLabel('Story title').fill('The porch');

    await expect(strip.getByText(/Couldn.t add this photo/)).toBeVisible();
    await expect(page.getByLabel('Story title')).toHaveValue('The porch');
    expect(calls.order).toContain('POST story (create draft)');
    expect(calls.order).not.toContain('PUT attachMedia');

    fail = false;
    await strip.getByRole('button', { name: 'Try again' }).click();

    await expect(strip.getByText(/Couldn.t add this photo/)).toHaveCount(0);
    await expect(strip.getByRole('img', { name: 'porch.png' })).toBeVisible();
    expect(calls.order.filter((entry) => entry === 'PUT attachMedia')).toHaveLength(1);
    await expect(page.getByLabel('Story title')).toHaveValue('The porch');
  });
});
