import { describe, it, expect, afterEach, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { createElement } from 'react';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { captureFixture, CAPTURE_ID, DRAFT_ID } from '../testing';
import {
  CAPTURE_POLL_MS,
  captureKeys,
  useCapture,
  useCreateCapture,
  useDraftCapture,
  useOpenCaptures,
  useRetryCapture,
  useStoryCapture,
} from './useCaptures';

const LEGACY = 'l1';
const CAPTURES = mswPath(worldPaths.captures);
const CAPTURE = mswPath(worldPaths.capture);
const DRAFT = mswPath(worldPaths.captureDraft);
const RETRY = mswPath(worldPaths.captureRetry);

function setup() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) =>
    createElement(QueryClientProvider, { client: queryClient }, children);
  return { queryClient, wrapper };
}

afterEach(() => {
  vi.useRealTimers();
  focusManager.setFocused(undefined);
});

describe('captureKeys', () => {
  it('sits under its own root and groups by legacy', () => {
    expect(captureKeys.open('l1')).toEqual(['world-captures', 'l1', 'open']);
    expect(captureKeys.detail('l1', 'c1').slice(0, 2)).toEqual(captureKeys.legacy('l1'));
  });
});

describe('useOpenCaptures', () => {
  it('asks for open captures only', async () => {
    let search = '';
    server.use(
      http.get(CAPTURES, ({ request }) => {
        search = new URL(request.url).search;
        return HttpResponse.json({ captures: [captureFixture()] });
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useOpenCaptures(LEGACY), { wrapper });
    await waitFor(() => expect(result.current.data?.captures).toHaveLength(1));
    expect(search).toBe('?open=true');
  });

  it('makes no request when disabled', async () => {
    let asked = 0;
    server.use(http.get(CAPTURES, () => (asked++, HttpResponse.json({ captures: [] }))));
    const { wrapper } = setup();
    renderHook(() => useOpenCaptures(LEGACY, { enabled: false }), { wrapper });
    await new Promise((r) => setTimeout(r, 30));
    expect(asked).toBe(0);
  });
});

describe('useStoryCapture', () => {
  it('asks for the capture that made the story and returns the first one', async () => {
    let search = '';
    server.use(
      http.get(CAPTURES, ({ request }) => {
        search = new URL(request.url).search;
        return HttpResponse.json({ captures: [captureFixture({ story_id: DRAFT_ID })] });
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useStoryCapture(LEGACY, DRAFT_ID), { wrapper });
    await waitFor(() => expect(result.current.data?.id).toBe(CAPTURE_ID));
    expect(search).toBe(`?story_id=${DRAFT_ID}`);
    expect(captureKeys.forStory(LEGACY, DRAFT_ID).slice(0, 2)).toEqual(captureKeys.legacy(LEGACY));
  });

  it('returns null when no capture made the story', async () => {
    server.use(http.get(CAPTURES, () => HttpResponse.json({ captures: [] })));
    const { wrapper } = setup();
    const { result } = renderHook(() => useStoryCapture(LEGACY, DRAFT_ID), { wrapper });
    await waitFor(() => expect(result.current.data).toBeNull());
  });

  it('makes no request without a story id or when disabled', async () => {
    let asked = 0;
    server.use(http.get(CAPTURES, () => (asked++, HttpResponse.json({ captures: [] }))));
    const { wrapper } = setup();
    renderHook(() => useStoryCapture(LEGACY, undefined), { wrapper });
    renderHook(() => useStoryCapture(LEGACY, DRAFT_ID, { enabled: false }), { wrapper });
    await new Promise((r) => setTimeout(r, 30));
    expect(asked).toBe(0);
  });
});

describe('useCapture', () => {
  it('polls every 3 s until the capture is ready, then stops', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const statuses = ['pending', 'working', 'ready'] as const;
    let asked = 0;
    server.use(
      http.get(CAPTURE, () => {
        const status = statuses[Math.min(asked, statuses.length - 1)];
        asked += 1;
        return HttpResponse.json(
          captureFixture({ status, story_id: status === 'ready' ? DRAFT_ID : null }),
        );
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useCapture(LEGACY, CAPTURE_ID), { wrapper });
    await waitFor(() => expect(result.current.data?.status).toBe('pending'));
    expect(asked).toBe(1);

    await act(() => vi.advanceTimersByTimeAsync(CAPTURE_POLL_MS));
    await waitFor(() => expect(result.current.data?.status).toBe('working'));
    await act(() => vi.advanceTimersByTimeAsync(CAPTURE_POLL_MS));
    await waitFor(() => expect(result.current.data?.status).toBe('ready'));
    expect(asked).toBe(3);

    await act(() => vi.advanceTimersByTimeAsync(CAPTURE_POLL_MS * 3));
    expect(asked).toBe(3);
  });

  it('stops polling once the capture has failed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const statuses = ['working', 'failed'] as const;
    let asked = 0;
    server.use(
      http.get(CAPTURE, () => {
        const status = statuses[Math.min(asked, statuses.length - 1)];
        asked += 1;
        return HttpResponse.json(captureFixture({ status }));
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useCapture(LEGACY, CAPTURE_ID), { wrapper });
    await waitFor(() => expect(result.current.data?.status).toBe('working'));

    await act(() => vi.advanceTimersByTimeAsync(CAPTURE_POLL_MS));
    await waitFor(() => expect(result.current.data?.status).toBe('failed'));
    expect(asked).toBe(2);

    await act(() => vi.advanceTimersByTimeAsync(CAPTURE_POLL_MS * 3));
    expect(asked).toBe(2);
  });

  it('does not poll while the document is hidden', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let asked = 0;
    server.use(http.get(CAPTURE, () => (asked++, HttpResponse.json(captureFixture()))));
    const { wrapper } = setup();
    const { result } = renderHook(() => useCapture(LEGACY, CAPTURE_ID), { wrapper });
    await waitFor(() => expect(result.current.data).toBeDefined());
    expect(asked).toBe(1);

    act(() => focusManager.setFocused(false));
    await act(() => vi.advanceTimersByTimeAsync(CAPTURE_POLL_MS * 3));
    expect(asked).toBe(1);

    act(() => focusManager.setFocused(true));
    await waitFor(() => expect(asked).toBeGreaterThan(1));
  });

  it('does not retry or poll a 404', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let asked = 0;
    server.use(
      http.get(CAPTURE, () => (asked++, HttpResponse.json({ detail: 'nope' }, { status: 404 }))),
    );
    const queryClient = new QueryClient();
    const wrapper = ({ children }: { children: React.ReactNode }) =>
      createElement(QueryClientProvider, { client: queryClient }, children);
    const { result } = renderHook(() => useCapture(LEGACY, CAPTURE_ID), { wrapper });
    await waitFor(() => expect(result.current.isError).toBe(true));
    await act(() => vi.advanceTimersByTimeAsync(CAPTURE_POLL_MS * 3));
    expect(asked).toBe(1);
  });
});

describe('capture writes', () => {
  it('create sends the ordered media ids, caches the capture and refreshes the open list', async () => {
    let body: unknown;
    let listed = 0;
    server.use(
      http.get(CAPTURES, () => (listed++, HttpResponse.json({ captures: [] }))),
      http.post(CAPTURES, async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(captureFixture(), { status: 202 });
      }),
    );
    const { wrapper, queryClient } = setup();
    const open = renderHook(() => useOpenCaptures(LEGACY), { wrapper });
    await waitFor(() => expect(open.result.current.data).toBeDefined());
    const { result } = renderHook(() => useCreateCapture(LEGACY), { wrapper });
    await act(() => result.current.mutateAsync({ kind: 'page', media_ids: ['b', 'a'] }));

    expect(body).toEqual({ kind: 'page', media_ids: ['b', 'a'] });
    expect(queryClient.getQueryData(captureKeys.detail(LEGACY, CAPTURE_ID))).toMatchObject({
      status: 'pending',
    });
    await waitFor(() => expect(listed).toBe(2));
  });

  it('draft caches the ready capture and refreshes the open list', async () => {
    let listed = 0;
    server.use(
      http.get(CAPTURES, () => (listed++, HttpResponse.json({ captures: [] }))),
      http.post(DRAFT, () =>
        HttpResponse.json(captureFixture({ status: 'ready', story_id: DRAFT_ID })),
      ),
    );
    const { wrapper, queryClient } = setup();
    const open = renderHook(() => useOpenCaptures(LEGACY), { wrapper });
    await waitFor(() => expect(open.result.current.data).toBeDefined());
    const { result } = renderHook(() => useDraftCapture(LEGACY), { wrapper });
    const capture = await act(() => result.current.mutateAsync(CAPTURE_ID));

    expect(capture.story_id).toBe(DRAFT_ID);
    expect(queryClient.getQueryData(captureKeys.detail(LEGACY, CAPTURE_ID))).toMatchObject({
      status: 'ready',
    });
    await waitFor(() => expect(listed).toBe(2));
  });

  it('retry caches the pending capture and refreshes the open list', async () => {
    let listed = 0;
    server.use(
      http.get(CAPTURES, () => (listed++, HttpResponse.json({ captures: [] }))),
      http.post(RETRY, () => HttpResponse.json(captureFixture({ status: 'pending' }))),
    );
    const { wrapper, queryClient } = setup();
    queryClient.setQueryData(
      captureKeys.detail(LEGACY, CAPTURE_ID),
      captureFixture({ status: 'failed', can_retry: true }),
    );
    const open = renderHook(() => useOpenCaptures(LEGACY), { wrapper });
    await waitFor(() => expect(open.result.current.data).toBeDefined());
    const { result } = renderHook(() => useRetryCapture(LEGACY), { wrapper });
    await act(() => result.current.mutateAsync(CAPTURE_ID));

    expect(queryClient.getQueryData(captureKeys.detail(LEGACY, CAPTURE_ID))).toMatchObject({
      status: 'pending',
    });
    await waitFor(() => expect(listed).toBe(2));
  });
});
