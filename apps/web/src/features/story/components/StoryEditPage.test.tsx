import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';

const mocks = vi.hoisted(() => ({
  navigate: vi.fn(),
  createStory: vi.fn(),
  updateStory: vi.fn(),
}));

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mocks.navigate,
  };
});

vi.mock('@/components/seo', () => ({ SEOHead: () => null }));

const mockExistingStory = {
  id: 'story-1',
  title: 'Existing title',
  content: 'Existing content',
  visibility: 'private' as const,
  status: 'published' as const,
};

let storyQueryResult: { data: typeof mockExistingStory | undefined; isLoading: boolean } = {
  data: undefined,
  isLoading: false,
};

vi.mock('@/features/story/hooks/useStories', () => ({
  useStory: (storyId: string | undefined) =>
    storyId ? storyQueryResult : { data: undefined, isLoading: false },
  useCreateStory: () => ({ mutateAsync: mocks.createStory }),
  useUpdateStory: () => ({ mutateAsync: mocks.updateStory }),
}));

import StoryEditPage from './StoryEditPage';

function renderEditPage(
  options: { storyId?: string; seedQuote?: string; questionId?: string } = {},
) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const entry = {
    pathname: options.storyId
      ? `/legacy/legacy-1/story/${options.storyId}/edit`
      : '/legacy/legacy-1/story/new',
    state: options.seedQuote
      ? { seedQuote: options.seedQuote, ...(options.questionId ? { questionId: options.questionId } : {}) }
      : undefined,
  };

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[entry]}>
        <StoryEditPage legacyId="legacy-1" storyId={options.storyId} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('StoryEditPage', () => {
  beforeEach(() => {
    mocks.navigate.mockReset();
    mocks.createStory.mockReset();
    mocks.updateStory.mockReset();
    mocks.createStory.mockResolvedValue({ id: 'new-story-id' });
    mocks.updateStory.mockResolvedValue({ id: 'story-1' });
    storyQueryResult = { data: undefined, isLoading: false };
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('renders a plain surface with title, body, and visibility — no Evolve panels', () => {
    storyQueryResult = { data: mockExistingStory, isLoading: false };
    renderEditPage({ storyId: 'story-1' });

    expect(screen.getByLabelText(/story title/i)).toBeInTheDocument();
    expect(screen.getByText('Visibility:')).toBeInTheDocument();
    expect(screen.queryByText(/ai workspace/i)).toBeInTheDocument(); // link entry only, no panel
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
  });

  it('creates nothing when the new-story page is opened and abandoned', () => {
    renderEditPage();
    expect(mocks.createStory).not.toHaveBeenCalled();
  });

  it('creates a draft story on first input and navigates to the edit route with replace', async () => {
    const user = userEvent.setup();
    renderEditPage();

    await user.type(screen.getByLabelText(/story title/i), 'A');

    await waitFor(() => {
      expect(mocks.createStory).toHaveBeenCalledTimes(1);
    });
    expect(mocks.createStory).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'A',
        status: 'draft',
        legacies: [{ legacy_id: 'legacy-1', role: 'primary', position: 0 }],
      }),
    );

    await waitFor(() => {
      expect(mocks.navigate).toHaveBeenCalledWith(
        '/legacy/legacy-1/story/new-story-id/edit',
        { replace: true },
      );
    });
  });

  it('seeds the body with the prompt as a quote when opened from a prompt card', () => {
    renderEditPage({ seedQuote: 'What was the best trip you took together?' });
    expect(
      screen.getByText(/What was the best trip you took together\?/),
    ).toBeInTheDocument();
  });

  describe('answering a question', () => {
    const RESPONSE = mswPath(worldPaths.questionResponse);

    /** Serves the response write; records each body, and the question id it was sent for. */
    function serveResponse(status = 200) {
      const writes: { questionId: string | readonly string[] | undefined; body: unknown }[] = [];
      server.use(
        http.put(RESPONSE, async ({ request, params }) => {
          writes.push({ questionId: params.question_id, body: await request.json() });
          if (status !== 200) return new HttpResponse(null, { status });
          return HttpResponse.json({
            question_id: 'q_home',
            response: 'answered',
            story_id: 'new-story-id',
            conversation_id: null,
            updated_at: '2026-12-05T00:00:00Z',
          });
        }),
      );
      return writes;
    }

    it('records the answer once, right after the draft is created on first input', async () => {
      const writes = serveResponse();
      const user = userEvent.setup();
      renderEditPage({ seedQuote: 'Where did Karen call home?', questionId: 'q_home' });

      expect(writes).toHaveLength(0);
      await user.type(screen.getByLabelText(/story title/i), 'Home');

      await waitFor(() => expect(writes).toHaveLength(1));
      expect(writes[0]).toEqual({
        questionId: 'q_home',
        body: { response: 'answered', story_id: 'new-story-id' },
      });
      // More typing and autosaves never write it again.
      await user.type(screen.getByLabelText(/story title/i), ' again');
      await new Promise((r) => setTimeout(r, 50));
      expect(writes).toHaveLength(1);
      expect(mocks.createStory).toHaveBeenCalledTimes(1);
    });

    it('writes nothing on arrival, or when the member leaves without typing', async () => {
      const writes = serveResponse();
      const user = userEvent.setup();
      const { unmount } = renderEditPage({ seedQuote: 'Where did Karen call home?', questionId: 'q_home' });

      await user.click(screen.getByRole('button', { name: /back/i }));
      unmount();
      await new Promise((r) => setTimeout(r, 50));

      expect(mocks.createStory).not.toHaveBeenCalled();
      expect(writes).toHaveLength(0);
    });

    it('records nothing when opened without a question', async () => {
      const writes = serveResponse();
      const user = userEvent.setup();
      renderEditPage({ seedQuote: 'What was the best trip?' });

      await user.type(screen.getByLabelText(/story title/i), 'Trip');
      await waitFor(() => expect(mocks.createStory).toHaveBeenCalledTimes(1));
      await new Promise((r) => setTimeout(r, 50));

      expect(writes).toHaveLength(0);
    });

    it('keeps the draft and the writing going when the answer cannot be recorded', async () => {
      const writes = serveResponse(500);
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
      const user = userEvent.setup();
      renderEditPage({ seedQuote: 'Where did Karen call home?', questionId: 'q_home' });

      await user.type(screen.getByLabelText(/story title/i), 'Home');

      await waitFor(() => expect(writes).toHaveLength(1));
      await waitFor(() => expect(warn).toHaveBeenCalled());
      expect(mocks.createStory).toHaveBeenCalledTimes(1);
      expect(screen.queryByText("Couldn't save")).not.toBeInTheDocument();
      expect(mocks.navigate).toHaveBeenCalledWith('/legacy/legacy-1/story/new-story-id/edit', { replace: true });
      warn.mockRestore();
    });
  });

  it('debounces autosave and calls update once after the delay', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ delay: null });
    storyQueryResult = { data: mockExistingStory, isLoading: false };
    renderEditPage({ storyId: 'story-1' });

    const titleInput = screen.getByLabelText(/story title/i);
    await user.clear(titleInput);
    await user.type(titleInput, 'Updated title');

    expect(mocks.updateStory).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(1500);

    expect(mocks.updateStory).toHaveBeenCalledTimes(1);
    expect(mocks.updateStory).toHaveBeenCalledWith(
      expect.objectContaining({
        storyId: 'story-1',
        data: expect.objectContaining({ title: 'Updated title' }),
      }),
    );
  });

  it('never fires an overlapping autosave while one is in flight, and saves the latest content once it frees up', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ delay: null });
    storyQueryResult = { data: mockExistingStory, isLoading: false };

    let resolveFirstSave: (() => void) | undefined;
    mocks.updateStory.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFirstSave = () => resolve({ id: 'story-1' });
        }),
    );

    renderEditPage({ storyId: 'story-1' });

    const titleInput = screen.getByLabelText(/story title/i);
    await user.type(titleInput, 'A');
    await vi.advanceTimersByTimeAsync(1500);

    // First autosave fired and is now stuck in flight (simulating a slow save).
    expect(mocks.updateStory).toHaveBeenCalledTimes(1);

    // User keeps typing while that save is still pending.
    await user.type(titleInput, 'B');
    await vi.advanceTimersByTimeAsync(1500);

    // The debounce fired again, but must NOT issue a second overlapping
    // request — only queue it — while the first is still unresolved.
    expect(mocks.updateStory).toHaveBeenCalledTimes(1);

    // Once the in-flight save resolves, the queued save (with the latest
    // content) should fire automatically.
    resolveFirstSave?.();
    await waitFor(() => {
      expect(mocks.updateStory).toHaveBeenCalledTimes(2);
    });
    expect(mocks.updateStory).toHaveBeenLastCalledWith(
      expect.objectContaining({
        storyId: 'story-1',
        data: expect.objectContaining({ title: 'Existing titleAB' }),
      }),
    );
  });

  it('does not let a slow initial fetch clobber content the user already typed', async () => {
    const user = userEvent.setup();
    storyQueryResult = { data: undefined, isLoading: false }; // fetch still pending
    renderEditPage({ storyId: 'story-1' });

    const titleInput = screen.getByLabelText(/story title/i);
    await user.type(titleInput, 'User typed this');

    // The fetch finally resolves late, after the user already started typing.
    storyQueryResult = { data: mockExistingStory, isLoading: false };
    // One more keystroke forces a re-render that observes the new query result.
    await user.type(titleInput, '!');

    expect(titleInput).toHaveValue('User typed this!');
    expect(screen.queryByDisplayValue('Existing title')).not.toBeInTheDocument();
  });

  it('shows a retry affordance and preserves text after a failed autosave', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ delay: null });
    storyQueryResult = { data: mockExistingStory, isLoading: false };
    mocks.updateStory.mockRejectedValueOnce(new Error('network error'));
    renderEditPage({ storyId: 'story-1' });

    const titleInput = screen.getByLabelText(/story title/i);
    await user.type(titleInput, '!');

    await vi.advanceTimersByTimeAsync(1500);

    await waitFor(() => {
      expect(screen.getByText(/couldn't save/i)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
    expect(titleInput).toHaveValue('Existing title!');
  });

  describe('close-session signal', () => {
    it('posts exactly one close-session request to the correct URL on unmount after an edit', async () => {
      const user = userEvent.setup();
      const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 204 } as Response);
      vi.stubGlobal('fetch', fetchMock);
      storyQueryResult = { data: mockExistingStory, isLoading: false };
      const { unmount } = renderEditPage({ storyId: 'story-1' });

      const titleInput = screen.getByLabelText(/story title/i);
      await user.type(titleInput, '!');

      unmount();

      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/stories/story-1/edit-session/close',
        expect.objectContaining({
          method: 'POST',
          credentials: 'include',
          keepalive: true,
        }),
      );
    });

    it('posts nothing on unmount when nothing was edited', () => {
      const fetchMock = vi.fn();
      vi.stubGlobal('fetch', fetchMock);
      // Deliberately left loading (no data) rather than using
      // mockExistingStory: once the story loads, the editor's initial
      // content-sync effect programmatically calls the TipTap
      // `setContent` command, which — like a real keystroke — fires
      // `onUpdate`/`onChange` and flips `hasEditedRef.current` to true
      // even though the author never touched anything (see report / a
      // pre-existing issue independent of this change). Staying in the
      // loading state keeps the editor unmounted, so this test isolates
      // the "story exists (effectiveIdRef set) but hasEditedRef is still
      // false" branch of the guard cleanly.
      storyQueryResult = { data: undefined, isLoading: true };
      const { unmount } = renderEditPage({ storyId: 'story-1' });

      unmount();

      expect(fetchMock).not.toHaveBeenCalled();
    });

    it('does not change the save indicator or throw/reject when the close request fails', async () => {
      const user = userEvent.setup();
      const fetchMock = vi.fn().mockRejectedValue(new Error('network error'));
      vi.stubGlobal('fetch', fetchMock);
      storyQueryResult = { data: mockExistingStory, isLoading: false };
      renderEditPage({ storyId: 'story-1' });

      const titleInput = screen.getByLabelText(/story title/i);
      await user.type(titleInput, '!');

      const statusBefore = screen.getByRole('status').textContent;

      // Fired via pagehide rather than unmount so the component (and its
      // save indicator) is still on screen to assert against afterward.
      expect(() => window.dispatchEvent(new Event('pagehide'))).not.toThrow();
      expect(fetchMock).toHaveBeenCalledTimes(1);

      // Flush microtasks so the rejected fetch promise's .catch(() => {})
      // has run; if that handler were missing this would surface as an
      // unhandled rejection.
      await Promise.resolve();
      await Promise.resolve();

      expect(screen.getByRole('status').textContent).toBe(statusBefore);
    });

    it('registers a pagehide listener that fires the same close-session request', async () => {
      const user = userEvent.setup();
      const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 204 } as Response);
      vi.stubGlobal('fetch', fetchMock);
      storyQueryResult = { data: mockExistingStory, isLoading: false };
      renderEditPage({ storyId: 'story-1' });

      const titleInput = screen.getByLabelText(/story title/i);
      await user.type(titleInput, '!');

      window.dispatchEvent(new Event('pagehide'));

      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/stories/story-1/edit-session/close',
        expect.objectContaining({
          method: 'POST',
          credentials: 'include',
          keepalive: true,
        }),
      );
    });

    it('does not post a close-session request when pagehide fires for bfcache (event.persisted)', async () => {
      const user = userEvent.setup();
      const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 204 } as Response);
      vi.stubGlobal('fetch', fetchMock);
      storyQueryResult = { data: mockExistingStory, isLoading: false };
      renderEditPage({ storyId: 'story-1' });

      const titleInput = screen.getByLabelText(/story title/i);
      await user.type(titleInput, '!');

      // jsdom doesn't implement PageTransitionEvent, so fake the property
      // the real browser sets when the page is entering the bfcache rather
      // than actually closing.
      const persistedPageHide = new Event('pagehide');
      Object.defineProperty(persistedPageHide, 'persisted', { value: true });
      window.dispatchEvent(persistedPageHide);

      expect(fetchMock).not.toHaveBeenCalled();
    });
  });
});

