import { test, expect, type Page, type Route } from '@playwright/test';
import { makeWorld } from '../../src/features/knowledge/testing';
import {
  globPath,
  worldAttachmentWithMediaFixture,
  worldMediaFixture,
  worldPaths,
  worldStoryAudienceFixture,
} from '../../src/sdk/world/testing';

/**
 * The pages a story was written from, at phone width.
 *
 * A captured draft has two source pages. They are folded above the text behind
 * "Show the pages"; opening them and then a transcription must not make the
 * page scroll sideways, even when a transcription has a very long unbroken run
 * of text. The API is mocked at the network layer.
 */

test.use({ viewport: { width: 390, height: 844 } });

const LEGACY_ID = 'legacy-1';
const STORY_ID = 'story-1';
const PAGE_ONE = '33333333-3333-4333-8333-333333333333';
const PAGE_TWO = '55555555-5555-4555-8555-555555555555';

const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
  'base64',
);

const LONG_RUN = 'Dearestmotherandfatherwritingtoyoufromafaraway'.repeat(8);
const TRANSCRIPTION = `Dear Anna,\n\nWe arrived safely. ${LONG_RUN}\n\nYours always,\nHenry`;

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
  title: 'A letter from Henry',
  content: 'Henry wrote to his mother when he arrived.',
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

async function mockApp(page: Page) {
  const sources = [PAGE_ONE, PAGE_TWO].map((id, position) =>
    worldAttachmentWithMediaFixture({
      role: 'source',
      position,
      media: worldMediaFixture({ id, filename: `page-${position + 1}.png`, content_type: 'image/png' }),
    }),
  );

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

  await page.route(globPath(worldPaths.snapshot) + '*', (route) => json(route, makeWorld([])));
  await page.route(globPath(worldPaths.questions) + '*', (route) =>
    json(route, { viewer: { role: 'advocate', can_review: true }, questions: [], has_more: false }),
  );
  await page.route(globPath(worldPaths.mediaContent) + '*', (route) =>
    route.fulfill({ status: 200, contentType: 'image/png', body: PNG }),
  );
  await page.route(globPath(worldPaths.storyAttachments) + '*', (route) =>
    json(route, { attachments: sources }),
  );
  await page.route(globPath(worldPaths.storyAudience) + '*', (route) =>
    json(route, worldStoryAudienceFixture({ story_id: STORY_ID, visibility: 'personal' })),
  );
  await page.route(globPath(worldPaths.derivedTexts), (route) =>
    json(route, [
      {
        id: 'd-1',
        kind: 'transcription',
        language: 'en',
        text: TRANSCRIPTION,
        segments: null,
        model: 'test-model',
        requested_by_user_id: 'user-1',
        created_at: '2026-12-05T00:00:00Z',
      },
    ]),
  );
}

async function noHorizontalOverflow(page: Page) {
  const { scrollWidth, innerWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(scrollWidth).toBeLessThanOrEqual(innerWidth);
}

test.describe('Source pages on the edit page', () => {
  test('fold above the text on a phone, open to the pages and a transcription, and never scroll sideways', async ({
    page,
  }) => {
    await mockApp(page);
    await page.goto(`/legacy/${LEGACY_ID}/story/${STORY_ID}/edit`);

    const show = page.getByRole('button', { name: 'Show the pages' });
    await expect(show).toBeVisible();
    await expect(show).toHaveAttribute('aria-expanded', 'false');
    await expect(page.getByTestId('source-item')).toHaveCount(0);
    await noHorizontalOverflow(page);

    await show.click();
    await expect(page.getByTestId('source-item')).toHaveCount(2);
    await expect(page.getByRole('img', { name: 'Page 1' })).toBeVisible();
    await noHorizontalOverflow(page);

    await page.getByRole('button', { name: 'Read the transcription' }).first().click();
    await expect(page.getByTestId('transcription-text')).toContainText('Dear Anna,');
    await noHorizontalOverflow(page);
  });
});
