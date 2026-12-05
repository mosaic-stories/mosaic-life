import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import type { WaitingLegacy } from '@/features/knowledge/hooks/useWaiting';
import type { Legacy } from '@/features/legacy/api/legacies';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({
    user: { id: '1', name: 'Joe Smith', email: 'joe@example.com' },
  }),
}));

vi.mock('@/features/notifications/hooks/useNotifications', () => ({
  useUnreadCount: () => ({ data: { count: 0 } }),
}));

vi.mock('@/features/activity/hooks/useActivity', () => ({
  useRecentlyViewed: () => ({ data: null, isLoading: false }),
  useSocialFeed: () => ({ data: null, isLoading: false }),
}));

function makeLegacy(id: string, role: Legacy['current_user_role'], updatedAt: string, name = id): Legacy {
  return {
    id,
    name,
    birth_date: '1950-01-01',
    death_date: '2020-12-31',
    biography: 'Long production biography content that should wrap or clamp instead of widening the dashboard grid and pushing the sidebar off screen.',
    visibility: 'public',
    created_by: 'user-1',
    created_at: '2025-01-01T00:00:00Z',
    updated_at: updatedAt,
    profile_image_url: null,
    story_count: 4,
    current_user_role: role,
  };
}

const LONG_NAME =
  'A production length legacy name that should still fit inside the dashboard without forcing horizontal scrolling across the page';
const legacyList: { items: Legacy[] } = { items: [] };
vi.mock('@/features/legacy/hooks/useLegacies', () => ({
  useLegacies: () => ({ data: legacyList, isLoading: false }),
}));

vi.mock('@/features/favorites/hooks/useFavorites', () => ({
  useMyFavorites: () => ({ data: null, isLoading: false }),
}));

const waiting: { legacies: WaitingLegacy[]; isLoading: boolean } = { legacies: [], isLoading: false };
vi.mock('@/features/knowledge/hooks/useWaiting', () => ({ useWaiting: () => waiting }));

import DashboardPage from './DashboardPage';

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

const QUESTIONS = mswPath(worldPaths.questions);
const questionRequests: string[] = [];

function questionAnswer(legacyId: string) {
  return {
    viewer: { role: 'advocate', can_review: true },
    questions: [
      {
        id: `q-${legacyId}`,
        lens: null,
        kind: 'starter',
        text: `A question for ${legacyId}?`,
        gap: null,
        answer_with: ['story', 'conversation'],
      },
    ],
    has_more: false,
  };
}

