import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { makeEntity, makeWorld } from '@/features/knowledge/testing';
import { FakeEventSource } from '@/features/knowledge/components/liveTesting';
import { useWorldLive } from '@/features/knowledge/hooks/useWorldLive';

import LegacySidebar from './LegacySidebar';

vi.mock('@/components/UserLink', () => ({
  default: ({ displayName }: { displayName: string }) => <div>{displayName}</div>,
}));

const legacy = {
  id: 'legacy-1',
  name: 'Test Legacy',
  biography: 'An amazing person',
  birth_date: null,
  death_date: null,
  created_by: 'user-1',
  created_at: '2026-03-09T00:00:00Z',
  updated_at: '2026-03-09T00:00:00Z',
  visibility: 'public' as const,
  story_count: 0,
  members: [
    {
      user_id: 'user-1',
      email: 'creator@example.com',
      name: 'Jordan Doe',
      username: 'jordan-doe',
      avatar_url: null,
      role: 'creator' as const,
      joined_at: '2026-03-09T00:00:00Z',
    },
  ],
  gender: 'female',
  profile_image_url: null,
};

function renderSidebar(props: { canAnswerQuestions?: boolean } = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  function Page() {
    // The page holds the legacy's World subscription (People & Places).
    useWorldLive('legacy-1', true);
    return (
      <LegacySidebar
        legacy={legacy}
        legacyId="legacy-1"
        onMembersClick={vi.fn()}
        {...props}
      />
    );
  }
  const view = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <Page />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, queryClient };
}

describe('LegacySidebar question card', () => {
  const QUESTIONS = mswPath(worldPaths.questions);
  let asked: number;
  let text: string;

  beforeEach(() => {
    FakeEventSource.all = [];
    vi.stubGlobal('EventSource', FakeEventSource);
    asked = 0;
    text = 'Where did Karen call home?';
    server.use(
      http.get(QUESTIONS, () => {
        asked += 1;
        return HttpResponse.json({
          viewer: { role: 'advocate', can_review: true },
          questions: [
            {
              id: 'q_home',
              lens: null,
              kind: 'starter',
              text,
              gap: null,
              answer_with: ['story', 'conversation'],
            },
          ],
          has_more: false,
        });
      }),
      http.get(mswPath(worldPaths.snapshot), () => HttpResponse.json(makeWorld([makeEntity()]))),
      http.get(mswPath(worldPaths.myState), () => HttpResponse.json({}, { status: 404 })),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows the question card to an advocate or above', async () => {
    renderSidebar({ canAnswerQuestions: true });
    expect(await screen.findByText(/Where did Karen call home\?/)).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /question about Test Legacy/i })).toBeInTheDocument();
  });

  it('shows nothing to an admirer and makes no questions request', async () => {
    renderSidebar({ canAnswerQuestions: false });
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole('region', { name: /question about/i })).not.toBeInTheDocument();
    expect(asked).toBe(0);
  });

  it('asks again on the page\'s own World events and opens no stream of its own', async () => {
    renderSidebar({ canAnswerQuestions: true });
    await screen.findByText(/Where did Karen call home\?/);
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    const before = asked;

    text = 'What made Karen laugh?';
    act(() => FakeEventSource.last().emit('story.updated', { kind: 'story', id: 'story-1' }));

    expect(await screen.findByText(/What made Karen laugh\?/)).toBeInTheDocument();
    expect(asked).toBeGreaterThan(before);
    // Still the one stream the page opened.
    expect(FakeEventSource.all).toHaveLength(1);
  });
});

describe('LegacySidebar', () => {
  it('hides management links for viewers who are not members', () => {
    render(
      <MemoryRouter>
        <LegacySidebar
          legacy={legacy}
          legacyId="legacy-1"
          canManageLegacy={false}
          canInviteMembers={false}
          onMembersClick={vi.fn()}
        />
      </MemoryRouter>
    );

    expect(screen.queryByText('Edit biography')).not.toBeInTheDocument();
    expect(screen.queryByText('Invite someone')).not.toBeInTheDocument();
  });

  it('shows edit and invite links for creators', () => {
    render(
      <MemoryRouter>
        <LegacySidebar
          legacy={legacy}
          legacyId="legacy-1"
          canManageLegacy={true}
          canInviteMembers={true}
          onMembersClick={vi.fn()}
        />
      </MemoryRouter>
    );

    expect(screen.getByText('Edit biography')).toBeInTheDocument();
    expect(screen.getByText('Invite someone')).toBeInTheDocument();
  });

  it('shows invite without legacy editing for non-creator managers', () => {
    render(
      <MemoryRouter>
        <LegacySidebar
          legacy={legacy}
          legacyId="legacy-1"
          canManageLegacy={false}
          canInviteMembers={true}
          onMembersClick={vi.fn()}
        />
      </MemoryRouter>
    );

    expect(screen.queryByText('Edit biography')).not.toBeInTheDocument();
    expect(screen.getByText('Invite someone')).toBeInTheDocument();
  });
});
