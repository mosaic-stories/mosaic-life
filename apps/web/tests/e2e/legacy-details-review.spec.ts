import { test, expect, type Page, type Route } from '@playwright/test';
import {
  makeEntity,
  makeWorld,
  STORIES,
  type Entity,
} from '../../src/features/knowledge/testing';
import type { WorldClaim } from '../../src/sdk/world';
import { globPath, worldPaths } from '../../src/sdk/world/testing';

/**
 * People & Places review on the legacy page.
 *
 * The API is mocked at the network layer (as in the other specs): a small
 * stateful stand-in for the World snapshot and the review POSTs.
 */

const LEGACY_ID = 'legacy-1';
const MEMBER_EMAIL = 'maya@example.com';

/** A person or place whose one claim says it exists, sourced from its own story. */
function makeFake(
  id: string,
  type: 'person' | 'place',
  name: string,
  claim: Partial<WorldClaim> = {},
): Entity {
  return makeEntity({ id: `node-${id}`, type, name }, [
    { id: `claim-${id}`, evidence: [{ story_id: `story-${id}`, role: 'mentions' }], ...claim },
  ]);
}

const storiesFor = (entities: Entity[]) => [
  ...STORIES,
  ...entities.flatMap((e) =>
    e.claims.flatMap((c) =>
      c.evidence.map((ev) => ({
        ...STORIES[0]!,
        id: ev.story_id,
        title: `Story about ${e.node.name}`,
      })),
    ),
  ),
];

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

async function mockApp(page: Page, role: 'advocate' | 'admirer', entities: Entity[]) {
  const canReview = role !== 'admirer';
  const state = structuredClone(entities);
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

  // Like the server: disputed claims go to reviewers who ask for them; other
  // members see confirmed claims only.
  await page.route(globPath(worldPaths.snapshot) + '*', (route) => {
    const include = new URL(route.request().url()).searchParams.get('include') === 'disputed';
    const visible = state
      .map((e) => ({
        ...e,
        claims: e.claims.filter((c) =>
          canReview ? include || c.status !== 'disputed' : c.status === 'confirmed',
        ),
      }))
      .filter((e) => e.claims.length > 0);
    return json(route, makeWorld(visible, { canReview, stories: storiesFor(state) }));
  });

  const review = (action: string) =>
    page.route(globPath(worldPaths[action as 'confirm']), (route) => {
      const claimId = new URL(route.request().url()).pathname.split('/claims/')[1]!.split('/')[0]!;
      requests.push(`${action} ${claimId}`);
      const claim = state.flatMap((e) => e.claims).find((c) => c.id === claimId);
      if (!claim) return json(route, { detail: 'Claim not found' }, 404);
      if (action === 'confirm') {
        claim.status = 'confirmed';
        claim.my_mark = 'confirm';
        claim.confirmed_by = ['u1'];
      } else if (action === 'dispute') {
        claim.status = 'disputed';
        claim.my_mark = 'dispute';
        delete claim.confirmed_by;
      } else {
        claim.status = 'proposed';
        claim.my_mark = null;
        delete claim.confirmed_by;
      }
      return json(route, {
        ...claim,
        confirmed_by: (claim.confirmed_by ?? []).map((id) => ({ user_id: id, name: 'Maya Lee' })),
      });
    });
  await Promise.all(['confirm', 'dispute', 'withdraw'].map(review));

  return { requests };
}

function card(page: Page, name: string) {
  return page.getByTestId('detail-card').filter({ hasText: name });
}

