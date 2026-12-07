import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import RemoveMyNameControl from './RemoveMyNameControl';
import { REMOVE_MY_NAME_COPY } from './tellerNameCopy';
import { removeMyTellerName } from '@/features/story/api/stories';

vi.mock('@/features/story/api/stories', () => ({
  removeMyTellerName: vi.fn(),
  getStories: vi.fn(),
  getScopedStories: vi.fn(),
  getStory: vi.fn(),
  getStoryStats: vi.fn(),
  getTopLegacies: vi.fn(),
  getPublicStories: vi.fn(),
  createStory: vi.fn(),
  updateStory: vi.fn(),
  deleteStory: vi.fn(),
}));

vi.mock('@/lib/api/client', () => ({
  ApiError: class ApiError extends Error {},
}));

const removeMock = vi.mocked(removeMyTellerName);

function renderControl() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
  render(
    <QueryClientProvider client={queryClient}>
      <RemoveMyNameControl storyId="story-1" />
    </QueryClientProvider>,
  );
  return { invalidate };
}

describe('RemoveMyNameControl', () => {
  beforeEach(() => {
    removeMock.mockReset();
  });

  it('confirms in a dialog before removing, then refreshes the story and lists', async () => {
    removeMock.mockResolvedValue(undefined);
    const user = userEvent.setup();
    const { invalidate } = renderControl();

    expect(screen.queryByText(REMOVE_MY_NAME_COPY.dialogBody)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: REMOVE_MY_NAME_COPY.action }));
    expect(screen.getByText(REMOVE_MY_NAME_COPY.dialogBody)).toBeInTheDocument();
    expect(removeMock).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: REMOVE_MY_NAME_COPY.confirm }));

    await waitFor(() => expect(removeMock).toHaveBeenCalledWith('story-1'));
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ['stories', 'detail', 'story-1'] }),
    );
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['stories', 'list'] });
    await waitFor(() =>
      expect(screen.queryByText(REMOVE_MY_NAME_COPY.dialogBody)).not.toBeInTheDocument(),
    );
  });

  it('does nothing when the dialog is cancelled', async () => {
    const user = userEvent.setup();
    renderControl();

    await user.click(screen.getByRole('button', { name: REMOVE_MY_NAME_COPY.action }));
    await user.click(screen.getByRole('button', { name: REMOVE_MY_NAME_COPY.cancel }));

    expect(removeMock).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.queryByText(REMOVE_MY_NAME_COPY.dialogBody)).not.toBeInTheDocument(),
    );
  });

  it('keeps the dialog open and says so when the request fails', async () => {
    removeMock.mockRejectedValue(new Error('boom'));
    const user = userEvent.setup();
    renderControl();

    await user.click(screen.getByRole('button', { name: REMOVE_MY_NAME_COPY.action }));
    await user.click(screen.getByRole('button', { name: REMOVE_MY_NAME_COPY.confirm }));

    expect(await screen.findByRole('alert')).toHaveTextContent(REMOVE_MY_NAME_COPY.error);
    expect(screen.getByText(REMOVE_MY_NAME_COPY.dialogBody)).toBeInTheDocument();
  });
});
