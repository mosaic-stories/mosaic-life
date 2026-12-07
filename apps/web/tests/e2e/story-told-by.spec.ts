import { test, expect, type Page, type Route } from '@playwright/test';
import { makeWorld } from '../../src/features/knowledge/testing';
import { globPath, worldPaths } from '../../src/sdk/world/testing';

/**
 * Naming who told a story.
 *
 * Maya adds a story about Margaret Ellis, whose legacy has no account for her.
 * On the edit page she names Margaret as the teller and confirms that Margaret
 * knows her words are being kept here; the save carries that choice. The read
 * page and the legacy's story card then say "Told by Margaret Ellis · added by
 * Maya Lee", and the legacy's story list can be filtered by teller.
 *
 * The API is mocked at the network layer; the mock keeps the story the way the
 * server would, so what the edit page saves is what the other pages read.
 */

const LEGACY_ID = 'legacy-1';
const STORY_ID = 'story-1';
const SUBJECT_PERSON_ID = '77777777-7777-4777-8777-777777777777';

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
  story_count: 2,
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

const teller = {
  person_id: SUBJECT_PERSON_ID,
  kind: 'subject',
  name: 'Margaret Ellis',
  user_id: null,
  username: null,
  confirmation: 'knows',
};

const legacies = [{ legacy_id: LEGACY_ID, legacy_name: legacy.name, role: 'primary', position: 0 }];

const author = {
  author_id: 'user-1',
  author_name: 'Maya Lee',
  author_username: 'maya',
  author_avatar_url: null,
};

/** The story the author edits; `teller` is what the server holds. */
const story = {
  id: STORY_ID,
  legacies,
  ...author,
  author_email: 'maya@example.com',
  teller: null as typeof teller | null,
  title: 'The porch',
  content: 'We sat out here every evening.',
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

/** A second story the subject's own words are in, so the list has two tellers. */
function summary(overrides: Record<string, unknown>) {
  return {
    legacies,
    ...author,
    teller: null,
    content_preview: 'A story.',
    visibility: 'private',
    status: 'published',
    shared_from: null,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    favorite_count: 0,
    response_count: 0,
    reaction_heart_count: 0,
    reaction_candle_count: 0,
    reaction_smile_count: 0,
    ...overrides,
  };
}

interface Calls {
  storyWrites: Record<string, unknown>[];
}

async function mockApp(page: Page): Promise<Calls> {
  const calls: Calls = { storyWrites: [] };
  const stored = { ...story };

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

  // The legacy's list: the story being edited (with whatever teller it now has)
  // beside one Maya added that has no teller.
  await page.route(
    (url) => url.pathname === '/api/stories/' && url.searchParams.get('legacy_id') === LEGACY_ID,
    (route) =>
      json(route, [
        summary({
          id: STORY_ID,
          title: stored.title,
          content_preview: stored.content,
          teller: stored.teller,
          created_at: '2026-12-05T00:00:00Z',
        }),
        summary({ id: 'story-2', title: 'The garden', content_preview: 'Tomatoes, mostly.' }),
      ]),
  );
  await page.route(`**/api/stories/${STORY_ID}`, async (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      calls.storyWrites.push(body);
      // Naming the subject sets the teller the way the server would.
      if (body.teller && (body.teller as { kind: string }).kind === 'subject') {
        stored.teller = teller;
      }
      return json(route, {
        id: STORY_ID,
        legacies,
        title: stored.title,
        visibility: stored.visibility,
        created_at: stored.created_at,
        updated_at: stored.updated_at,
        teller: stored.teller,
      });
    }
    return json(route, stored);
  });
  await page.route(`**/api/stories/${STORY_ID}/edit-session/close`, (route) => json(route, {}));
  await page.route(`**/api/stories/${STORY_ID}/evolution/active`, (route) => json(route, null));
  await page.route(`**/api/stories/${STORY_ID}/responses*`, (route) =>
    json(route, { items: [], next_cursor: null, has_more: false }),
  );

  await page.route(globPath(worldPaths.snapshot) + '*', (route) => json(route, makeWorld([])));
  await page.route(globPath(worldPaths.questions) + '*', (route) =>
    json(route, { viewer: { role: 'advocate', can_review: true }, questions: [], has_more: false }),
  );
  await page.route(globPath(worldPaths.storyAttachments) + '*', (route) =>
    json(route, { attachments: [] }),
  );
  await page.route(globPath(worldPaths.storyAudience) + '*', (route) =>
    json(route, {
      story_id: STORY_ID,
      visibility: 'private',
      only_you: false,
      audiences: [],
      files: [],
      audience_version: 'v-private',
    }),
  );

  // Who Maya may name: Margaret (the subject, no account) and herself.
  await page.route(globPath(worldPaths.people) + '*', (route) =>
    json(route, {
      people: [
        { kind: 'subject', name: 'Margaret Ellis', person_id: SUBJECT_PERSON_ID, user_id: null },
        { kind: 'member', name: 'Maya Lee', person_id: null, user_id: 'user-1' },
      ],
    }),
  );

  return calls;
}

