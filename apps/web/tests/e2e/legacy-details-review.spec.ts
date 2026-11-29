import { test, expect, type Page, type Route } from '@playwright/test';

/**
 * People & Places review on the legacy page.
 *
 * The API is mocked at the network layer (as in the other specs): a small
 * stateful stand-in for /api/world/v1/legacies/{id}/nodes and the review POSTs.
 */

const LEGACY_ID = 'legacy-1';
const MEMBER_EMAIL = 'maya@example.com';

type Mark = 'confirm' | 'dispute' | null;

interface FakeClaim {
  id: string;
  predicate: 'is_a';
  qualifier: null;
  object_node: null;
  object_value: null;
  status: 'proposed' | 'confirmed' | 'disputed';
  source: {
    kind: 'extraction';
    model_id: string;
    confidence: number;
    asserted_at: string;
    asserted_by: null;
  };
  evidence: Array<{ story_id: string; title: string; role: 'mentions' }>;
  confirmed_by?: Array<{ user_id: string; name: string }>;
  my_mark: Mark;
}

interface FakeNode {
  id: string;
  legacy_id: string;
  type: 'person' | 'place';
  name: string;
  can_review: boolean;
  claims: FakeClaim[];
}

function makeFakeNode(
  id: string,
  type: 'person' | 'place',
  name: string,
  overrides: Partial<FakeClaim> = {},
): FakeNode {
  return {
    id: `node-${id}`,
    legacy_id: LEGACY_ID,
    type,
    name,
    can_review: true,
    claims: [
      {
        id: `claim-${id}`,
        predicate: 'is_a',
        qualifier: null,
        object_node: null,
        object_value: null,
        status: 'proposed',
        source: {
          kind: 'extraction',
          model_id: 'model-1',
          confidence: 0.9,
          asserted_at: '2026-11-01T10:00:00Z',
          asserted_by: null,
        },
        evidence: [{ story_id: `story-${id}`, title: `Story about ${name}`, role: 'mentions' }],
        my_mark: null,
        ...overrides,
      },
    ],
  };
}

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

async function mockApp(page: Page, role: 'advocate' | 'admirer', nodes: FakeNode[]) {
  const canReview = role !== 'admirer';
  const state = new Map(nodes.map((n) => [n.id, n]));
  const requests: string[] = [];

  // Anything not mocked below answers 404 instead of reaching a real backend.
  // (A predicate, not a glob: source modules such as /src/lib/api/client.ts
  // would match `**/api/**` when the app runs under the dev server.)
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
      current_user_role: role,
      members: [
        {
          user_id: 'user-1',
          email: MEMBER_EMAIL,
          name: 'Maya Lee',
          username: 'maya',
          role,
          joined_at: '2025-01-01T00:00:00Z',
        },
      ],
    }),
  );
  await page.route('**/api/stories/**', (route) => json(route, []));
  await page.route(`**/api/legacies/${LEGACY_ID}/profile`, (route) => json(route, null));

  await page.route('**/api/world/v1/legacies/*/nodes**', (route) => {
    const status = new URL(route.request().url()).searchParams.get('status');
    const visible = [...state.values()].filter((node) => {
      const disputed = node.claims[0].status === 'disputed';
      if (status === 'disputed') return canReview && disputed;
      return !disputed && (canReview || node.claims[0].status === 'confirmed');
    });
    return json(route, {
      items: visible.map((node) => ({ ...node, can_review: canReview })),
      next_cursor: null,
      has_more: false,
      can_review: canReview,
    });
  });

  await page.route('**/api/world/v1/legacies/*/claims/*/*', (route) => {
    const [claimId, action] = new URL(route.request().url()).pathname
      .split('/claims/')[1]
      .split('/');
    requests.push(`${action} ${claimId}`);
    const claim = [...state.values()].flatMap((n) => n.claims).find((c) => c.id === claimId);
    if (!claim) return json(route, { detail: 'Claim not found' }, 404);
    if (action === 'confirm') {
      claim.status = 'confirmed';
      claim.my_mark = 'confirm';
      claim.confirmed_by = [{ user_id: 'user-1', name: 'Maya Lee' }];
    } else if (action === 'dispute') {
      claim.status = 'disputed';
      claim.my_mark = 'dispute';
      delete claim.confirmed_by;
    } else {
      claim.status = 'proposed';
      claim.my_mark = null;
      delete claim.confirmed_by;
    }
    return json(route, claim);
  });

  return { requests };
}

function card(page: Page, name: string) {
  return page.getByTestId('detail-card').filter({ hasText: name });
}

