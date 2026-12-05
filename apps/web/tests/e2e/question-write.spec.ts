import { test, expect, type Page, type Request, type Route } from '@playwright/test';
import { makeWorld } from '../../src/features/knowledge/testing';
import { globPath, worldPaths } from '../../src/sdk/world/testing';

/**
 * "Write about it" on the legacy page's question card.
 *
 * Choosing it only opens the edit page seeded with the question: no story is
 * created and no answer is recorded until the member types. The first input
 * creates the draft and records the answer once.
 *
 * The API is mocked at the network layer.
 */

const LEGACY_ID = 'legacy-1';
const STORY_ID = 'story-new';
const QUESTION = 'What made Margaret laugh?';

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
  title: 'Laughter',
  content: `> ${QUESTION}\n\nLaughter`,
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

interface Writes {
  creates: Request[];
  answers: { url: string; body: unknown }[];
}

async function mockApp(page: Page): Promise<Writes> {
  const writes: Writes = { creates: [], answers: [] };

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
  await page.route((url) => url.pathname === '/api/stories/', (route) => {
    if (route.request().method() === 'POST') {
      writes.creates.push(route.request());
      return json(route, story, 201);
    }
    return json(route, []);
  });
  await page.route(`**/api/stories/${STORY_ID}/edit-session/close`, (route) => json(route, {}));

  await page.route(globPath(worldPaths.snapshot) + '*', (route) => json(route, makeWorld([])));
  await page.route(globPath(worldPaths.questions) + '*', (route) =>
    json(route, {
      viewer: { role: 'advocate', can_review: true },
      questions: [
        {
          id: 'q_starter',
          lens: null,
          kind: 'starter',
          text: QUESTION,
          gap: null,
          answer_with: ['story', 'conversation'],
        },
      ],
      has_more: false,
    }),
  );
  await page.route(globPath(worldPaths.questionResponse), (route) => {
    const request = route.request();
    if (request.method() !== 'PUT') return json(route, { detail: 'not mocked' }, 404);
    writes.answers.push({ url: request.url(), body: request.postDataJSON() });
    return json(route, {
      question_id: 'q_starter',
      response: 'answered',
      story_id: STORY_ID,
      conversation_id: null,
      updated_at: '2026-12-05T00:00:00Z',
    });
  });
  return writes;
}

test.describe('Writing about a question', () => {
  test('nothing is written until the first input, then the draft and the answer are recorded once', async ({
    page,
  }) => {
    const writes = await mockApp(page);

    await page.goto(`/legacy/${LEGACY_ID}`);
    const card = page.getByRole('region', { name: 'A question about Margaret Ellis' });
    await expect(card.getByText(QUESTION)).toBeVisible();
    await card.getByRole('button', { name: 'Write about it' }).click();

    // The edit page is open, seeded with the question, and nothing was written.
    await expect(page).toHaveURL(new RegExp(`/legacy/${LEGACY_ID}/story/new$`));
    await expect(page.getByText(QUESTION)).toBeVisible();
    await page.waitForTimeout(1500);
    expect(writes.creates).toHaveLength(0);
    expect(writes.answers).toHaveLength(0);

    // Leaving without typing writes nothing either.
    await page.getByRole('button', { name: 'Back' }).click();
    await expect(page).toHaveURL(new RegExp(`/legacy/${LEGACY_ID}$`));
    expect(writes.creates).toHaveLength(0);
    expect(writes.answers).toHaveLength(0);

    // Typing creates the draft, and the answer is recorded with its story.
    await page.getByRole('region', { name: 'A question about Margaret Ellis' })
      .getByRole('button', { name: 'Write about it' })
      .click();
    await page.getByLabel('Story title').fill('Laughter');

    await expect.poll(() => writes.answers.length).toBe(1);
    expect(writes.creates).toHaveLength(1);
    expect(writes.answers[0]!.url).toContain('/questions/q_starter/response');
    expect(writes.answers[0]!.body).toEqual({ response: 'answered', story_id: STORY_ID });

    // Later input autosaves the story but never records the answer again.
    await page.getByLabel('Story title').fill('Laughter, and more');
    await page.waitForTimeout(1800);
    expect(writes.answers).toHaveLength(1);
  });
});
