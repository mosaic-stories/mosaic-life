import { describe, it, expect } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import KnowledgeSection from './KnowledgeSection';
import type { ReviewAction, WorldClaim } from '@/sdk/world';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { waitingKeys } from '@/features/knowledge/hooks/useWaiting';
import { makeClaim, makeEntity, makeWorld, USERS, type Entity } from '@/features/knowledge/testing';

const SNAPSHOT = mswPath(worldPaths.snapshot);
const REVIEW = mswPath(worldPaths.confirm).replace(/confirm$/, ':action');

function renderSection() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <KnowledgeSection legacyId="legacy-1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...result, queryClient };
}

function aunt(): Entity {
  return makeEntity({}, [{ id: 'c-rosa' }]);
}
function mill(): Entity {
  return makeEntity({ id: 'node-2', type: 'place', name: 'Mill Street' }, [
    { id: 'c-mill', evidence: [{ story_id: 'story-3', role: 'mentions' }] },
  ]);
}

/** The server's answer to a review: the claim and who confirmed it. */
function reviewed(claim: WorldClaim) {
  return {
    ...claim,
    confirmed_by: (claim.confirmed_by ?? []).map((id) => ({
      user_id: id,
      name: USERS.find((u) => u.id === id)?.name ?? id,
    })),
  };
}

/**
 * A small stateful stand-in for the World API: the snapshot and the review
 * endpoints. Like the server, it shows disputed claims to reviewers only.
 */
function fakeApi(entities: Entity[], { canReview = true, users = USERS } = {}) {
  const state = structuredClone(entities);
  const requests: Array<{ claimId: string; action: string }> = [];
  const listUrls: string[] = [];

  const findClaim = (claimId: string): WorldClaim | undefined =>
    state.flatMap((e) => e.claims).find((c) => c.id === claimId);

  server.use(
    http.get(SNAPSHOT, ({ request }) => {
      listUrls.push(request.url);
      const include = new URL(request.url).searchParams.get('include') === 'disputed';
      const shown = canReview && include;
      const visible = state
        .map((e) => ({ ...e, claims: e.claims.filter((c) => shown || c.status !== 'disputed') }))
        .filter((e) => e.claims.some((c) => c.predicate === 'is_a'));
      return HttpResponse.json(makeWorld(visible, { canReview, users }));
    }),
    http.post(REVIEW, ({ params }) => {
      const claimId = String(params.claim_id);
      const action = String(params.action) as ReviewAction;
      requests.push({ claimId, action });
      const claim = findClaim(claimId);
      if (!claim) return HttpResponse.json({ detail: 'Claim not found' }, { status: 404 });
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
      return HttpResponse.json(reviewed(claim));
    }),
  );
  return { requests, listUrls };
}

function card(name: string): HTMLElement {
  return screen.getByText(name).closest('[data-testid="detail-card"]') as HTMLElement;
}