test.describe('People & Places review', () => {
  test('a reviewer reaches marked details beyond the first page', async ({ page }) => {
    const earlier = Array.from({ length: 50 }, (_, n) =>
      makeFake(`earlier-${n}`, 'person', `Earlier detail ${String(n).padStart(2, '0')}`, {
        status: 'disputed',
        my_mark: 'dispute',
      }),
    );
    const marked = makeFake('later', 'person', 'Later detail', {
      status: 'disputed',
      my_mark: 'dispute',
    });
    const api = await mockApp(page, 'advocate', [...earlier, marked]);
    await page.goto(`/legacy/${LEGACY_ID}?tab=details`);
    const group = page.locator('details').filter({ hasText: 'Marked as not right' });
    await group.getByText('Marked as not right').click();
    await expect(group.getByTestId('detail-card')).toHaveCount(50);
    await expect(card(page, 'Later detail')).toHaveCount(0);
    await group.getByRole('button', { name: 'Show more marked details' }).click();
    await expect(card(page, 'Later detail')).toBeVisible();
    await expect(group.getByRole('button', { name: 'Show more marked details' })).toHaveCount(0);
    await group.getByRole('button', { name: 'Withdraw mark: Later detail' }).click();
    await expect.poll(() => api.requests).toEqual(['withdraw claim-later']);
  });

  test('a member marks a detail as right, another as not right, and undoes one', async ({ page }) => {
    const api = await mockApp(page, 'advocate', [
      makeFake('1', 'person', 'Aunt Rosa'),
      makeFake('2', 'place', 'Mill Street'),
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
    await mockApp(page, 'advocate', [makeFake('1', 'person', 'Aunt Rosa')]);

    await page.goto(`/legacy/${LEGACY_ID}?tab=details`);
    await page.getByRole('button', { name: 'Not right: Aunt Rosa' }).click();

    const group = page.locator('details').filter({ hasText: 'Marked as not right' });
    await group.getByText('Marked as not right').click();
    await group.getByRole('button', { name: 'Withdraw mark: Aunt Rosa' }).click();

    await expect(page.getByRole('region', { name: 'People' }).getByRole('heading', { name: 'Aunt Rosa' })).toBeVisible();
    await expect(group).toHaveCount(0);
  });

  test('confirmed details come first, and the line at the top leads to the suggested ones', async ({ page }) => {
    await mockApp(page, 'advocate', [
      makeFake('1', 'person', 'Aunt Rosa'),
      makeFake('2', 'place', 'Mill Street', { status: 'confirmed', confirmed_by: ['u2'] }),
    ]);

    await page.goto(`/legacy/${LEGACY_ID}?tab=details`);
    const confirmed = page.getByRole('region', { name: 'Confirmed' });
    const suggested = page.getByRole('region', { name: 'Suggested from stories' });
    await expect(confirmed.getByRole('heading', { name: 'Mill Street' })).toBeVisible();
    await expect(suggested.getByRole('heading', { name: 'Aunt Rosa' })).toBeVisible();
    // The confirmed part is drawn above the suggested one.
    const above = (await confirmed.boundingBox())!;
    const below = (await suggested.boundingBox())!;
    expect(above.y).toBeLessThan(below.y);

    await expect(page.getByText("Some details further down haven't been looked at yet.")).toBeVisible();
    await page.getByRole('link', { name: 'Go to them' }).click();
    await expect(page.getByRole('heading', { name: 'Suggested from stories' })).toBeFocused();
  });

  test('an admirer sees confirmed details and no review controls', async ({ page }) => {
    await mockApp(page, 'admirer', [
      makeFake('1', 'person', 'Aunt Rosa', { status: 'confirmed', confirmed_by: ['u2'] }),
      makeFake('2', 'place', 'Mill Street'),
    ]);

    await page.goto(`/legacy/${LEGACY_ID}?tab=details`);
    await expect(card(page, 'Aunt Rosa')).toContainText('Confirmed by Sam Ortiz');
    await expect(card(page, 'Aunt Rosa')).toContainText('Story about Aunt Rosa');
    await expect(page.getByRole('heading', { name: 'Mill Street' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /Looks right|Not right/ })).toHaveCount(0);
    await expect(page.getByText('Marked as not right')).toHaveCount(0);
  });
});
