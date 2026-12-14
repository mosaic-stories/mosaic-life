import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import type { MediaItem } from '@/features/media/api/media';

const mocks = vi.hoisted(() => ({ listMedia: vi.fn() }));

vi.mock('@/features/media/api/media', async () => {
  const actual = await vi.importActual<typeof import('@/features/media/api/media')>(
    '@/features/media/api/media'
  );
  return { ...actual, listMedia: mocks.listMedia };
});

import {
  MEDIA_POLL_WINDOW_MS,
  MEDIA_PREPARING_POLL_MS,
  mediaRefetchInterval,
  useMedia,
} from './useMedia';

function item(preparing?: boolean): MediaItem {
  return {
    id: 'media-1',
    filename: 'photo.jpg',
    content_type: 'image/jpeg',
    size_bytes: 1,
    download_url: '/d',
    uploaded_by: 'user-1',
    uploader_name: 'Pat',
    uploader_username: 'pat',
    uploader_avatar_url: null,
    legacies: [],
    created_at: '2026-03-11T00:00:00Z',
    tags: [],
    people: [],
    preparing,
  };
}

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

describe('mediaRefetchInterval', () => {
  it('polls only while some item is preparing', () => {
    expect(mediaRefetchInterval(undefined)).toBe(false);
    expect(mediaRefetchInterval([item(false), item()])).toBe(false);
    expect(mediaRefetchInterval([item(false), item(true)])).toBe(MEDIA_PREPARING_POLL_MS);
  });

  it('stops once the polling window has passed', () => {
    const items = [item(true)];
    expect(mediaRefetchInterval(items, 1000, 1000 + MEDIA_POLL_WINDOW_MS - 1)).toBe(
      MEDIA_PREPARING_POLL_MS,
    );
    expect(mediaRefetchInterval(items, 1000, 1000 + MEDIA_POLL_WINDOW_MS)).toBe(false);
  });
});

describe('useMedia polling', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    mocks.listMedia.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('refreshes every few seconds while a photo is preparing and stops once it is released', async () => {
    mocks.listMedia
      .mockResolvedValueOnce([item(true)])
      .mockResolvedValueOnce([item(true)])
      .mockResolvedValue([item(false)]);

    const { result } = renderHook(() => useMedia('legacy-1'), { wrapper: wrapper() });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(mocks.listMedia).toHaveBeenCalledTimes(1);
    expect(result.current.data?.[0].preparing).toBe(true);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(MEDIA_PREPARING_POLL_MS);
    });
    expect(mocks.listMedia).toHaveBeenCalledTimes(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(MEDIA_PREPARING_POLL_MS);
    });
    expect(mocks.listMedia).toHaveBeenCalledTimes(3);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(result.current.data?.[0].preparing).toBe(false);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(MEDIA_PREPARING_POLL_MS * 5);
    });
    expect(mocks.listMedia).toHaveBeenCalledTimes(3);
  });

  it('never polls a gallery with nothing preparing', async () => {
    mocks.listMedia.mockResolvedValue([item(false)]);

    renderHook(() => useMedia('legacy-1'), { wrapper: wrapper() });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(MEDIA_PREPARING_POLL_MS * 5);
    });

    expect(mocks.listMedia).toHaveBeenCalledTimes(1);
  });

  it('stops polling after the window when a photo stays preparing (a failed preparation)', async () => {
    mocks.listMedia.mockResolvedValue([item(true)]);

    renderHook(() => useMedia('legacy-1'), { wrapper: wrapper() });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(MEDIA_POLL_WINDOW_MS + MEDIA_PREPARING_POLL_MS);
    });
    const callsAfterWindow = mocks.listMedia.mock.calls.length;
    expect(callsAfterWindow).toBeGreaterThan(5);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(MEDIA_PREPARING_POLL_MS * 10);
    });
    expect(mocks.listMedia).toHaveBeenCalledTimes(callsAfterWindow);
  });
});