describe('review actions', () => {
  it('marks a detail as right straight away and shows who confirmed it', async () => {
    const api = fakeApi([aunt()]);
    renderSection();
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));

    expect(await screen.findByText('Marked Aunt Rosa as right.')).toBeInTheDocument();
    expect(within(card('Aunt Rosa')).getByText(/Confirmed by/)).toBeInTheDocument();
    await waitFor(() =>
      expect(within(card('Aunt Rosa')).getByText(/Confirmed by Maya Lee/)).toBeInTheDocument(),
    );
    expect(api.requests).toEqual([{ claimId: 'c-rosa', action: 'confirm' }]);
    expect(screen.getByRole('button', { name: 'Looks right: Aunt Rosa' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('names the member who confirmed even when the snapshot did not list them yet', async () => {
    fakeApi([aunt()], { users: [] });
    renderSection();
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));
    await waitFor(() =>
      expect(within(card('Aunt Rosa')).getByText(/Confirmed by Maya Lee/)).toBeInTheDocument(),
    );
  });

  it('updates optimistically, before the request finishes', async () => {
    fakeApi([aunt()]);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post(REVIEW, async () => {
        await gate;
        return HttpResponse.json(
          reviewed(makeClaim({ id: 'c-rosa', status: 'confirmed', my_mark: 'confirm' })),
        );
      }),
    );
    renderSection();
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));

    expect(within(card('Aunt Rosa')).getByText(/Confirmed by/)).toBeInTheDocument();
    release();
    await screen.findByText('Marked Aunt Rosa as right.');
  });

  it('rolls back and offers a retry when the request fails', async () => {
    fakeApi([aunt()]);
    let fail = true;
    server.use(
      http.post(REVIEW, () =>
        fail
          ? HttpResponse.json({ detail: 'boom' }, { status: 500 })
          : HttpResponse.json(
              reviewed(makeClaim({ id: 'c-rosa', status: 'confirmed', my_mark: 'confirm' })),
            ),
      ),
    );
    renderSection();
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));

    expect(await screen.findByText("We couldn't save that for Aunt Rosa.")).toBeInTheDocument();
    expect(within(card('Aunt Rosa')).getByText(/Suggested from/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Looks right: Aunt Rosa' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );

    fail = false;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Marked Aunt Rosa as right.')).toBeInTheDocument();
    expect(within(card('Aunt Rosa')).getByText(/Confirmed by/)).toBeInTheDocument();
  });

  it('rolls back without a retry when the role cannot review', async () => {
    fakeApi([aunt()]);
    server.use(
      http.post(REVIEW, () => HttpResponse.json({ detail: 'no' }, { status: 403 })),
    );
    renderSection();
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));

    expect(await screen.findByText(/role doesn't allow reviewing/)).toBeInTheDocument();
    expect(within(card('Aunt Rosa')).getByText(/Suggested from/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  it('undoes a mark by taking it back', async () => {
    const api = fakeApi([aunt()]);
    renderSection();
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));
    await user.click(await screen.findByRole('button', { name: 'Undo' }));

    expect(within(card('Aunt Rosa')).getByText(/Suggested from/)).toBeInTheDocument();
    await waitFor(() => expect(api.requests.map((r) => r.action)).toEqual(['confirm', 'withdraw']));
    expect(screen.queryByText('Marked Aunt Rosa as right.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument();
  });

  it('undo restores the previous mark when there was one', async () => {
    const marked = makeEntity({}, [{ id: 'c-rosa', status: 'confirmed', my_mark: 'confirm' }]);
    const api = fakeApi([marked]);
    renderSection();
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Not right: Aunt Rosa' }));
    await waitFor(() => expect(screen.queryByRole('region', { name: 'People' })).toBeNull());
    await user.click(await screen.findByRole('button', { name: 'Undo' }));

    expect(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await waitFor(() => expect(api.requests.map((r) => r.action)).toEqual(['dispute', 'confirm']));
  });

  it('moves a detail to the collapsed "Marked as not right" group and back', async () => {
    const api = fakeApi([aunt(), mill()]);
    renderSection();
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Not right: Aunt Rosa' }));

    expect(await screen.findByText('Marked Aunt Rosa as not right.')).toBeInTheDocument();
    const group = await screen.findByText('Marked as not right');
    const details = group.closest('details') as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(within(details).getByText('Aunt Rosa')).toBeInTheDocument();
    // It left the main list: the People group is gone, Places remains.
    expect(screen.queryByRole('region', { name: 'People' })).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Places' })).toBeInTheDocument();

    await user.click(group);
    expect(details.open).toBe(true);
    await user.click(within(details).getByRole('button', { name: 'Withdraw mark: Aunt Rosa' }));

    const people = await screen.findByRole('region', { name: 'People' });
    expect(within(people).getByText('Aunt Rosa')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Marked as not right')).not.toBeInTheDocument());
    expect(api.requests.map((r) => r.action)).toEqual(['dispute', 'withdraw']);
  });

  it('shows details already marked not right in the group for reviewers', async () => {
    fakeApi([
      makeEntity({}, [{ id: 'c-rosa', status: 'disputed', my_mark: 'dispute' }]),
    ]);
    renderSection();
    const group = await screen.findByText('Marked as not right');
    const details = group.closest('details') as HTMLElement;
    expect(
      within(details).getByRole('button', { name: 'Withdraw mark: Aunt Rosa' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Looks right: Aunt Rosa' })).not.toBeInTheDocument();
  });
});

describe('overview waiting answer', () => {
  const answer = {
    viewer: { role: 'advocate', can_review: true },
    details: { count: 1, newest_at: '2026-11-29T00:00:00Z', sample: [] },
  };
  const isStale = (client: QueryClient, legacyId: string) =>
    client.getQueryState(waitingKeys.legacy(legacyId))?.isInvalidated;

  it("marks that legacy's waiting answer stale once a review settles", async () => {
    fakeApi([aunt()]);
    const { queryClient } = renderSection();
    queryClient.setQueryData(waitingKeys.legacy('legacy-1'), answer);
    queryClient.setQueryData(waitingKeys.legacy('legacy-2'), answer);

    await userEvent.setup().click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));

    await waitFor(() => expect(isStale(queryClient, 'legacy-1')).toBe(true));
    expect(isStale(queryClient, 'legacy-2')).toBe(false);
  });

  it('marks it stale when the review fails too', async () => {
    fakeApi([aunt()]);
    server.use(http.post(REVIEW, () => HttpResponse.json({ detail: 'boom' }, { status: 500 })));
    const { queryClient } = renderSection();
    queryClient.setQueryData(waitingKeys.legacy('legacy-1'), answer);

    await userEvent.setup().click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));

    await screen.findByText("We couldn't save that for Aunt Rosa.");
    await waitFor(() => expect(isStale(queryClient, 'legacy-1')).toBe(true));
  });
});

describe('read-only view', () => {
  it('shows details without review controls when the API says the member cannot review', async () => {
    const confirmed = makeEntity({}, [{ id: 'c-rosa', status: 'confirmed', confirmed_by: ['u1'] }]);
    const api = fakeApi([confirmed], { canReview: false });
    renderSection();

    expect(await screen.findByText(/Confirmed by Maya Lee/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Looks right/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Not right/ })).not.toBeInTheDocument();
    expect(screen.queryByText('Marked as not right')).not.toBeInTheDocument();
    expect(api.listUrls.some((url) => url.includes('status=disputed'))).toBe(false);
  });

  it('hides controls on a suggested detail when the viewer cannot review', async () => {
    // The snapshot carries one review flag for the viewer, not one per detail.
    fakeApi([aunt()], { canReview: false });
    renderSection();
    await screen.findByText('Aunt Rosa');
    expect(screen.queryByRole('button', { name: /Looks right/ })).not.toBeInTheDocument();
  });
});

describe('keyboard and labels', () => {
  it('names the detail on every control and works from the keyboard', async () => {
    const api = fakeApi([aunt(), mill()]);
    renderSection();
    const user = userEvent.setup();

    for (const name of ['Aunt Rosa', 'Mill Street']) {
      expect(await screen.findByRole('button', { name: `Looks right: ${name}` })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: `Not right: ${name}` })).toBeInTheDocument();
      expect(screen.getByRole('group', { name: `Review ${name}` })).toBeInTheDocument();
    }

    // Tab order follows the list: Aunt Rosa's controls, then Mill Street's.
    // Aunt Rosa is under People (first group); links come before controls.
    const looksRight = screen.getByRole('button', { name: 'Looks right: Mill Street' });
    looksRight.focus();
    expect(looksRight).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(await screen.findByText('Marked Mill Street as right.')).toBeInTheDocument();

    const notRight = screen.getByRole('button', { name: 'Not right: Aunt Rosa' });
    notRight.focus();
    await user.click(notRight);
    const group = await screen.findByText('Marked as not right');
    group.closest('details')!.querySelector('summary')!.focus();
    await user.keyboard('{Enter}');
    expect(
      await screen.findByRole('button', { name: 'Withdraw mark: Aunt Rosa' }),
    ).toBeInTheDocument();
    expect(api.requests.map((r) => r.action)).toEqual(['confirm', 'dispute']);
  });

  it('keeps everyday words and no score with controls, notices and the group showing', async () => {
    fakeApi([
      aunt(),
      mill(),
      makeEntity({ id: 'node-9', name: 'Old Barn', type: 'place' }, [
        { id: 'c-barn', status: 'disputed', my_mark: 'dispute' },
      ]),
    ]);
    const { container } = renderSection();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));
    await screen.findByText('Marked Aunt Rosa as right.');
    await screen.findByText('Marked as not right');

    const text = container.textContent ?? '';
    expect(text).not.toMatch(/claim|dispute|entity|entities/i);
    expect(text).not.toMatch(/score|%|streak|points|\d+\s+of\s+\d+|awaiting review/i);
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(screen.queryByRole('meter')).not.toBeInTheDocument();

    // Accessible names carry the same vocabulary rule.
    for (const button of screen.getAllByRole('button')) {
      expect(button.getAttribute('aria-label') ?? '').not.toMatch(/claim|dispute|entity|entities/i);
    }
  });
});