test.describe('People & Places review', () => {
  test('a reviewer reaches marked details beyond a filtered first page', async ({ page }) => {
    const marked = makeFakeNode('later', 'person', 'Later detail', {
      status: 'disputed', my_mark: 'dispute',
    });
    const api = await mockApp(page, 'advocate', [marked]);
    await page.route('**/api/world/v1/legacies/*/nodes**', (route) => {
      const params = new URL(route.request().url()).searchParams;
      const disputed = params.get('status') === 'disputed';
      const more = disputed && !params.has('cursor');
      // A disputed relationship can be returned even though its identity is
      // not disputed, so the first page contains no visible marked cards.
      return json(route, {
        items: disputed ? (more
          ? [makeFakeNode('filtered', 'person', 'Filtered detail')]
          : [marked]) : [],
        has_more: more,
        next_cursor: more ? 'later-page' : null,
        can_review: true,
      });
    });
    await page.goto(`/legacy/${LEGACY_ID}?tab=details`);
    const group = page.locator('details').filter({ hasText: 'Marked as not right' });
    await group.getByText('Marked as not right').click();
    await expect(group.getByTestId('detail-card')).toHaveCount(0);
    await group.getByRole('button', { name: 'Show more marked details' }).click();
    await expect(card(page, 'Later detail')).toBeVisible();
    await expect(group.getByRole('button', { name: 'Show more marked details' })).toHaveCount(0);
    await group.getByRole('button', { name: 'Withdraw mark: Later detail' }).click();
    await expect.poll(() => api.requests).toEqual(['withdraw claim-later']);
  });

  test('a member marks a detail as right, another as not right, and undoes one', async ({ page }) => {
    const api = await mockApp(page, 'advocate', [
      makeFakeNode('1', 'person', 'Aunt Rosa'),
      makeFakeNode('2', 'place', 'Mill Street'),
    ]);

    await page.goto(`/legacy/${LEGACY_ID}?tab=details`);
    await expect(page.getByRole('heading', { name: 'People & Places' })).toBeVisible();
    await expect(card(page, 'Aunt Rosa')).toContainText('Suggested from');

    // Mark one as right.
    await page.getByRole('button', { name: 'Looks right: Aunt Rosa' }).click();
    await expect(card(page, 'Aunt Rosa')).toContainText('Confirmed by Maya Lee');
    await expect(page.getByText('Marked Aunt Rosa as right.')).toBeVisible();

    // Mark another as not right: it leaves the main list for the collapsed group.
    await page.getByRole('button', { name: 'Not right: Mill Street' }).click();
    await expect(page.getByText('Marked Mill Street as not right.')).toBeVisible();
    await expect(page.getByRole('region', { name: 'Places' })).toHaveCount(0);
    const group = page.locator('details').filter({ hasText: 'Marked as not right' });
    await expect(group).toBeVisible();
    await expect(group).not.toHaveAttribute('open', '');

    // Undo it: the detail returns to the main list and the group goes away.
    await page.getByRole('button', { name: 'Undo' }).click();
    await expect(
      page.getByRole('region', { name: 'Places' }).getByRole('heading', { name: 'Mill Street' }),
    ).toBeVisible();
    await expect(group).toHaveCount(0);
    await expect(card(page, 'Mill Street')).toContainText('Suggested from');

    // The first mark is untouched.
    await expect(card(page, 'Aunt Rosa')).toContainText('Confirmed by Maya Lee');
    expect(api.requests).toEqual([
      'confirm claim-1',
      'dispute claim-2',
      'withdraw claim-2',
    ]);
  });

  test('a not-right detail can be withdrawn from the collapsed group', async ({ page }) => {
    await mockApp(page, 'advocate', [makeFakeNode('1', 'person', 'Aunt Rosa')]);

    await page.goto(`/legacy/${LEGACY_ID}?tab=details`);
    await page.getByRole('button', { name: 'Not right: Aunt Rosa' }).click();

    const group = page.locator('details').filter({ hasText: 'Marked as not right' });
    await group.getByText('Marked as not right').click();
    await group.getByRole('button', { name: 'Withdraw mark: Aunt Rosa' }).click();

    await expect(page.getByRole('region', { name: 'People' }).getByRole('heading', { name: 'Aunt Rosa' })).toBeVisible();
    await expect(group).toHaveCount(0);
  });

  test('an admirer sees confirmed details and no review controls', async ({ page }) => {
    await mockApp(page, 'admirer', [
      makeFakeNode('1', 'person', 'Aunt Rosa', {
        status: 'confirmed',
        confirmed_by: [{ user_id: 'user-9', name: 'Sam Ortiz' }],
      }),
      makeFakeNode('2', 'place', 'Mill Street'),
    ]);

    await page.goto(`/legacy/${LEGACY_ID}?tab=details`);
    await expect(card(page, 'Aunt Rosa')).toContainText('Confirmed by Sam Ortiz');
    await expect(card(page, 'Aunt Rosa')).toContainText('Story about Aunt Rosa');
    await expect(page.getByRole('heading', { name: 'Mill Street' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /Looks right|Not right/ })).toHaveCount(0);
    await expect(page.getByText('Marked as not right')).toHaveCount(0);
  });
});