test.describe('Told by', () => {
  test('naming the subject as the teller shows on the read page, the story card and the teller filter', async ({
    page,
  }) => {
    const calls = await mockApp(page);

    // Name the subject on the edit page.
    await page.goto(`/legacy/${LEGACY_ID}/story/${STORY_ID}/edit`);
    await page.getByRole('button', { name: 'Told by you' }).click();
    await page.getByRole('menuitem', { name: 'Margaret Ellis' }).click();

    const dialog = page.getByRole('dialog', { name: 'Name Margaret Ellis as the teller?' });
    await expect(dialog).toBeVisible();
    const save = dialog.getByRole('button', { name: 'Name them' });
    await expect(save).toBeDisabled();
    await dialog
      .getByLabel('Margaret Ellis knows their words are being kept here')
      .check();
    await save.click();

    await expect(page.getByRole('button', { name: 'Told by Margaret Ellis' })).toBeVisible();

    // The change is saved on its own (autosave waits a moment), with the confirmation.
    await expect.poll(() => calls.storyWrites.length, { timeout: 10_000 }).toBeGreaterThan(0);
    expect(calls.storyWrites.at(-1)?.teller).toEqual({
      kind: 'subject',
      legacy_id: LEGACY_ID,
      confirmation: 'knows',
    });

    // The read page says who told it and who added it.
    await page.goto(`/legacy/${LEGACY_ID}/story/${STORY_ID}`);
    await expect(page.getByTestId('story-byline')).toHaveText(
      /Told by Margaret Ellis\s*·\s*added by Maya Lee/,
    );

    // So does the story's card in the legacy.
    await page.goto(`/legacy/${LEGACY_ID}`);
    const card = page
      .getByRole('heading', { name: 'The porch' })
      .locator('xpath=ancestor::div[contains(@class, "cursor-pointer")][1]');
    // The card's byline carries the author's avatar initials ahead of the name.
    await expect(card.getByTestId('story-byline')).toHaveText(
      /Told by Margaret Ellis\s*·\s*added by (ML)?\s*Maya Lee/,
    );
    const plain = page.getByRole('heading', { name: 'The garden' });
    await expect(plain).toBeVisible();

    // Two tellers are loaded (Margaret, and Maya for the story with no teller),
    // so the list can be filtered by who told it.
    const filter = page.getByLabel('Told by:');
    await expect(filter.locator('option')).toHaveText(['Everyone', 'Margaret Ellis', 'Maya Lee']);
    await filter.selectOption({ label: 'Margaret Ellis' });
    await expect(page.getByRole('heading', { name: 'The porch' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'The garden' })).toHaveCount(0);
    await filter.selectOption({ label: 'Maya Lee' });
    await expect(page.getByRole('heading', { name: 'The garden' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'The porch' })).toHaveCount(0);
  });
});
