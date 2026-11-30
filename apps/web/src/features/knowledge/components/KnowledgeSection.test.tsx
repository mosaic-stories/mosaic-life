import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import KnowledgeSection from './KnowledgeSection';
import type { WorldClaim } from '@/sdk/world';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { makeEntity, makeWorld } from '@/features/knowledge/testing';

const SNAPSHOT = mswPath(worldPaths.snapshot);

function renderSection(props: Partial<React.ComponentProps<typeof KnowledgeSection>> = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <KnowledgeSection legacyId="legacy-1" {...props} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function useNodes(response: Record<string, unknown> | object, status = 200) {
  server.use(
    http.get(SNAPSHOT, () => HttpResponse.json(response, { status }),
    ),
  );
}

const person = makeEntity({}, [
  { id: 'c1' },
  {
    id: 'c2',
    predicate: 'family_of',
    qualifier: "mother's brother",
    evidence: [{ story_id: 'story-2', role: 'mentions' }],
  },
]);
const place = makeEntity({ id: 'node-2', type: 'place', name: 'Mill Street' }, [
  { id: 'c3', status: 'confirmed', confirmed_by: ['u1', 'u2'] },
]);
const keepsake = makeEntity({ id: 'node-3', type: 'object', name: 'Pocket watch' }, [{ id: 'c4' }]);
const event = makeEntity({ id: 'node-4', type: 'event', name: 'Harvest Fair' }, [{ id: 'c5' }]);

/** `count` people named "<prefix> 01", "<prefix> 02", ... */
function crowd(prefix: string, count: number, claim: Partial<WorldClaim> = {}) {
  return Array.from({ length: count }, (_, i) => {
    const n = String(i + 1).padStart(2, '0');
    return makeEntity({ id: `${prefix}-${n}`, name: `${prefix} ${n}` }, [{ id: `c-${prefix}-${n}`, ...claim }]);
  });
}

// Paging is client-side, so these tests render more than a page (50) of cards;
// that takes several seconds on CI runners.
const PAGING_TIMEOUT_MS = 20_000;

describe('KnowledgeSection', () => {
  it.each([false, true])('pages marked details on the client even when the first page is filtered (%s)', async (filtered) => {
    const marked = makeEntity({ id: 'marked-node', name: 'Marked detail' }, [
      { id: 'c-marked', status: 'disputed', my_mark: 'dispute' },
    ]);
    const earlier = crowd('Earlier detail', 50, { status: 'disputed', my_mark: 'dispute' });
    // A disputed relationship does not make its detail "not right".
    const rosa = filtered
      ? makeEntity({}, [{ id: 'c1' }, { id: 'c-rel', predicate: 'family_of', status: 'disputed' }])
      : person;
    useNodes(makeWorld([rosa, ...earlier, marked]));
    renderSection();
    await userEvent.setup().click(await screen.findByText('Marked as not right'));
    await userEvent.setup().click(screen.getByRole('button', { name: 'Show more marked details' }));
    expect(await screen.findByText('Marked detail')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Marked detail/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Show more marked details' })).not.toBeInTheDocument();
  }, PAGING_TIMEOUT_MS);

  it('groups details as People, Places, Events and Keepsakes', async () => {
    useNodes(makeWorld([keepsake, place, event, person]));
    renderSection();

    // Confirmed details come first, then the suggested ones; each part is grouped by kind.
    const headings = (await screen.findAllByRole('heading', { level: 4 })).filter((h) =>
      ['People', 'Places', 'Events', 'Keepsakes'].includes(h.textContent ?? ''),
    );
    expect(headings.map((h) => h.textContent)).toEqual([
      'Places',
      'People',
      'Events',
      'Keepsakes',
    ]);
    const people = screen.getByRole('region', { name: 'People' });
    expect(within(people).getByText('Aunt Rosa')).toBeInTheDocument();
    const keepsakes = screen.getByRole('region', { name: 'Keepsakes' });
    expect(within(keepsakes).getByText('Pocket watch')).toBeInTheDocument();
  });

  it('omits groups with no details', async () => {
    useNodes(makeWorld([person]));
    renderSection();
    await screen.findByText('Aunt Rosa');
    expect(screen.queryByRole('heading', { name: 'Places' })).not.toBeInTheDocument();
  });

  it('labels suggested details with their source stories and links to them', async () => {
    useNodes(makeWorld([person]));
    renderSection();

    const card = (await screen.findByText('Aunt Rosa')).closest('[data-testid="detail-card"]')!;
    expect(within(card as HTMLElement).getByText(/Suggested from/)).toBeInTheDocument();
    expect(within(card as HTMLElement).getByText("Family · mother's brother")).toBeInTheDocument();
    expect(
      within(card as HTMLElement).getByRole('link', { name: 'Summers at the Lake' }),
    ).toHaveAttribute('href', '/legacy/legacy-1/story/story-1');
    expect(within(card as HTMLElement).getByRole('link', { name: 'The Wedding' })).toHaveAttribute(
      'href',
      '/legacy/legacy-1/story/story-2',
    );
  });

  it('labels confirmed details with who confirmed them', async () => {
    useNodes(makeWorld([place]));
    renderSection();
    expect(await screen.findByText(/Confirmed by Maya Lee, Sam Ortiz/)).toBeInTheDocument();
    expect(screen.queryByText(/Suggested from/)).not.toBeInTheDocument();
  });

  it('shows a warm empty state with a way to write a story', async () => {
    useNodes(makeWorld([]));
    const onAddStory = vi.fn();
    renderSection({ canAddStory: true, onAddStory });

    expect(await screen.findByText(/will appear here as stories are shared/)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: /Write a story/ }));
    expect(onAddStory).toHaveBeenCalledTimes(1);
  });

  it('does not offer to write a story when the member cannot add one', async () => {
    useNodes(makeWorld([]));
    renderSection({ canAddStory: false, onAddStory: vi.fn() });
    await screen.findByText(/will appear here as stories are shared/);
    expect(screen.queryByRole('button', { name: /Write a story/ })).not.toBeInTheDocument();
  });

  it('shows a loading state', () => {
    server.use(http.get(SNAPSHOT, () => new Promise(() => {})));
    renderSection();
    expect(screen.getByRole('status')).toHaveTextContent('Loading details');
  });

  it('shows an error state and retries', async () => {
    useNodes({ detail: 'boom' }, 500);
    renderSection();
    expect(await screen.findByRole('alert')).toHaveTextContent(/couldn't load/);

    useNodes(makeWorld([person]));
    await userEvent.setup().click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Aunt Rosa')).toBeInTheDocument();
  });

  it('loads more details when there are more than a page', async () => {
    useNodes(makeWorld([person, ...crowd('Friend', 50)]));
    renderSection();
    await screen.findByText('Aunt Rosa');
    expect(screen.queryByText('Friend 50')).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Show more' }));
    expect(await screen.findByText('Friend 50')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument(),
    );
  }, PAGING_TIMEOUT_MS);

  it('renders an actions slot for each detail when provided', async () => {
    useNodes(makeWorld([person]));
    renderSection({
      renderActions: (node) => <button type="button">Act on {node.name}</button>,
    });
    expect(await screen.findByRole('button', { name: 'Act on Aunt Rosa' })).toBeInTheDocument();
  });

  it('uses everyday words only and shows no score or progress meter', async () => {
    useNodes(
      makeWorld([
        person,
        place,
        keepsake,
        event,
      ]),
    );
    const { container } = renderSection({ canAddStory: true, onAddStory: vi.fn() });
    await screen.findByText('Aunt Rosa');

    const text = container.textContent ?? '';
    expect(text).not.toMatch(/claim|dispute|entity|entities/i);
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(screen.queryByRole('meter')).not.toBeInTheDocument();
    expect(text).not.toMatch(/score|%|streak|points|\d+\s+of\s+\d+|awaiting review/i);
  });

  it('uses everyday words in the empty and error states too', async () => {
    useNodes(makeWorld([]));
    const { container, unmount } = renderSection({ canAddStory: true, onAddStory: vi.fn() });
    await screen.findByText(/will appear here/);
    expect(container.textContent).not.toMatch(/claim|dispute|entity|entities/i);
    unmount();

    useNodes({}, 500);
    const second = renderSection();
    await screen.findByRole('alert');
    expect(second.container.textContent).not.toMatch(/claim|dispute|entity|entities/i);
  });
});
