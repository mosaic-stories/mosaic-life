import { test, expect, type Page, type Route } from '@playwright/test';
import { makeWorld } from '../../src/features/knowledge/testing';
import {
  globPath,
  worldAttachmentWithMediaFixture,
  worldAudienceFileFixture,
  worldMediaFixture,
  worldPaths,
  worldStoryAudienceFixture,
} from '../../src/sdk/world/testing';

/**
 * Who can see a story, at phone width.
 *
 * An existing private draft holds one photo that already sits in another
 * legacy's gallery. The page says only the author can see it and names that
 * gallery. Choosing a visibility that reaches other people shows the named
 * audiences and the whole file before anything is saved.
 *
 * The API is mocked at the network layer.
 */

test.use({ viewport: { width: 390, height: 844 } });

const LEGACY_ID = 'legacy-1';
const STORY_ID = 'story-1';
const MEDIA_ID = '33333333-3333-4333-8333-333333333333';
const FILENAME = 'porch.png';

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
  story_count: 1,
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
  title: 'The porch',
  content: 'We sat out here every evening.',
  visibility: 'personal',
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

const GALLERY_LEGACY = { legacy_id: '66666666-6666-4666-8666-666666666666', legacy_name: 'Karen Ellis' };
const file = worldAudienceFileFixture({
  media_id: MEDIA_ID,
  filename: FILENAME,
  content_type: 'image/png',
  in_gallery: true,
  gallery_audiences: [GALLERY_LEGACY],
});

interface Calls {
  audienceAsked: (string | null)[];
  storyWrites: number;
}

async function mockApp(page: Page): Promise<Calls> {
  const calls: Calls = { audienceAsked: [], storyWrites: 0 };
  const media = worldMediaFixture({
    id: MEDIA_ID,
    filename: FILENAME,
    content_type: 'image/png',
    in_gallery: true,
  });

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
  await page.route(`**/api/stories/${STORY_ID}`, (route) => {
    if (route.request().method() === 'PUT') calls.storyWrites += 1;
    return json(route, story);
  });
  await page.route(`**/api/stories/${STORY_ID}/edit-session/close`, (route) => json(route, {}));

  await page.route(globPath(worldPaths.snapshot) + '*', (route) => json(route, makeWorld([])));
  await page.route(globPath(worldPaths.questions) + '*', (route) =>
    json(route, { viewer: { role: 'advocate', can_review: true }, questions: [], has_more: false }),
  );
  await page.route(globPath(worldPaths.mediaContent) + '*', (route) =>
    route.fulfill({ status: 200, contentType: 'image/png', body: PNG }),
  );
  await page.route(globPath(worldPaths.storyAttachments) + '*', (route) =>
    json(route, { attachments: [worldAttachmentWithMediaFixture({ media })] }),
  );

  // The preview: personal reaches nobody; a private story reaches two legacies,
  // one of them through a link.
  await page.route(globPath(worldPaths.storyAudience) + '*', (route) => {
    const visibility = new URL(route.request().url()).searchParams.get('visibility');
    calls.audienceAsked.push(visibility);
    if (visibility === 'private') {
      return json(
        route,
        worldStoryAudienceFixture({
          story_id: STORY_ID,
          visibility: 'private',
          only_you: true,
          audiences: [
            {
              legacy_id: LEGACY_ID,
              legacy_name: 'Margaret Ellis',
              via: 'story_legacy',
              member_count: 3,
            },
            {
              legacy_id: GALLERY_LEGACY.legacy_id,
              legacy_name: 'Karen Ellis',
              via: 'link',
              via_legacy_id: LEGACY_ID,
              member_count: 5,
            },
          ],
          files: [file],
          audience_version: 'v-private',
        }),
      );
    }
    return json(
      route,
      worldStoryAudienceFixture({
        story_id: STORY_ID,
        visibility: 'personal',
        only_you: true,
        files: [file],
        audience_version: 'v-personal',
      }),
    );
  });

  return calls;
}

async function noHorizontalOverflow(page: Page) {
  const { scrollWidth, innerWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(scrollWidth).toBeLessThanOrEqual(innerWidth);
}

test.describe('Who can see a story', () => {
  test('a private draft says only you can see it and names the gallery its photo is in', async ({
    page,
  }) => {
    await mockApp(page);
    await page.goto(`/legacy/${LEGACY_ID}/story/${STORY_ID}/edit`);

    const panel = page.getByRole('region', { name: 'Who can see this' });
    await expect(panel.getByText('Only you can see this')).toBeVisible();
    const gallery = panel.getByTestId('gallery-audiences');
    await expect(gallery).toContainText(FILENAME);
    await expect(gallery).toContainText(
      'This photo is already in Karen Ellis’s gallery, so its members can see it.',
    );
    await expect(panel.getByTestId('audience-summary')).toHaveCount(0);
    await noHorizontalOverflow(page);
  });

  test('choosing a sharing visibility shows the named audiences and whole files before anything is saved', async ({
    page,
  }) => {
    const calls = await mockApp(page);
    await page.goto(`/legacy/${LEGACY_ID}/story/${STORY_ID}/edit`);
    const panel = page.getByRole('region', { name: 'Who can see this' });
    await expect(panel.getByText('Only you can see this')).toBeVisible();

    const pill = page.getByRole('button', { name: 'Members Only' });
    const box = await pill.boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(44);
    await pill.click();

    const who = panel.getByRole('list', { name: 'Who can see this story' });
    await expect(who).toContainText('Margaret Ellis');
    await expect(who).toContainText('3 members');
    await expect(who).toContainText('Karen Ellis');
    await expect(who).toContainText('through a link from Margaret Ellis');
    await expect(panel.getByRole('list', { name: 'Files they could open' })).toContainText(
      `${FILENAME} (illustration)`,
    );
    expect(calls.audienceAsked).toContain('private');

    // Nothing has been saved yet (autosave waits 1.2s), and the page still fits.
    expect(calls.storyWrites).toBe(0);
    await noHorizontalOverflow(page);
    await panel.scrollIntoViewIfNeeded();
    await noHorizontalOverflow(page);
  });
});
