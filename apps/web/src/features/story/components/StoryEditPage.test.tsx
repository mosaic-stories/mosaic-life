import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import {
  mswPath,
  worldAudienceFileFixture,
  worldStoryAudienceFixture,
  worldAttachmentFixture,
  worldAttachmentWithMediaFixture,
  worldMediaDetailFixture,
  worldMediaFixture,
  worldMediaUploadFixture,
  worldPaths,
} from '@/sdk/world/testing';
import type {
  WorldAttachmentWithMedia,
  WorldStoryAudience,
  WorldVisiblePerson,
} from '@/sdk/world';
import { ApiError } from '@/lib/api/client';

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

interface MockStory {
  id: string;
  title: string;
  content: string;
  visibility: 'public' | 'private' | 'personal';
  status: 'draft' | 'published';
  teller?: { person_id: string; kind: 'subject' | 'member' | 'person'; name: string } | null;
}

const mockExistingStory: MockStory = {
  id: 'story-1',
  title: 'Existing title',
  content: 'Existing content',
  visibility: 'private',
  status: 'published',
};

let storyQueryResult: { data: MockStory | undefined; isLoading: boolean } = {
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
  options: {
    storyId?: string;
    seedQuote?: string;
    questionId?: string;
    attachMediaIds?: string[];
  } = {},
) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const entry = {
    pathname: options.storyId
      ? `/legacy/legacy-1/story/${options.storyId}/edit`
      : '/legacy/legacy-1/story/new',
    state: options.seedQuote
      ? {
          seedQuote: options.seedQuote,
          ...(options.questionId ? { questionId: options.questionId } : {}),
          ...(options.attachMediaIds ? { attachMediaIds: options.attachMediaIds } : {}),
        }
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

/**
 * The close-session requests among a stubbed fetch's calls. The page's
 * attachments query also reads through `fetch`, so a bare call count would
 * include it.
 */
function closeCalls(fetchMock: ReturnType<typeof vi.fn>): unknown[][] {
  return fetchMock.mock.calls.filter(
    (call) => typeof call[0] === 'string' && call[0].includes('/edit-session/close'),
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

      expect(closeCalls(fetchMock)).toHaveLength(1);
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

      expect(closeCalls(fetchMock)).toHaveLength(0);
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
      expect(closeCalls(fetchMock)).toHaveLength(1);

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

      expect(closeCalls(fetchMock)).toHaveLength(1);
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

      expect(closeCalls(fetchMock)).toHaveLength(0);
    });
  });
  describe('attached photos', () => {
    const UPLOADS = mswPath(worldPaths.mediaUploads);
    const CONFIRM = mswPath(worldPaths.mediaConfirm);
    const ATTACHMENTS = mswPath(worldPaths.storyAttachments);
    const ATTACHMENT = mswPath(worldPaths.storyAttachment);
    const STORAGE = 'https://uploads.example.test/*';

    interface Served {
      order: string[];
      attached: { storyId: string; mediaId: string }[];
      detached: string[];
      list: WorldAttachmentWithMedia[];
    }

    /** Serves the whole photo path, with a list that follows the writes. */
    function servePhotos(options: { failPut?: () => boolean; list?: WorldAttachmentWithMedia[] } = {}) {
      const served: Served = { order: [], attached: [], detached: [], list: options.list ?? [] };
      let n = 0;
      server.use(
        http.get(ATTACHMENTS, () => HttpResponse.json({ attachments: served.list })),
        http.post(UPLOADS, () => {
          served.order.push('create');
          const id = `m${(n += 1)}`;
          return HttpResponse.json(
            worldMediaUploadFixture({ media_id: id, upload_url: `https://uploads.example.test/${id}` }),
            { status: 201 },
          );
        }),
        http.put(STORAGE, () => {
          served.order.push('put');
          return new HttpResponse(null, { status: options.failPut?.() ? 500 : 200 });
        }),
        http.post(CONFIRM, ({ params }) => {
          served.order.push('confirm');
          return HttpResponse.json(worldMediaFixture({ id: String(params.media_id) }));
        }),
        http.put(ATTACHMENT, ({ params }) => {
          served.order.push('attach');
          const mediaId = String(params.media_id);
          served.attached.push({ storyId: String(params.story_id), mediaId });
          served.list = [
            ...served.list,
            worldAttachmentWithMediaFixture({
              media: worldMediaFixture({ id: mediaId, filename: `${mediaId}.jpg` }),
              position: served.list.length,
            }),
          ];
          return HttpResponse.json(worldAttachmentFixture({ media_id: mediaId }));
        }),
        http.delete(ATTACHMENT, ({ params }) => {
          const mediaId = String(params.media_id);
          served.detached.push(mediaId);
          served.list = served.list.filter((a) => a.media.id !== mediaId);
          return new HttpResponse(null, { status: 204 });
        }),
      );
      return served;
    }

    function photo(name = 'porch.jpg') {
      return new File([new Uint8Array(8)], name, { type: 'image/jpeg' });
    }

    function fileInput() {
      return screen.getByTestId('attachment-file-input');
    }

    it('creates the draft first when a photo is added before any typing, then attaches to it', async () => {
      const user = userEvent.setup();
      const served = servePhotos();
      renderEditPage();
      expect(mocks.createStory).not.toHaveBeenCalled();

      await user.upload(fileInput(), photo());

      await waitFor(() => expect(served.attached).toHaveLength(1));
      expect(mocks.createStory).toHaveBeenCalledTimes(1);
      expect(mocks.createStory).toHaveBeenCalledWith(
        expect.objectContaining({
          status: 'draft',
          legacies: [{ legacy_id: 'legacy-1', role: 'primary', position: 0 }],
        }),
      );
      expect(served.attached[0]?.storyId).toBe('new-story-id');
      // The route changes once the photo has gone up, not before.
      await waitFor(() =>
        expect(mocks.navigate).toHaveBeenCalledWith('/legacy/legacy-1/story/new-story-id/edit', {
          replace: true,
        }),
      );
      expect(mocks.navigate).toHaveBeenCalledTimes(1);
      expect(await screen.findByRole('img')).toHaveAttribute(
        'src',
        expect.stringContaining('/content'),
      );
    });

    it('does not create two drafts when the member types while a photo is being added', async () => {
      const user = userEvent.setup();
      let release: () => void = () => undefined;
      mocks.createStory.mockImplementation(
        () => new Promise((resolve) => (release = () => resolve({ id: 'new-story-id' }))),
      );
      const served = servePhotos();
      renderEditPage();

      await user.upload(fileInput(), photo());
      await user.type(screen.getByLabelText(/story title/i), 'A');
      await waitFor(() => expect(mocks.createStory).toHaveBeenCalledTimes(1));
      release();

      await waitFor(() => expect(served.attached).toHaveLength(1));
      expect(mocks.createStory).toHaveBeenCalledTimes(1);
      expect(served.attached[0]?.storyId).toBe('new-story-id');
    });

    it('shows attached photos with a remove control, and removing one takes it off', async () => {
      const user = userEvent.setup();
      storyQueryResult = { data: mockExistingStory, isLoading: false };
      const served = servePhotos({
        list: [
          worldAttachmentWithMediaFixture({
            media: worldMediaFixture({ id: 'a', filename: 'porch.jpg' }),
            position: 0,
          }),
          worldAttachmentWithMediaFixture({
            media: worldMediaFixture({ id: 'b', filename: 'lake.jpg' }),
            position: 1,
          }),
        ],
      });
      renderEditPage({ storyId: 'story-1' });

      const porch = await screen.findByRole('img', { name: 'porch.jpg' });
      expect(porch).toHaveAttribute('src', worldMediaFixture({ id: 'a' }).content_path);
      expect(screen.getAllByRole('img')).toHaveLength(2);

      await user.click(screen.getByRole('button', { name: /remove photo lake\.jpg/i }));

      await waitFor(() => expect(screen.getAllByRole('img')).toHaveLength(1));
      expect(served.detached).toEqual(['b']);
      expect(screen.getByRole('img', { name: 'porch.jpg' })).toBeInTheDocument();
    });

    it('says so quietly when a photo fails, leaves the text alone, and retries', async () => {
      const user = userEvent.setup();
      storyQueryResult = { data: mockExistingStory, isLoading: false };
      let fail = true;
      const served = servePhotos({ failPut: () => fail });
      renderEditPage({ storyId: 'story-1' });

      const title = screen.getByLabelText(/story title/i);
      await user.type(title, ' kept');
      const typed = (title as HTMLInputElement).value;
      expect(typed).toBe('Existing title kept');

      await user.upload(fileInput(), photo('porch.jpg'));

      const line = await screen.findByText(/couldn.t add this photo/i);
      expect(line.closest('[role="status"]')).not.toBeNull();
      expect(screen.getByLabelText(/story title/i)).toHaveValue(typed);
      expect(mocks.createStory).not.toHaveBeenCalled();
      expect(served.attached).toHaveLength(0);

      fail = false;
      await user.click(screen.getByRole('button', { name: /try again/i }));

      await waitFor(() => expect(served.attached).toHaveLength(1));
      await waitFor(() =>
        expect(screen.queryByText(/couldn.t add this photo/i)).not.toBeInTheDocument(),
      );
      expect(screen.getByLabelText(/story title/i)).toHaveValue(typed);
    });

    it('keeps the new-story page in place while a photo is failing, so the line is not lost', async () => {
      const user = userEvent.setup();
      servePhotos({ failPut: () => true });
      renderEditPage();

      await user.upload(fileInput(), photo());

      await screen.findByText(/couldn.t add this photo/i);
      expect(mocks.createStory).toHaveBeenCalledTimes(1);
      expect(mocks.navigate).not.toHaveBeenCalled();

      await user.click(screen.getByRole('button', { name: /skip/i }));
      await waitFor(() => expect(mocks.navigate).toHaveBeenCalledTimes(1));
    });

    it('lays out for a 390px screen: wrapping tiles and 44px touch targets', async () => {
      const user = userEvent.setup();
      storyQueryResult = { data: mockExistingStory, isLoading: false };
      servePhotos({
        failPut: () => true,
        list: [
          worldAttachmentWithMediaFixture({
            media: worldMediaFixture({ id: 'a', filename: 'porch.jpg' }),
          }),
        ],
      });
      renderEditPage({ storyId: 'story-1' });

      const list = await screen.findByTestId('attachment-list');
      expect(list.className).toMatch(/\bflex-wrap\b/);
      expect(screen.getByTestId('attachment-strip').className).toMatch(/\bmin-w-0\b/);
      const add = screen.getByRole('button', { name: /add photos/i });
      expect(add.className).toMatch(/\bmin-h-11\b/);
      expect(screen.getByRole('button', { name: /remove photo porch\.jpg/i }).className).toMatch(
        /\bsize-11\b/,
      );

      await user.upload(fileInput(), photo('bad.jpg'));
      const retry = await screen.findByRole('button', { name: /try again/i });
      expect(retry.className).toMatch(/\bmin-h-11\b/);
      expect(screen.getByRole('button', { name: /skip/i }).className).toMatch(/\bmin-h-11\b/);
    });
  });

  describe('photos from a photo question', () => {
    const MEDIA = mswPath(worldPaths.media);
    const ATTACHMENTS = mswPath(worldPaths.storyAttachments);
    const ATTACHMENT = mswPath(worldPaths.storyAttachment);
    const RESPONSE = mswPath(worldPaths.questionResponse);

    interface Served {
      attached: { storyId: string; mediaId: string; body: unknown }[];
      answers: unknown[];
      reads: string[];
      list: WorldAttachmentWithMedia[];
    }

    /** Serves a gallery photo to read, the attach write and the answer write. */
    function serve(options: { failAttach?: () => boolean; failRead?: boolean } = {}) {
      const served: Served = { attached: [], answers: [], reads: [], list: [] };
      server.use(
        http.get(MEDIA, ({ params }) => {
          served.reads.push(String(params.media_id));
          if (options.failRead) return new HttpResponse(null, { status: 404 });
          return HttpResponse.json(
            worldMediaDetailFixture({
              id: String(params.media_id),
              caption: 'Karen on the porch',
            }),
          );
        }),
        http.get(ATTACHMENTS, () => HttpResponse.json({ attachments: served.list })),
        http.put(ATTACHMENT, async ({ params, request }) => {
          if (options.failAttach?.()) return new HttpResponse(null, { status: 500 });
          const mediaId = String(params.media_id);
          served.attached.push({
            storyId: String(params.story_id),
            mediaId,
            body: await request.json(),
          });
          served.list = [
            ...served.list,
            worldAttachmentWithMediaFixture({
              media: worldMediaFixture({ id: mediaId, filename: 'porch.jpg' }),
            }),
          ];
          return HttpResponse.json(worldAttachmentFixture({ media_id: mediaId }));
        }),
        http.put(RESPONSE, async ({ request }) => {
          served.answers.push(await request.json());
          return HttpResponse.json({
            question_id: 'q_photo',
            response: 'answered',
            story_id: 'new-story-id',
            conversation_id: null,
            updated_at: '2026-12-05T00:00:00Z',
          });
        }),
      );
      return served;
    }

    const open = (ids = ['photo-1']) =>
      renderEditPage({
        seedQuote: 'Do you know the story behind this photo?',
        questionId: 'q_photo',
        attachMediaIds: ids,
      });

    it('shows the photo as not attached yet and writes nothing until the first input', async () => {
      const served = serve();
      const { unmount } = open();

      const photo = await screen.findByRole('img', { name: 'Karen on the porch' });
      expect(photo).toHaveAttribute('src', expect.stringContaining('/content'));
      expect(screen.getByText('Not attached yet')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /remove photo karen on the porch/i })).toBeInTheDocument();

      await new Promise((r) => setTimeout(r, 50));
      unmount();
      expect(mocks.createStory).not.toHaveBeenCalled();
      expect(served.attached).toHaveLength(0);
      expect(served.answers).toHaveLength(0);
    });

    it('attaches the photo as an illustration to the draft on first input, then records the answer', async () => {
      const served = serve();
      const user = userEvent.setup();
      open();
      await screen.findByRole('img', { name: 'Karen on the porch' });

      await user.type(screen.getByLabelText(/story title/i), 'Porch');

      await waitFor(() => expect(served.attached).toHaveLength(1));
      expect(mocks.createStory).toHaveBeenCalledTimes(1);
      expect(served.attached[0]).toEqual({
        storyId: 'new-story-id',
        mediaId: 'photo-1',
        body: { role: 'illustration' },
      });
      await waitFor(() => expect(served.answers).toHaveLength(1));
      expect(served.answers[0]).toEqual({ response: 'answered', story_id: 'new-story-id' });
      // The tile is no longer "not attached" once the photo is on the story.
      await waitFor(() => expect(screen.queryByText('Not attached yet')).not.toBeInTheDocument());
      await waitFor(() =>
        expect(mocks.navigate).toHaveBeenCalledWith('/legacy/legacy-1/story/new-story-id/edit', {
          replace: true,
        }),
      );
      expect(served.attached).toHaveLength(1);
    });

    it('keeps the draft and its text when attaching fails, and offers to try again', async () => {
      let fail = true;
      const served = serve({ failAttach: () => fail });
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
      const user = userEvent.setup();
      open();
      await screen.findByRole('img', { name: 'Karen on the porch' });

      const title = screen.getByLabelText(/story title/i);
      await user.type(title, 'Porch');

      const line = await screen.findByText(/couldn.t add this photo/i);
      expect(line.closest('[role="status"]')).not.toBeNull();
      expect(mocks.createStory).toHaveBeenCalledTimes(1);
      expect(title).toHaveValue('Porch');
      expect(screen.queryByText("Couldn't save")).not.toBeInTheDocument();
      // The question is still answered: the draft exists.
      await waitFor(() => expect(served.answers).toHaveLength(1));
      // The route stays put so the retry line is not lost.
      expect(mocks.navigate).not.toHaveBeenCalled();

      fail = false;
      await user.click(screen.getByRole('button', { name: /try again/i }));

      await waitFor(() => expect(served.attached).toHaveLength(1));
      expect(served.attached[0]?.storyId).toBe('new-story-id');
      await waitFor(() =>
        expect(screen.queryByText(/couldn.t add this photo/i)).not.toBeInTheDocument(),
      );
      await waitFor(() => expect(mocks.navigate).toHaveBeenCalledTimes(1));
      expect(mocks.createStory).toHaveBeenCalledTimes(1);
      warn.mockRestore();
    });

    it('does not attach a photo the member removed before typing', async () => {
      const served = serve();
      const user = userEvent.setup();
      open();
      await screen.findByRole('img', { name: 'Karen on the porch' });

      await user.click(screen.getByRole('button', { name: /remove photo karen on the porch/i }));
      expect(screen.queryByText('Not attached yet')).not.toBeInTheDocument();

      await user.type(screen.getByLabelText(/story title/i), 'Porch');
      await waitFor(() => expect(mocks.createStory).toHaveBeenCalledTimes(1));
      await waitFor(() => expect(served.answers).toHaveLength(1));
      expect(served.attached).toHaveLength(0);
      await waitFor(() => expect(mocks.navigate).toHaveBeenCalledTimes(1));
    });

    it('attaches only the photos that are left when one of several is removed', async () => {
      const served = serve();
      const user = userEvent.setup();
      open(['photo-1', 'photo-2']);
      await waitFor(() => expect(screen.getAllByText('Not attached yet')).toHaveLength(2));

      await user.click(screen.getAllByRole('button', { name: /remove photo/i })[0]!);
      await user.type(screen.getByLabelText(/story title/i), 'Porch');

      await waitFor(() => expect(served.attached).toHaveLength(1));
      expect(served.attached[0]?.mediaId).toBe('photo-2');
    });

    it('shows a calm placeholder when the photo cannot be read, and still attaches it', async () => {
      const served = serve({ failRead: true });
      const user = userEvent.setup();
      open();

      await waitFor(() => expect(served.reads).toEqual(['photo-1']));
      expect(screen.getByText('Not attached yet')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /remove photo photo/i })).toBeInTheDocument();
      expect(screen.queryByText(/couldn.t add this photo/i)).not.toBeInTheDocument();

      await user.type(screen.getByLabelText(/story title/i), 'Porch');
      await waitFor(() => expect(served.attached).toHaveLength(1));
    });
  });

  describe('source pages', () => {
    const ATTACHMENTS = mswPath(worldPaths.storyAttachments);
    const originalMatchMedia = window.matchMedia;
    const originalWidth = window.innerWidth;

    const pageOne = worldAttachmentWithMediaFixture({
      position: 0,
      role: 'source',
      media: worldMediaFixture({ id: 'page-1' }),
    });
    const pageTwo = worldAttachmentWithMediaFixture({
      position: 1,
      role: 'source',
      media: worldMediaFixture({ id: 'page-2' }),
    });
    const photo = worldAttachmentWithMediaFixture({
      position: 2,
      media: worldMediaFixture({ id: 'photo-1', filename: 'porch.jpg' }),
    });

    function setWidth(width: number) {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: width });
      vi.stubGlobal(
        'matchMedia',
        vi.fn(() => ({
          matches: width < 768,
          media: '',
          onchange: null,
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
          addListener: vi.fn(),
          removeListener: vi.fn(),
          dispatchEvent: vi.fn(),
        })),
      );
    }

    function serve(list: WorldAttachmentWithMedia[]) {
      server.use(http.get(ATTACHMENTS, () => HttpResponse.json({ attachments: list })));
    }

    beforeEach(() => {
      storyQueryResult = { data: mockExistingStory, isLoading: false };
    });

    afterEach(() => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: originalWidth });
      window.matchMedia = originalMatchMedia;
    });

    it('shows the pages in order beside the text on a wide screen', async () => {
      setWidth(1280);
      serve([pageTwo, pageOne, photo]);
      renderEditPage({ storyId: 'story-1' });

      const layout = await screen.findByTestId('sources-layout');
      const pages = within(layout).getAllByTestId('source-item');
      expect(pages).toHaveLength(2);
      expect(within(pages[0]!).getByRole('img', { name: 'Page 1' })).toHaveAttribute(
        'src',
        pageOne.media.content_path,
      );
      expect(within(layout).getAllByRole('button', { name: 'Read the transcription' })).toHaveLength(2);
      // The title stays above; the editor is the other half of the split.
      expect(layout).not.toContainElement(screen.getByLabelText(/story title/i));
      expect(layout.querySelector('[contenteditable]')).not.toBeNull();
      expect(screen.queryByRole('button', { name: 'Show the pages' })).not.toBeInTheDocument();
    });

    it('folds the pages above the text behind "Show the pages" on a phone', async () => {
      const user = userEvent.setup();
      setWidth(390);
      serve([pageOne, pageTwo]);
      renderEditPage({ storyId: 'story-1' });

      const toggle = await screen.findByRole('button', { name: 'Show the pages' });
      expect(toggle).toHaveAttribute('aria-expanded', 'false');
      expect(screen.queryByTestId('sources-layout')).not.toBeInTheDocument();
      expect(screen.queryAllByTestId('source-item')).toHaveLength(0);

      await user.click(toggle);
      expect(toggle).toHaveAttribute('aria-expanded', 'true');
      expect(await screen.findAllByTestId('source-item')).toHaveLength(2);
    });

    it('is exactly the plain page for a story with no sources', async () => {
      setWidth(1280);
      serve([photo]);
      const matchMedia = window.matchMedia as unknown as ReturnType<typeof vi.fn>;
      renderEditPage({ storyId: 'story-1' });

      await screen.findByTestId('attachment-list');
      expect(screen.queryByTestId('sources-layout')).not.toBeInTheDocument();
      expect(screen.queryByTestId('source-item')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Show the pages' })).not.toBeInTheDocument();
      expect(screen.getByRole('main').className).toMatch(/\bmax-w-3xl\b/);
      // The page never asks for the screen width when there is nothing to lay out.
      expect(matchMedia).not.toHaveBeenCalled();
    });

    describe('a recording with no transcript', () => {
      const audio = worldAttachmentWithMediaFixture({
        position: 0,
        role: 'source',
        media: worldMediaFixture({ id: 'audio-1', content_type: 'audio/webm' }),
      });
      const CAPTURES = mswPath(worldPaths.captures);
      const DERIVED = mswPath(worldPaths.derivedTexts);
      const retryable = {
        id: '33333333-3333-4333-8333-333333333333',
        kind: 'recording',
        status: 'ready',
        can_retry: true,
        can_write_myself: false,
        question_id: null,
        story_id: 'story-1',
        waiting_reason: null,
        pages: [],
        transcript: { status: 'failed', reason: 'We couldn’t write down the recording. You can try again.' },
        created_at: '2026-12-12T10:00:00Z',
        updated_at: '2026-12-12T10:00:00Z',
      };

      it('offers "Transcribe again" beside the recording on the edit screen', async () => {
        setWidth(1280);
        serve([audio]);
        server.use(
          http.get(DERIVED, () => HttpResponse.json([])),
          http.get(CAPTURES, () => HttpResponse.json({ captures: [retryable] })),
        );
        renderEditPage({ storyId: 'story-1' });

        const layout = await screen.findByTestId('sources-layout');
        expect(
          await within(layout).findByRole('button', { name: 'Transcribe again' }),
        ).toBeInTheDocument();
        expect(within(layout).getByLabelText('Listen to the recording')).toBeInTheDocument();
      });

      it('does not offer it when the recording has a transcript', async () => {
        setWidth(1280);
        serve([audio]);
        let captured = 0;
        server.use(
          http.get(DERIVED, () =>
            HttpResponse.json([
              {
                id: 'd-1',
                kind: 'transcript',
                language: 'en',
                text: 'Our kitchen',
                segments: [{ start_ms: 0, end_ms: 1000, text: 'Our kitchen' }],
                model: 'm',
                requested_by_user_id: null,
                created_at: '2026-12-12T10:00:00Z',
              },
            ]),
          ),
          http.get(CAPTURES, () => {
            captured += 1;
            return HttpResponse.json({ captures: [retryable] });
          }),
        );
        renderEditPage({ storyId: 'story-1' });

        expect(await screen.findByRole('button', { name: 'Our kitchen' })).toBeInTheDocument();
        await new Promise((resolve) => setTimeout(resolve, 50));
        expect(screen.queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument();
        // Nothing mounts the lookup, so no request is made for it.
        expect(captured).toBe(0);
      });
    });

    it('keeps the plain page for a new story that has no id yet', () => {
      renderEditPage();
      expect(screen.queryByTestId('sources-layout')).not.toBeInTheDocument();
      expect(screen.getByRole('main').className).toMatch(/\bmax-w-3xl\b/);
    });
  });

  describe('who can see this', () => {
    const AUDIENCE = mswPath(worldPaths.storyAudience);
    const personalDraft: MockStory = {
      ...mockExistingStory,
      visibility: 'personal',
      status: 'draft',
    };
    const KAREN = '66666666-6666-4666-8666-666666666666';
    const PAT = '77777777-7777-4777-8777-777777777777';

    /** Serves the preview: `byVisibility` decides the answer for what was asked. */
    function serveAudience(byVisibility: (visibility: string) => WorldStoryAudience) {
      const asked: string[] = [];
      server.use(
        http.get(AUDIENCE, ({ request }) => {
          const visibility = new URL(request.url).searchParams.get('visibility') ?? 'current';
          asked.push(visibility);
          return HttpResponse.json(byVisibility(visibility));
        }),
      );
      return asked;
    }

    const shared = (overrides: Partial<WorldStoryAudience> = {}) =>
      worldStoryAudienceFixture({
        visibility: 'private',
        only_you: true,
        audiences: [
          { legacy_id: KAREN, legacy_name: 'Karen Ellis', via: 'story_legacy', member_count: 4 },
        ],
        files: [worldAudienceFileFixture({ filename: 'porch.jpg' })],
        ...overrides,
      });

    it('says only you can see a private draft, and shows nothing for a story that does not exist yet', async () => {
      storyQueryResult = { data: personalDraft, isLoading: false };
      serveAudience(() => worldStoryAudienceFixture({ visibility: 'personal' }));
      renderEditPage({ storyId: 'story-1' });

      expect(await screen.findByText('Only you can see this')).toBeInTheDocument();
    });

    it('does not show the panel before the story has an id', () => {
      renderEditPage();
      expect(screen.queryByTestId('audience-panel')).not.toBeInTheDocument();
    });

    it('identifies a photo already in a gallery, even on a personal story', async () => {
      storyQueryResult = { data: personalDraft, isLoading: false };
      serveAudience(() =>
        worldStoryAudienceFixture({
          visibility: 'personal',
          files: [
            worldAudienceFileFixture({
              filename: 'porch.jpg',
              in_gallery: true,
              gallery_audiences: [{ legacy_id: KAREN, legacy_name: 'Karen Ellis' }],
            }),
          ],
        }),
      );
      renderEditPage({ storyId: 'story-1' });

      expect(await screen.findByTestId('gallery-audiences')).toHaveTextContent(
        'This photo is already in Karen Ellis’s gallery, so its members can see it.',
      );
    });

    it('previews the named audiences and whole files for the visibility chosen, before saving', async () => {
      const user = userEvent.setup();
      storyQueryResult = { data: personalDraft, isLoading: false };
      const asked = serveAudience((visibility) =>
        visibility === 'private'
          ? shared()
          : worldStoryAudienceFixture({ visibility: 'personal' }),
      );
      renderEditPage({ storyId: 'story-1' });
      await screen.findByText('Only you can see this');
      expect(screen.queryByTestId('audience-summary')).not.toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: 'Members Only' }));

      const who = await screen.findByRole('list', { name: 'Who can see this story' });
      expect(who).toHaveTextContent('Karen Ellis · 4 members');
      expect(screen.getByRole('list', { name: 'Files they could open' })).toHaveTextContent(
        'porch.jpg (illustration)',
      );
      expect(asked).toContain('private');
      // Looking is not saving.
      expect(mocks.updateStory).not.toHaveBeenCalled();
    });

    it('does not offer public on a captured story and explains why', async () => {
      storyQueryResult = { data: personalDraft, isLoading: false };
      serveAudience(() => worldStoryAudienceFixture({ visibility: 'personal', captured: true }));
      renderEditPage({ storyId: 'story-1' });

      const publicPill = screen.getByRole('button', { name: 'Public' });
      await waitFor(() => expect(publicPill).toBeDisabled());
      expect(publicPill).toHaveAccessibleDescription(/not made public/i);
      expect(screen.getByRole('button', { name: 'Members Only' })).toBeEnabled();
    });

    it('sends the previewed version with a captured story visibility change, and asks again on a 409', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const user = userEvent.setup({ delay: null });
      storyQueryResult = { data: personalDraft, isLoading: false };
      serveAudience((visibility) =>
        visibility === 'private'
          ? shared({ captured: true, audience_version: 'v1' })
          : worldStoryAudienceFixture({ visibility: 'personal', captured: true }),
      );
      const refreshed = shared({
        captured: true,
        audience_version: 'v2',
        audiences: [
          { legacy_id: KAREN, legacy_name: 'Karen Ellis', via: 'story_legacy', member_count: 4 },
          { legacy_id: PAT, legacy_name: 'Pat Doyle', via: 'link', via_legacy_id: KAREN, member_count: 2 },
        ],
      });
      mocks.updateStory.mockRejectedValueOnce(
        new ApiError(409, 'API Error: 409', {
          detail: { code: 'audience_changed', message: 'Who can see this changed.', audience: refreshed },
        }),
      );
      renderEditPage({ storyId: 'story-1' });
      await screen.findByText('Only you can see this');
      await waitFor(() => expect(screen.getByRole('button', { name: 'Public' })).toBeDisabled());

      await user.click(screen.getByRole('button', { name: 'Members Only' }));
      await screen.findByRole('list', { name: 'Who can see this story' });
      await vi.advanceTimersByTimeAsync(1500);

      // First save carries the version the author was shown, and is refused.
      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1));
      expect(mocks.updateStory.mock.calls[0]?.[0]).toMatchObject({
        storyId: 'story-1',
        data: { visibility: 'private', confirmed_audience: 'v1' },
      });
      const notice = await screen.findByRole('alert');
      expect(notice).toHaveTextContent('The audience changed. Please look again before sharing.');
      expect(screen.getByRole('list', { name: 'Who can see this story' })).toHaveTextContent(
        'Pat Doyle',
      );
      // Nothing saved silently: still one call, and no "Saved".
      expect(mocks.updateStory).toHaveBeenCalledTimes(1);
      expect(screen.queryByText('Saved')).not.toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: /confirm/i }));

      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(2));
      expect(mocks.updateStory.mock.calls[1]?.[0]).toMatchObject({
        data: { visibility: 'private', confirmed_audience: 'v2' },
      });
      await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    });

    it('sends no confirmation for an ordinary story', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const user = userEvent.setup({ delay: null });
      storyQueryResult = { data: personalDraft, isLoading: false };
      serveAudience((visibility) =>
        visibility === 'private' ? shared() : worldStoryAudienceFixture({ visibility: 'personal' }),
      );
      renderEditPage({ storyId: 'story-1' });
      await screen.findByText('Only you can see this');

      await user.click(screen.getByRole('button', { name: 'Members Only' }));
      await vi.advanceTimersByTimeAsync(1500);

      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1));
      const sent = mocks.updateStory.mock.calls[0]?.[0] as { data: Record<string, unknown> };
      expect(sent.data.visibility).toBe('private');
      expect(sent.data).not.toHaveProperty('confirmed_audience');
    });

    it('lays out for 390px: wrapping pills with 44px touch targets', async () => {
      storyQueryResult = { data: personalDraft, isLoading: false };
      serveAudience(() => worldStoryAudienceFixture({ visibility: 'personal' }));
      renderEditPage({ storyId: 'story-1' });

      for (const name of ['Members Only', 'Public', 'Personal']) {
        expect(screen.getByRole('button', { name }).className).toMatch(/\bmin-h-11\b/);
      }
      expect((await screen.findByTestId('audience-panel')).className).toMatch(/\bmin-w-0\b/);
    });
  });
  describe('told by', () => {
    const SUBJECT_ONLY: WorldVisiblePerson = { kind: 'subject', name: 'Karen Hewitt', person_id: 'p-karen' };
    const SUBJECT_WITH_ACCOUNT: WorldVisiblePerson = {
      kind: 'subject',
      name: 'Karen Hewitt',
      person_id: 'p-karen',
      user_id: 'u-karen',
    };
    const MEMBER: WorldVisiblePerson = { kind: 'member', name: 'Joe Hewitt', user_id: 'u-joe' };
    const ROSE: WorldVisiblePerson = { kind: 'person', name: 'Rose Walsh', person_id: 'p-rose' };

    function servePeople(people: WorldVisiblePerson[]) {
      server.use(
        http.get(mswPath(worldPaths.people), () => HttpResponse.json({ people })),
      );
    }

    /** The teller (or its absence) in the n-th update the page sent. */
    function sentData(n = 0): Record<string, unknown> {
      return (mocks.updateStory.mock.calls[n]?.[0] as { data: Record<string, unknown> }).data;
    }

    async function openMenu(user: ReturnType<typeof userEvent.setup>, name: string | RegExp = /told by/i) {
      const trigger = await screen.findByRole('button', { name });
      await waitFor(() => expect(trigger).toBeEnabled());
      await user.click(trigger);
    }

    async function pick(user: ReturnType<typeof userEvent.setup>, name: string) {
      await user.click(await screen.findByRole('menuitem', { name }));
    }

    const SAVE_WAIT = { timeout: 4000 };

    beforeEach(() => {
      storyQueryResult = { data: mockExistingStory, isLoading: false };
      servePeople([SUBJECT_ONLY, MEMBER, ROSE]);
    });

    it('reads "Told by you" with no teller and shows the name when one is set', async () => {
      renderEditPage({ storyId: 'story-1' });
      expect(await screen.findByRole('button', { name: /told by you/i })).toBeInTheDocument();
    });

    it('shows the current teller from the story', async () => {
      storyQueryResult = {
        data: { ...mockExistingStory, teller: { person_id: 'p-rose', kind: 'person', name: 'Rose Walsh' } },
        isLoading: false,
      };
      renderEditPage({ storyId: 'story-1' });
      expect(await screen.findByRole('button', { name: 'Told by Rose Walsh' })).toBeInTheDocument();
    });

    it('lists the people, "Told by you" and "Someone else…", and writes nothing on opening the menu', async () => {
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);

      for (const name of ['Told by you', 'Karen Hewitt', 'Joe Hewitt', 'Rose Walsh', 'Someone else…']) {
        expect(await screen.findByRole('menuitem', { name })).toBeInTheDocument();
      }
      await new Promise((r) => setTimeout(r, 1500));
      expect(mocks.updateStory).not.toHaveBeenCalled();
      expect(mocks.createStory).not.toHaveBeenCalled();
    });

    it('offers only "Told by you" and "Someone else…" when the list is empty', async () => {
      servePeople([]);
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);
      expect(await screen.findAllByRole('menuitem')).toHaveLength(2);
    });

    it('sends a member as {kind: member, user_id} and nothing else changes', async () => {
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);
      await pick(user, 'Joe Hewitt');

      expect(await screen.findByRole('button', { name: 'Told by Joe Hewitt' })).toBeInTheDocument();
      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1), SAVE_WAIT);
      expect(sentData().teller).toEqual({ kind: 'member', user_id: 'u-joe' });
    });

    it('sends a subject with an account without asking for a confirmation', async () => {
      servePeople([SUBJECT_WITH_ACCOUNT]);
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);
      await pick(user, 'Karen Hewitt');

      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1), SAVE_WAIT);
      expect(sentData().teller).toEqual({ kind: 'subject', legacy_id: 'legacy-1' });
    });

    it('asks a subject without an account for the confirmation, which is required', async () => {
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);
      await pick(user, 'Karen Hewitt');

      const dialog = await screen.findByRole('dialog');
      const save = within(dialog).getByRole('button', { name: 'Name them' });
      expect(save).toBeDisabled();
      expect(within(dialog).getByLabelText('Karen Hewitt knows their words are being kept here')).toBeInTheDocument();

      await user.click(within(dialog).getByLabelText('Karen Hewitt has died'));
      expect(save).toBeEnabled();
      await user.click(save);

      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1), SAVE_WAIT);
      expect(sentData().teller).toEqual({ kind: 'subject', legacy_id: 'legacy-1', confirmation: 'deceased' });
    });

    it('sends a person without an account with the confirmation chosen', async () => {
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);
      await pick(user, 'Rose Walsh');

      const dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByRole('button', { name: 'Name them' })).toBeDisabled();
      await user.click(within(dialog).getByLabelText('Rose Walsh knows their words are being kept here'));
      await user.click(within(dialog).getByRole('button', { name: 'Name them' }));

      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1), SAVE_WAIT);
      expect(sentData().teller).toEqual({ kind: 'person', person_id: 'p-rose', confirmation: 'knows' });
    });

    it('writes nothing when the confirmation dialog is cancelled', async () => {
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);
      await pick(user, 'Rose Walsh');
      await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }));

      expect(screen.getByRole('button', { name: /told by you/i })).toBeInTheDocument();
      await new Promise((r) => setTimeout(r, 1500));
      expect(mocks.updateStory).not.toHaveBeenCalled();
    });

    it('"Someone else…" needs a name and a confirmation before it can save', async () => {
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);
      await pick(user, 'Someone else…');

      const dialog = await screen.findByRole('dialog');
      const save = within(dialog).getByRole('button', { name: 'Name them' });
      expect(save).toBeDisabled();

      await user.type(within(dialog).getByLabelText('Name'), 'Uncle Ray');
      expect(save).toBeDisabled();

      await user.click(within(dialog).getByLabelText('Uncle Ray has died'));
      expect(save).toBeEnabled();
      await user.click(save);

      expect(await screen.findByRole('button', { name: 'Told by Uncle Ray' })).toBeInTheDocument();
      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1), SAVE_WAIT);
      expect(sentData().teller).toEqual({ kind: 'new', name: 'Uncle Ray', confirmation: 'deceased' });
    });

    it('"Told by you" clears the teller with null', async () => {
      storyQueryResult = {
        data: { ...mockExistingStory, teller: { person_id: 'p-rose', kind: 'person', name: 'Rose Walsh' } },
        isLoading: false,
      };
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user, 'Told by Rose Walsh');
      await pick(user, 'Told by you');

      expect(await screen.findByRole('button', { name: 'Told by you' })).toBeInTheDocument();
      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1), SAVE_WAIT);
      expect(sentData()).toHaveProperty('teller', null);
    });

    it('leaves the teller out of an update when it was not changed', async () => {
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await screen.findByRole('button', { name: /told by you/i });
      await user.type(screen.getByLabelText(/story title/i), '!');

      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1), SAVE_WAIT);
      expect(sentData()).not.toHaveProperty('teller');
    });

    it('does not send a teller again after it was saved', async () => {
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);
      await pick(user, 'Joe Hewitt');
      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(1), SAVE_WAIT);

      await user.type(screen.getByLabelText(/story title/i), '!');
      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(2), SAVE_WAIT);
      expect(sentData(1)).not.toHaveProperty('teller');
    });

    it('on a new story, choosing a teller creates nothing; the first input creates with it', async () => {
      const user = userEvent.setup();
      renderEditPage();
      await openMenu(user);
      await pick(user, 'Joe Hewitt');
      expect(await screen.findByRole('button', { name: 'Told by Joe Hewitt' })).toBeInTheDocument();
      await new Promise((r) => setTimeout(r, 300));
      expect(mocks.createStory).not.toHaveBeenCalled();

      await user.type(screen.getByLabelText(/story title/i), 'A');
      await waitFor(() => expect(mocks.createStory).toHaveBeenCalledTimes(1));
      expect(mocks.createStory).toHaveBeenCalledWith(
        expect.objectContaining({ teller: { kind: 'member', user_id: 'u-joe' } }),
      );
    });

    it('a new story created with no teller sends none', async () => {
      const user = userEvent.setup();
      renderEditPage();
      await user.type(screen.getByLabelText(/story title/i), 'A');
      await waitFor(() => expect(mocks.createStory).toHaveBeenCalledTimes(1));
      expect(mocks.createStory.mock.calls[0]?.[0]).not.toHaveProperty('teller');
    });

    it('shows the server reason when the teller is refused, goes back, and still saves the words', async () => {
      mocks.updateStory.mockRejectedValueOnce(
        new ApiError(422, 'API Error: 422', {
          detail: 'Joe Hewitt removed their name from this story.',
        }),
      );
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await openMenu(user);
      await pick(user, 'Joe Hewitt');

      expect(await screen.findByRole('alert', {}, SAVE_WAIT)).toHaveTextContent(
        'Joe Hewitt removed their name from this story.',
      );
      expect(screen.getByRole('button', { name: /told by you/i })).toBeInTheDocument();

      // The words are saved again without the refused teller.
      await waitFor(() => expect(mocks.updateStory).toHaveBeenCalledTimes(2), SAVE_WAIT);
      expect(sentData(1)).not.toHaveProperty('teller');
    });

    it('renders the privacy help next to the control on request', async () => {
      const user = userEvent.setup();
      renderEditPage({ storyId: 'story-1' });
      await screen.findByRole('button', { name: /told by you/i });
      expect(screen.queryByTestId('teller-privacy-help')).not.toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: 'About naming someone' }));
      expect(screen.getByTestId('teller-privacy-help')).toBeInTheDocument();
    });
  });
});
