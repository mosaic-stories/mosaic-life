import { describe, it, expect } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import KnowledgeSection from './KnowledgeSection';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { makeEntity, makeWorld, USERS, type Entity } from '@/features/knowledge/testing';

const SNAPSHOT = mswPath(worldPaths.snapshot);
const CONFIRM = mswPath(worldPaths.confirm);
const WITHDRAW = mswPath(worldPaths.withdraw);

function renderSection(initialEntry = '/') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <KnowledgeSection legacyId="legacy-1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function serve(entities: Entity[], options: { canReview?: boolean } = {}) {
  server.use(http.get(SNAPSHOT, () => HttpResponse.json(makeWorld(entities, options))));
}

const confirmed = (id: string, name: string, type: 'person' | 'place' = 'person') =>
  makeEntity({ id: `n-${id}`, name, type }, [
    { id: `c-${id}`, status: 'confirmed', confirmed_by: ['u1'] },
  ]);
const suggested = (id: string, name: string, type: 'person' | 'place' = 'person') =>
  makeEntity({ id: `n-${id}`, name, type }, [{ id: `c-${id}` }]);

/** `count` confirmed people named "Confirmed 001", "Confirmed 002", ... */
const manyConfirmed = (count: number) =>
  Array.from({ length: count }, (_, i) =>
    confirmed(`k${i}`, `Confirmed ${String(i + 1).padStart(3, '0')}`),
  );

/** Marking a suggested detail as right, and taking the mark back. */
function serveReview(entity: Entity) {
  server.use(
    http.post(CONFIRM, () =>
      HttpResponse.json({
        ...entity.claims[0]!,
        status: 'confirmed',
        my_mark: 'confirm',
        confirmed_by: [{ user_id: 'u1', name: USERS[0]!.name }],
      }),
    ),
    http.post(WITHDRAW, () => HttpResponse.json({ ...entity.claims[0]!, my_mark: null })),
  );
}

const LINE = /Some details further down haven't been looked at yet\./;
const jumpLink = () => screen.queryByRole('link', { name: 'Go to them' });
/** The kind groups of a part, in order. */
const kindsIn = (part: HTMLElement) =>
  within(part)
    .getAllByRole('region')
    .map((group) => group.getAttribute('aria-label') ?? group.querySelector('h4')?.textContent);
const cardsIn = (part: HTMLElement) => within(part).queryAllByTestId('detail-card');

// Paging renders up to 50 cards per part; that takes a few seconds on CI runners.
const PAGING_TIMEOUT_MS = 20_000;