describe('DashboardPage', () => {
  beforeEach(() => {
    waiting.legacies = [];
    waiting.isLoading = false;
    legacyList.items = [makeLegacy('legacy-1', 'advocate', '2025-01-01T00:00:00Z', LONG_NAME)];
    questionRequests.length = 0;
    server.use(
      http.get(QUESTIONS, ({ params }) => {
        questionRequests.push(String(params.legacy_id));
        return HttpResponse.json(questionAnswer(String(params.legacy_id)));
      }),
    );
  });

  it('renders the contextual greeting', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-03-02T10:00:00'));
    renderPage();
    const heading = screen.getByRole('heading', { level: 1 });
    expect(heading.textContent).toMatch(/good morning,\s*joe/i);
    vi.useRealTimers();
  });

  it('renders My Legacies section', () => {
    renderPage();
    expect(screen.getByText(/my legacies/i)).toBeInTheDocument();
  });

  it('renders a legacy card when legacies exist', () => {
    renderPage();
    expect(
      screen.getByRole('button', {
        name: /a production length legacy name that should still fit inside the dashboard/i,
      }),
    ).toBeInTheDocument();
  });

  it('does NOT render hero or CTA sections', () => {
    renderPage();
    expect(screen.queryByText(/honor the lives and milestones/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/start creating today/i)).not.toBeInTheDocument();
  });

  it('renders "View all" link in the My Legacies header', () => {
    renderPage();
    expect(screen.getByRole('link', { name: 'View all' })).toBeInTheDocument();
  });

  it('uses viewport-safe grid constraints for dashboard columns', () => {
    const { container } = renderPage();

    const layoutGrid = container.querySelector('.grid');
    expect(layoutGrid?.className).toContain('lg:grid-cols-[minmax(0,1fr)_340px]');

    const leftColumn = layoutGrid?.children.item(0) as HTMLElement | null;
    const rightColumn = layoutGrid?.children.item(1) as HTMLElement | null;

    expect(leftColumn?.className).toContain('min-w-0');
    expect(rightColumn?.className).toContain('min-w-0');
  });

  it('shows the waiting card between the question card and My Legacies when details are waiting', async () => {
    waiting.legacies = [
      {
        legacyId: 'legacy-1',
        name: 'Rose Hewitt',
        profileImageId: null,
        profileImageUrl: null,
        newestAt: '2026-11-20T00:00:00Z',
        items: [
          {
            kind: 'details',
            count: 1,
            newestAt: '2026-11-20T00:00:00Z',
            sample: [{ id: 'd1', type: 'person', name: 'Aunt Rose' }],
          },
        ],
      },
    ];
    renderPage();

    const card = screen.getByRole('region', { name: 'Gathered from stories' });
    const prompt = await screen.findByRole('region', { name: /a question about/i });
    const myLegacies = screen.getByRole('heading', { name: 'My Legacies' });
    expect(prompt.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(card.compareDocumentPosition(myLegacies) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('renders as before when nothing is waiting', () => {
    renderPage();
    expect(screen.queryByRole('region', { name: 'Gathered from stories' })).not.toBeInTheDocument();
    expect(screen.queryByText(/gathered from stories/i)).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'My Legacies' })).toBeInTheDocument();
  });
  it('asks about the contributor legacy updated most recently, never an admirer one', async () => {
    legacyList.items = [
      makeLegacy('admirer-new', 'admirer', '2026-09-01T00:00:00Z', 'Admirer Newest'),
      makeLegacy('advocate-old', 'advocate', '2026-01-01T00:00:00Z', 'Advocate Old'),
      makeLegacy('creator-mid', 'creator', '2026-05-01T00:00:00Z', 'Creator Mid'),
    ];
    renderPage();

    expect(await screen.findByText(/a question for creator-mid\?/i)).toBeInTheDocument();
    expect(screen.getByText('For Creator Mid')).toBeInTheDocument();
    expect(questionRequests).toEqual(['creator-mid']);
  });

  it('shows no question card and makes no request when the member is an admirer everywhere', async () => {
    legacyList.items = [
      makeLegacy('a', 'admirer', '2026-01-01T00:00:00Z'),
      makeLegacy('b', 'admirer', '2026-02-01T00:00:00Z'),
    ];
    renderPage();

    expect(screen.getByRole('heading', { name: 'My Legacies' })).toBeInTheDocument();
    // Give a stray request a chance to happen.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(questionRequests).toEqual([]);
    expect(screen.queryByRole('region', { name: /a question about/i })).not.toBeInTheDocument();
  });

  it('shows no question card and makes no request when the member has no legacies', async () => {
    legacyList.items = [];
    renderPage();

    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(questionRequests).toEqual([]);
    expect(screen.queryByRole('region', { name: /a question about/i })).not.toBeInTheDocument();
  });

  it('shows the rest of Overview while the question is still loading', async () => {
    server.use(http.get(QUESTIONS, () => new Promise(() => {})));
    waiting.legacies = [
      {
        legacyId: 'legacy-1',
        name: 'Rose Hewitt',
        profileImageId: null,
        profileImageUrl: null,
        newestAt: '2026-11-20T00:00:00Z',
        items: [
          {
            kind: 'details',
            count: 1,
            newestAt: '2026-11-20T00:00:00Z',
            sample: [{ id: 'd1', type: 'person', name: 'Aunt Rose' }],
          },
        ],
      },
    ];
    renderPage();

    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Gathered from stories' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'My Legacies' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: new RegExp(LONG_NAME.slice(0, 30), 'i') })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('region', { name: /a question about/i })).not.toBeInTheDocument());
  });

  it('shows the rest of Overview when the question request fails', async () => {
    server.use(http.get(QUESTIONS, () => HttpResponse.json({ detail: 'boom' }, { status: 500 })));
    renderPage();

    expect(screen.getByRole('heading', { name: 'My Legacies' })).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByRole('region', { name: /a question about/i })).not.toBeInTheDocument();
  });
});
