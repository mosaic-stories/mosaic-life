import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { HelmetProvider } from 'react-helmet-async';
import NotificationHistory from './NotificationHistory';

const mockNavigate = vi.fn();
const mockUpdateStatus = vi.fn();
const mockAcceptRequest = vi.fn();
const mockDeclineRequest = vi.fn();

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => mockNavigate };
});

vi.mock('@/features/notifications/hooks/useNotifications', () => ({
  useNotifications: () => ({
    data: [
      {
        id: 'notif-1',
        type: 'connection_request_received',
        title: 'New connection request',
        message: 'Sarah Chen wants to connect with you',
        link: null,
        actor_id: 'user-2',
        actor_name: 'Sarah Chen',
        actor_avatar_url: null,
        actor_username: 'sarah-chen',
        resource_type: 'connection_request',
        resource_id: 'request-1',
        status: 'unread',
        created_at: '2026-03-18T00:00:00Z',
      },
      {
        id: 'notif-named',
        type: 'story_teller_named',
        title: 'You were named as a teller',
        message: 'Sarah Chen added a story and named you as the one who told it',
        link: '/legacy/legacy-1/story/story-1',
        actor_id: 'user-2',
        actor_name: 'Sarah Chen',
        actor_avatar_url: null,
        actor_username: 'sarah-chen',
        resource_type: 'story',
        resource_id: 'story-1',
        status: 'unread',
        created_at: '2026-03-18T00:00:00Z',
      },
      {
        id: 'notif-removed',
        type: 'story_teller_removed',
        title: 'A teller removed their name',
        message: 'Sam Lee removed their name from your story',
        link: '/legacy/legacy-1/story/story-2',
        actor_id: 'user-3',
        actor_name: 'Sam Lee',
        actor_avatar_url: null,
        actor_username: 'sam-lee',
        resource_type: 'story',
        resource_id: 'story-2',
        status: 'unread',
        created_at: '2026-03-18T00:00:00Z',
      },
    ],
    isLoading: false,
  }),
  useUpdateNotificationStatus: () => ({
    mutate: mockUpdateStatus,
  }),
}));

vi.mock('@/features/user-connections/hooks/useUserConnections', () => ({
  useIncomingRequests: () => ({
    data: [
      {
        id: 'request-1',
        from_user_id: 'user-2',
        from_user_name: 'Sarah Chen',
        from_user_username: 'sarah-chen',
        from_user_avatar_url: null,
        to_user_id: 'user-1',
        to_user_name: 'John Doe',
        to_user_username: 'john-doe',
        to_user_avatar_url: null,
        relationship_type: 'friend',
        message: 'Hi',
        status: 'pending',
        created_at: '2026-03-18T00:00:00Z',
      },
    ],
    isLoading: false,
  }),
  useAcceptRequest: () => ({ mutate: mockAcceptRequest, isPending: false }),
  useDeclineRequest: () => ({ mutate: mockDeclineRequest, isPending: false }),
}));

function renderHistory() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <HelmetProvider>
        <MemoryRouter>
          <NotificationHistory />
        </MemoryRouter>
      </HelmetProvider>
    </QueryClientProvider>
  );
}

describe('NotificationHistory', () => {
  beforeEach(() => {
    mockNavigate.mockReset();
    mockUpdateStatus.mockReset();
    mockAcceptRequest.mockReset();
    mockDeclineRequest.mockReset();
  });

  it('resolves fallback links for connection request notifications', async () => {
    const user = userEvent.setup();
    renderHistory();

    await user.click(screen.getByRole('button', { name: /new connection request/i }));

    expect(mockUpdateStatus).toHaveBeenCalledWith({
      notificationId: 'notif-1',
      status: 'read',
    });
    expect(mockNavigate).toHaveBeenCalledWith(
      '/my/conversations?tab=requests&filter=all&focus=incoming&request=request-1'
    );
  });

  it('shows inline accept and decline actions for pending incoming requests', () => {
    renderHistory();

    expect(screen.getByRole('button', { name: 'Accept' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Decline' })).toBeInTheDocument();
  });

  it('calls accept mutation with the correct resource_id', async () => {
    const user = userEvent.setup();
    renderHistory();

    await user.click(screen.getByRole('button', { name: 'Accept' }));

    expect(mockAcceptRequest).toHaveBeenCalledWith(
      'request-1',
      expect.objectContaining({ onSuccess: expect.any(Function) })
    );
    expect(mockDeclineRequest).not.toHaveBeenCalled();
  });

  it('calls decline mutation with the correct resource_id', async () => {
    const user = userEvent.setup();
    renderHistory();

    await user.click(screen.getByRole('button', { name: 'Decline' }));

    expect(mockDeclineRequest).toHaveBeenCalledWith(
      'request-1',
      expect.objectContaining({ onSuccess: expect.any(Function) })
    );
    expect(mockAcceptRequest).not.toHaveBeenCalled();
  });

  it('opens the story for a story_teller_named notification', async () => {
    const user = userEvent.setup();
    renderHistory();

    await user.click(screen.getByRole('button', { name: /you were named as a teller/i }));

    expect(mockUpdateStatus).toHaveBeenCalledWith({
      notificationId: 'notif-named',
      status: 'read',
    });
    expect(mockNavigate).toHaveBeenCalledWith('/legacy/legacy-1/story/story-1');
  });

  it('opens the story for a story_teller_removed notification', async () => {
    const user = userEvent.setup();
    renderHistory();

    await user.click(screen.getByRole('button', { name: /a teller removed their name/i }));

    expect(mockNavigate).toHaveBeenCalledWith('/legacy/legacy-1/story/story-2');
  });
});