describe('Confirmed details come before details no one has reviewed', () => {
  it('lists confirmed details under "Confirmed", then suggested ones under "Suggested from stories", each by kind', async () => {
    serve([
      suggested('1', 'Aunt Rosa'),
      suggested('2', 'Old Barn', 'place'),
      confirmed('3', 'Zed Hart'),
      confirmed('4', 'Mill Street', 'place'),
    ]);
    renderSection();

    const first = await screen.findByRole('region', { name: 'Confirmed' });
    const second = screen.getByRole('region', { name: 'Suggested from stories' });
    expect(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual([
      'Confirmed',
      'Suggested from stories',
    ]);

    expect(kindsIn(first)).toEqual([
      'People',
      'Places',
    ]);
    expect(within(first).getByText('Zed Hart')).toBeInTheDocument();
    expect(within(first).getByText('Mill Street')).toBeInTheDocument();
    expect(within(first).queryByText('Aunt Rosa')).not.toBeInTheDocument();

    expect(kindsIn(second)).toEqual([
      'People',
      'Places',
    ]);
    expect(within(second).getByText('Aunt Rosa')).toBeInTheDocument();
    expect(within(second).getByText('Old Barn')).toBeInTheDocument();
  });

  it('has the suggested details on the page when there are many confirmed ones', async () => {
    serve([
      ...manyConfirmed(200),
      suggested('s1', 'Aunt Rosa'),
      suggested('s2', 'Bea'),
      suggested('s3', 'Cy'),
    ]);
    renderSection();

    const second = await screen.findByRole('region', { name: 'Suggested from stories' });
    expect(cardsIn(second)).toHaveLength(3);
    const first = screen.getByRole('region', { name: 'Confirmed' });
    expect(cardsIn(first)).toHaveLength(50);
    // The first part pages on its own; the second has nothing more to show.
    expect(within(first).getByRole('button', { name: 'Show more' })).toBeInTheDocument();
    expect(within(second).queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument();
  }, PAGING_TIMEOUT_MS);

  it('pages each part on its own, 50 at a time', async () => {
    serve([...manyConfirmed(60), suggested('s1', 'Aunt Rosa'), suggested('s2', 'Bea')]);
    renderSection();
    const user = userEvent.setup();

    const first = await screen.findByRole('region', { name: 'Confirmed' });
    const second = screen.getByRole('region', { name: 'Suggested from stories' });
    // Both suggested details are there without asking for more confirmed ones.
    expect(within(second).getByText('Aunt Rosa')).toBeInTheDocument();
    expect(within(second).getByText('Bea')).toBeInTheDocument();
    expect(cardsIn(first)).toHaveLength(50);
    expect(screen.queryByText('Confirmed 060')).not.toBeInTheDocument();

    await user.click(within(first).getByRole('button', { name: 'Show more' }));
    expect(await within(first).findByText('Confirmed 060')).toBeInTheDocument();
    expect(cardsIn(first)).toHaveLength(60);
    expect(within(first).queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument();
    await waitFor(() =>
      expect(document.getElementById('detail-card-n-k50')).toHaveFocus(),
    );
  }, PAGING_TIMEOUT_MS);

  it('reveals and focuses a detail named by an Overview waiting link', async () => {
    const suggestedDetails = Array.from({ length: 120 }, (_, i) =>
      suggested(`s${i}`, `Friend ${String(i + 1).padStart(3, '0')}`),
    );
    const zed = suggested('zed', 'Zed Hart');
    serve([...suggestedDetails, zed]);

    renderSection('/legacy/legacy-1?tab=details&waiting=n-zed');

    const zedCard = await screen.findByText('Zed Hart');
    const card = zedCard.closest('[data-testid="detail-card"]');
    await waitFor(() => expect(card).toHaveFocus());
  }, PAGING_TIMEOUT_MS);

  it('shows only the suggested part, with no empty heading, when nothing is confirmed', async () => {
    serve([suggested('1', 'Aunt Rosa')]);
    renderSection();

    expect(await screen.findByRole('region', { name: 'Suggested from stories' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Confirmed' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Confirmed' })).not.toBeInTheDocument();
  });

  it('shows only the confirmed part when everything is confirmed', async () => {
    serve([confirmed('1', 'Aunt Rosa')]);
    renderSection();

    expect(await screen.findByRole('region', { name: 'Confirmed' })).toBeInTheDocument();
    expect(
      screen.queryByRole('heading', { name: 'Suggested from stories' }),
    ).not.toBeInTheDocument();
  });

  it('moves a detail to the confirmed part when marked as right, and still offers undo', async () => {
    const rosa = suggested('2', 'Aunt Rosa');
    serve([confirmed('1', 'Zed Hart'), rosa, suggested('3', 'Bea')]);
    serveReview(rosa);
    renderSection();
    const user = userEvent.setup();

    const second = await screen.findByRole('region', { name: 'Suggested from stories' });
    await user.click(within(second).getByRole('button', { name: 'Looks right: Aunt Rosa' }));

    const first = screen.getByRole('region', { name: 'Confirmed' });
    expect(within(first).getByText('Aunt Rosa')).toBeInTheDocument();
    expect(within(second).queryByText('Aunt Rosa')).not.toBeInTheDocument();
    expect(await screen.findByText('Marked Aunt Rosa as right.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.getByRole('heading', { name: 'Suggested from stories' }),
      ).toHaveFocus(),
    );

    // Undo puts it back under "Suggested from stories".
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(within(first).queryByText('Aunt Rosa')).not.toBeInTheDocument());
    expect(
      within(screen.getByRole('region', { name: 'Suggested from stories' })).getByText('Aunt Rosa'),
    ).toBeInTheDocument();
  });

  it('keeps the undo message when the marked detail was the last suggested one', async () => {
    const rosa = suggested('2', 'Aunt Rosa');
    serve([confirmed('1', 'Zed Hart'), rosa]);
    serveReview(rosa);
    renderSection();
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));

    // The suggested part is gone, heading included; the message and Undo remain.
    await waitFor(() =>
      expect(
        screen.queryByRole('heading', { name: 'Suggested from stories' }),
      ).not.toBeInTheDocument(),
    );
    expect(within(screen.getByRole('region', { name: 'Confirmed' })).getByText('Aunt Rosa')).toBeInTheDocument();
    expect(await screen.findByText('Marked Aunt Rosa as right.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'People & Places' })).toHaveFocus(),
    );
  });

  it('shows an admirer the confirmed details only, as one list', async () => {
    serve([confirmed('1', 'Aunt Rosa'), confirmed('2', 'Mill Street', 'place')], {
      canReview: false,
    });
    renderSection();

    expect(await screen.findByText('Aunt Rosa')).toBeInTheDocument();
    expect(screen.getByText('Mill Street')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Confirmed' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('heading', { name: 'Suggested from stories' }),
    ).not.toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual([
      'People',
      'Places',
    ]);
  });
});

describe('Reviewers can reach the unreviewed details in one step', () => {
  it('moves the page to the second heading, and keyboard focus with it, when the link is followed', async () => {
    serve([confirmed('1', 'Zed Hart'), suggested('2', 'Aunt Rosa')]);
    renderSection();
    const user = userEvent.setup();

    expect(await screen.findByText(LINE)).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Go to them' }));

    const heading = screen.getByRole('heading', { name: 'Suggested from stories' });
    expect(heading).toHaveFocus();
    expect(heading).toHaveAttribute('tabindex', '-1');
  });

  it('can be followed from the keyboard', async () => {
    serve([confirmed('1', 'Zed Hart'), suggested('2', 'Aunt Rosa')]);
    renderSection();
    const user = userEvent.setup();

    const link = await screen.findByRole('link', { name: 'Go to them' });
    link.focus();
    await user.keyboard('{Enter}');
    expect(screen.getByRole('heading', { name: 'Suggested from stories' })).toHaveFocus();
  });

  it('says some have not been looked at, without a number', async () => {
    serve([
      confirmed('1', 'Zed Hart'),
      suggested('2', 'Aunt Rosa'),
      suggested('3', 'Bea'),
      suggested('4', 'Cy'),
    ]);
    renderSection();

    const line = (await screen.findByText(LINE)).closest('p')!;
    expect(line.textContent).not.toMatch(/\d/);
    expect(line.textContent).not.toMatch(/\b(three|several|few|many)\b/i);
  });

  it('is not shown when everything is confirmed', async () => {
    serve([confirmed('1', 'Aunt Rosa')]);
    renderSection();
    await screen.findByText('Aunt Rosa');
    expect(screen.queryByText(LINE)).not.toBeInTheDocument();
    expect(jumpLink()).not.toBeInTheDocument();
  });

  it('is not shown when no detail is confirmed, because the suggested ones are already first', async () => {
    serve([suggested('1', 'Aunt Rosa')]);
    renderSection();
    await screen.findByText('Aunt Rosa');
    expect(screen.queryByText(LINE)).not.toBeInTheDocument();
    expect(jumpLink()).not.toBeInTheDocument();
  });

  it('is not shown to a member who cannot review', async () => {
    serve([confirmed('1', 'Aunt Rosa')], { canReview: false });
    renderSection();
    await screen.findByText('Aunt Rosa');
    expect(screen.queryByText(LINE)).not.toBeInTheDocument();
    expect(jumpLink()).not.toBeInTheDocument();
  });

  it('goes away when the last suggested detail is marked', async () => {
    const rosa = suggested('2', 'Aunt Rosa');
    serve([confirmed('1', 'Zed Hart'), rosa]);
    serveReview(rosa);
    renderSection();
    await screen.findByText(LINE);
    await userEvent.setup().click(screen.getByRole('button', { name: 'Looks right: Aunt Rosa' }));
    await waitFor(() => expect(screen.queryByText(LINE)).not.toBeInTheDocument());
  });
});
