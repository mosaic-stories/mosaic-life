import { describe, it, expect } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement } from 'react';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { knowledgeKeys, useKnowledgeNode, useKnowledgeNodes } from './useKnowledge';
import { makeList, makeNode } from '@/features/knowledge/testing';

function createWrapper() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return createElement(QueryClientProvider, { client: queryClient }, children);
  };
}

describe('knowledgeKeys', () => {
  it('keys lists by legacy and filters', () => {
    expect(knowledgeKeys.list('legacy-1', { type: 'person' })).toEqual([
      'knowledge',
      'legacy-1',
      { type: 'person' },
    ]);
    expect(knowledgeKeys.legacy('legacy-1')).toEqual(['knowledge', 'legacy-1']);
  });
});

describe('useKnowledgeNodes', () => {
  it('does not fetch when disabled', () => {
    const { result } = renderHook(() => useKnowledgeNodes('legacy-1', {}, false), {
      wrapper: createWrapper(),
    });
    expect(result.current.isFetching).toBe(false);
  });

  it('fetches from the World API path with filters', async () => {
    let requestedUrl = '';
    server.use(
      http.get('/api/world/v1/legacies/:legacyId/nodes', ({ request }) => {
        requestedUrl = request.url;
        return HttpResponse.json(makeList([makeNode()]));
      }),
    );
    const { result } = renderHook(
      () => useKnowledgeNodes('legacy-1', { status: 'disputed' }),
      { wrapper: createWrapper() },
    );
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    const url = new URL(requestedUrl);
    expect(url.pathname).toBe('/api/world/v1/legacies/legacy-1/nodes');
    expect(url.searchParams.get('status')).toBe('disputed');
    expect(result.current.data?.pages[0]?.items[0]?.name).toBe('Aunt Rosa');
  });

  it('loads the next page using next_cursor', async () => {
    const cursors: Array<string | null> = [];
    server.use(
      http.get('/api/world/v1/legacies/:legacyId/nodes', ({ request }) => {
        const cursor = new URL(request.url).searchParams.get('cursor');
        cursors.push(cursor);
        return HttpResponse.json(
          cursor
            ? makeList([makeNode({ id: 'node-2', name: 'Mill Street' })])
            : makeList([makeNode()], { has_more: true, next_cursor: 'abc' }),
        );
      }),
    );
    const { result } = renderHook(() => useKnowledgeNodes('legacy-1'), {
      wrapper: createWrapper(),
    });
    await waitFor(() => expect(result.current.hasNextPage).toBe(true));
    await result.current.fetchNextPage();
    await waitFor(() => expect(result.current.data?.pages).toHaveLength(2));
    expect(cursors).toEqual([null, 'abc']);
    expect(result.current.hasNextPage).toBe(false);
  });

  it('surfaces errors', async () => {
    server.use(
      http.get('/api/world/v1/legacies/:legacyId/nodes', () =>
        HttpResponse.json({ detail: 'forbidden' }, { status: 403 }),
      ),
    );
    const { result } = renderHook(() => useKnowledgeNodes('legacy-1'), {
      wrapper: createWrapper(),
    });
    await waitFor(() => expect(result.current.isError).toBe(true));
  });
});

describe('useKnowledgeNode', () => {
  it('fetches a single node', async () => {
    server.use(
      http.get('/api/world/v1/legacies/:legacyId/nodes/:nodeId', () =>
        HttpResponse.json(makeNode()),
      ),
    );
    const { result } = renderHook(() => useKnowledgeNode('legacy-1', 'node-1'), {
      wrapper: createWrapper(),
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current.data?.id).toBe('node-1');
  });

  it('does not fetch without a node id', () => {
    const { result } = renderHook(() => useKnowledgeNode('legacy-1', undefined), {
      wrapper: createWrapper(),
    });
    expect(result.current.isFetching).toBe(false);
  });
});
