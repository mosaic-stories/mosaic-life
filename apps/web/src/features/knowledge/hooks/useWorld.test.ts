import { describe, it, expect } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement } from 'react';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { makeEntity, makeWorld } from '@/features/knowledge/testing';
import { useWorld, worldKeys } from './useWorld';

const SNAPSHOT = mswPath(worldPaths.snapshot);

function setup() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) =>
    createElement(QueryClientProvider, { client: queryClient }, children);
  return { queryClient, wrapper };
}

describe('worldKeys', () => {
  it('keys the snapshot by legacy', () => {
    expect(worldKeys.legacy('legacy-1')).toEqual(['world', 'legacy-1']);
  });
});

describe('useWorld', () => {
  it('does not fetch when disabled', () => {
    const { wrapper } = setup();
    const { result } = renderHook(() => useWorld('legacy-1', false), { wrapper });
    expect(result.current.isFetching).toBe(false);
  });

  it('loads the snapshot in one request that asks for disputed claims', async () => {
    const urls: string[] = [];
    server.use(
      http.get(SNAPSHOT, ({ request }) => {
        urls.push(request.url);
        return HttpResponse.json(makeWorld([makeEntity()]), { headers: { ETag: 'W/"v1"' } });
      }),
    );
    const { queryClient, wrapper } = setup();
    const { result } = renderHook(() => useWorld('legacy-1'), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(urls).toHaveLength(1);
    const url = new URL(urls[0]!);
    expect(url.pathname).toBe(worldPaths.snapshot.replace('{legacy_id}', 'legacy-1'));
    expect(url.searchParams.get('include')).toBe('disputed');
    expect(result.current.data?.nodes[0]?.name).toBe('Aunt Rosa');
    expect(result.current.data?.viewer.can_review).toBe(true);
    // The state is held under the documented key.
    expect(queryClient.getQueryData(worldKeys.legacy('legacy-1'))).toBe(result.current.data);
  });

  it('syncs from the held cursor and tag, and keeps the state on a 304', async () => {
    const seen: Array<{ since: string | null; ifNoneMatch: string | null }> = [];
    server.use(
      http.get(SNAPSHOT, ({ request }) => {
        seen.push({
          since: new URL(request.url).searchParams.get('since'),
          ifNoneMatch: request.headers.get('If-None-Match'),
        });
        return seen.length === 1
          ? HttpResponse.json(makeWorld([makeEntity()]), { headers: { ETag: 'W/"v1"' } })
          : new HttpResponse(null, { status: 304, headers: { ETag: 'W/"v1"' } });
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useWorld('legacy-1'), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    const first = result.current.data;

    await result.current.refetch();
    expect(seen).toEqual([
      { since: null, ifNoneMatch: null },
      { since: 'cursor-1', ifNoneMatch: 'W/"v1"' },
    ]);
    expect(result.current.data).toBe(first);
  });

  it('surfaces errors', async () => {
    server.use(http.get(SNAPSHOT, () => HttpResponse.json({ detail: 'boom' }, { status: 500 })));
    const { wrapper } = setup();
    const { result } = renderHook(() => useWorld('legacy-1'), { wrapper });
    await waitFor(() => expect(result.current.isError).toBe(true));
  });
});
