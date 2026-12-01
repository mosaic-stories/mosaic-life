import { describe, it, expect } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement } from 'react';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import type { Legacy } from '@/features/legacy/api/legacies';
import { useWaiting, waitingKeys, WAITING_LEGACY_CAP } from './useWaiting';

const WAITING = mswPath(worldPaths.waiting);

function legacy(id: string, over: Partial<Legacy> = {}): Legacy {
  return {
    id,
    name: `Legacy ${id}`,
    birth_date: null,
    death_date: null,
    biography: null,
    visibility: 'private',
    created_by: 'u1',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    story_count: 0,
    current_user_role: 'advocate',
    profile_image_id: `img-${id}`,
    profile_image_url: `https://img.test/${id}.png`,
    ...over,
  };
}

function waiting(newestAt: string | null, { canReview = true, count = 1 } = {}) {
  return {
    viewer: { role: canReview ? 'advocate' : 'admirer', can_review: canReview },
    details: {
      count,
      newest_at: newestAt,
      sample: count > 0 ? [{ id: 'd1', type: 'person', name: 'Aunt Rosa' }] : [],
    },
  };
}

/** Answers per legacy id from `answers`; records the ids asked about. */
function fakeWaiting(answers: Record<string, ReturnType<typeof waiting> | number>) {
  const asked: string[] = [];
  server.use(
    http.get(WAITING, ({ params }) => {
      const id = String(params.legacy_id);
      asked.push(id);
      const answer = answers[id];
      if (typeof answer === 'number') return HttpResponse.json({ detail: 'x' }, { status: answer });
      return HttpResponse.json(answer ?? waiting(null, { count: 0 }));
    }),
  );
  return asked;
}

function setup() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) =>
    createElement(QueryClientProvider, { client: queryClient }, children);
  return { queryClient, wrapper };
}

describe('waitingKeys', () => {
  it('lives outside the snapshot key so cancelling a snapshot leaves it alone', () => {
    expect(waitingKeys.legacy('l1')).toEqual(['world-waiting', 'l1']);
  });
});

describe('useWaiting', () => {
  it('lists legacies with the newest waiting detail first', async () => {
    fakeWaiting({
      a: waiting('2026-11-01T00:00:00Z'),
      b: waiting('2026-11-20T00:00:00Z', { count: 4 }),
      c: waiting('2026-11-10T00:00:00Z'),
    });
    const { wrapper } = setup();
    const list = [legacy('a'), legacy('b'), legacy('c')];
    const { result } = renderHook(() => useWaiting(list), { wrapper });

    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.legacies.map((l) => l.legacyId)).toEqual(['b', 'c', 'a']);
    expect(result.current.legacies[0]).toEqual({
      legacyId: 'b',
      name: 'Legacy b',
      profileImageId: 'img-b',
      profileImageUrl: 'https://img.test/b.png',
      newestAt: '2026-11-20T00:00:00Z',
      items: [
        {
          kind: 'details',
          count: 4,
          newestAt: '2026-11-20T00:00:00Z',
          sample: [{ id: 'd1', type: 'person', name: 'Aunt Rosa' }],
        },
      ],
    });
  });

  it('asks about at most 24 legacies, the first of the list', async () => {
    const list = Array.from({ length: 30 }, (_, i) => legacy(`l${i}`));
    const asked = fakeWaiting({});
    const { wrapper } = setup();
    const { result } = renderHook(() => useWaiting(list), { wrapper });

    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(WAITING_LEGACY_CAP).toBe(24);
    expect(asked.sort()).toEqual(list.slice(0, 24).map((l) => l.id).sort());
  });

  it('does not ask about legacies marked admirer, and the cap counts the rest', async () => {
    const list = [
      legacy('x', { current_user_role: 'admirer' }),
      ...Array.from({ length: 24 }, (_, i) => legacy(`l${i}`)),
    ];
    const asked = fakeWaiting({ x: waiting('2026-11-30T00:00:00Z') });
    const { wrapper } = setup();
    const { result } = renderHook(() => useWaiting(list), { wrapper });

    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(asked).not.toContain('x');
    expect(asked).toHaveLength(24);
    expect(result.current.legacies).toEqual([]);
  });

  it('leaves out a legacy whose answer says the member cannot review', async () => {
    fakeWaiting({ a: waiting('2026-11-01T00:00:00Z', { canReview: false }), b: waiting('2026-11-02T00:00:00Z') });
    const { wrapper } = setup();
    const list = [legacy('a'), legacy('b')];
    const { result } = renderHook(() => useWaiting(list), { wrapper });

    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.legacies.map((l) => l.legacyId)).toEqual(['b']);
  });

  it('leaves out a legacy whose request failed, without an error', async () => {
    fakeWaiting({ a: 500, b: waiting('2026-11-02T00:00:00Z') });
    const { wrapper } = setup();
    const list = [legacy('a'), legacy('b')];
    const { result } = renderHook(() => useWaiting(list), { wrapper });

    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.legacies.map((l) => l.legacyId)).toEqual(['b']);
  });

  it('returns an empty list when nothing is waiting, and while loading', async () => {
    fakeWaiting({ a: waiting(null, { count: 0 }) });
    const { wrapper } = setup();
    const list = [legacy('a')];
    const { result } = renderHook(() => useWaiting(list), { wrapper });

    expect(result.current.isLoading).toBe(true);
    expect(result.current.legacies).toEqual([]);
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.legacies).toEqual([]);
  });

  it('makes no request and is not loading without a legacy list', () => {
    const asked = fakeWaiting({});
    const { wrapper } = setup();
    const { result } = renderHook(() => useWaiting(undefined), { wrapper });

    expect(result.current).toEqual({ legacies: [], isLoading: false });
    expect(asked).toEqual([]);
  });
});
