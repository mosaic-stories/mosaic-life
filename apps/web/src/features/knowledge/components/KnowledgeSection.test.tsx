import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import KnowledgeSection from './KnowledgeSection';
import { makeClaim, makeList, makeNode } from '@/features/knowledge/testing';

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
    http.get('/api/world/v1/legacies/:legacyId/nodes', () =>
      HttpResponse.json(response, { status }),
    ),
  );
}

const person = makeNode({
  claims: [
    makeClaim({ id: 'c1' }),
    makeClaim({
      id: 'c2',
      predicate: 'family_of',
      qualifier: "mother's brother",
      evidence: [{ story_id: 'story-2', title: 'The Wedding', role: 'mentions' }],
    }),
  ],
});
const place = makeNode({
  id: 'node-2',
  type: 'place',
  name: 'Mill Street',
  claims: [
    makeClaim({
      id: 'c3',
      status: 'confirmed',
      confirmed_by: [
        { user_id: 'u1', name: 'Maya Lee' },
        { user_id: 'u2', name: 'Sam Ortiz' },
      ],
    }),
  ],
});
const keepsake = makeNode({ id: 'node-3', type: 'object', name: 'Pocket watch' });
const event = makeNode({ id: 'node-4', type: 'event', name: 'Harvest Fair' });

describe('KnowledgeSection', () => {
  it.each([false, true])('paginates marked details even when the first page is filtered (%s)', async (filtered) => {
    const marked = makeNode({
      id: 'marked-node',
      name: 'Marked detail',
      claims: [makeClaim({ status: 'disputed', my_mark: 'dispute' })],
    });
    server.use(
      http.get('/api/world/v1/legacies/:legacyId/nodes', ({ request }) => {
        const params = new URL(request.url).searchParams;
        if (params.get('status') !== 'disputed') {
          return HttpResponse.json(makeList([person], { can_review: true }));
        }
        return HttpResponse.json(params.get('cursor')
          ? makeList([marked], { can_review: true })
          : makeList(filtered ? [person] : [makeNode({ ...marked, id: 'first', name: 'First marked detail' })],
            { can_review: true, has_more: true, next_cursor: 'next-marked' }));
      }),
    );
    renderSection();
    await userEvent.setup().click(await screen.findByText('Marked as not right'));
    await userEvent.setup().click(screen.getByRole('button', { name: 'Show more marked details' }));
    expect(await screen.findByText('Marked detail')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Marked detail/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Show more marked details' })).not.toBeInTheDocument();
  });

  it('groups details as People, Places, Events and Keepsakes', async () => {
    useNodes(makeList([keepsake, place, event, person]));
    renderSection();

    const headings = await screen.findAllByRole('heading', { level: 3 });
    expect(headings.map((h) => h.textContent)).toEqual([
      'People',
      'Places',
      'Events',
      'Keepsakes',
    ]);
    const people = screen.getByRole('region', { name: 'People' });
    expect(within(people).getByText('Aunt Rosa')).toBeInTheDocument();
    const keepsakes = screen.getByRole('region', { name: 'Keepsakes' });
    expect(within(keepsakes).getByText('Pocket watch')).toBeInTheDocument();
  });

  it('omits groups with no details', async () => {
    useNodes(makeList([person]));
    renderSection();
    await screen.findByText('Aunt Rosa');
    expect(screen.queryByRole('heading', { name: 'Places' })).not.toBeInTheDocument();
  });

  it('labels suggested details with their source stories and links to them', async () => {
    useNodes(makeList([person]));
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
    useNodes(makeList([place]));
    renderSection();
    expect(await screen.findByText(/Confirmed by Maya Lee, Sam Ortiz/)).toBeInTheDocument();
    expect(screen.queryByText(/Suggested from/)).not.toBeInTheDocument();
  });

  it('shows a warm empty state with a way to write a story', async () => {
    useNodes(makeList([]));
    const onAddStory = vi.fn();
    renderSection({ canAddStory: true, onAddStory });

    expect(await screen.findByText(/will appear here as stories are shared/)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: /Write a story/ }));
    expect(onAddStory).toHaveBeenCalledTimes(1);
  });

  it('does not offer to write a story when the member cannot add one', async () => {
    useNodes(makeList([]));
    renderSection({ canAddStory: false, onAddStory: vi.fn() });
    await screen.findByText(/will appear here as stories are shared/);
    expect(screen.queryByRole('button', { name: /Write a story/ })).not.toBeInTheDocument();
  });

  it('shows a loading state', () => {
    server.use(http.get('/api/world/v1/legacies/:legacyId/nodes', () => new Promise(() => {})));
    renderSection();
    expect(screen.getByRole('status')).toHaveTextContent('Loading details');
  });

  it('shows an error state and retries', async () => {
    useNodes({ detail: 'boom' }, 500);
    renderSection();
    expect(await screen.findByRole('alert')).toHaveTextContent(/couldn't load/);

    useNodes(makeList([person]));
    await userEvent.setup().click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Aunt Rosa')).toBeInTheDocument();
  });

  it('loads more details when there is another page', async () => {
    server.use(
      http.get('/api/world/v1/legacies/:legacyId/nodes', ({ request }) => {
        const cursor = new URL(request.url).searchParams.get('cursor');
        return HttpResponse.json(
          cursor
            ? makeList([place])
            : makeList([person], { has_more: true, next_cursor: 'next' }),
        );
      }),
    );
    renderSection();
    await screen.findByText('Aunt Rosa');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Show more' }));
    expect(await screen.findByText('Mill Street')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument(),
    );
  });

  it('renders an actions slot for each detail when provided', async () => {
    useNodes(makeList([person]));
    renderSection({
      renderActions: (node) => <button type="button">Act on {node.name}</button>,
    });
    expect(await screen.findByRole('button', { name: 'Act on Aunt Rosa' })).toBeInTheDocument();
  });

  it('uses everyday words only and shows no score or progress meter', async () => {
    useNodes(
      makeList([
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
    useNodes(makeList([]));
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
