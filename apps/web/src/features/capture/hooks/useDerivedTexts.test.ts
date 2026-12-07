import { describe, it, expect } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement } from 'react';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { derivedTextKeys, useDerivedTexts } from './useDerivedTexts';

const DERIVED = mswPath(worldPaths.derivedTexts);

function setup() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) =>
    createElement(QueryClientProvider, { client: queryClient }, children);
  return { wrapper };
}

describe('derivedTextKeys', () => {
  it('sits under its own root, per legacy and media item', () => {
    expect(derivedTextKeys.media('l1', 'm1')).toEqual(['world-derived-texts', 'l1', 'm1']);
  });
});

describe('useDerivedTexts', () => {
  it('makes no request while disabled', async () => {
    let calls = 0;
    server.use(
      http.get(DERIVED, () => {
        calls += 1;
        return HttpResponse.json([]);
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useDerivedTexts('l1', 'm1', { enabled: false }), { wrapper });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(result.current.fetchStatus).toBe('idle');
    expect(calls).toBe(0);
  });

  it('reads the texts of the media item once enabled', async () => {
    let seen = '';
    server.use(
      http.get(DERIVED, ({ params }) => {
        seen = `${String(params.legacy_id)}/${String(params.media_id)}`;
        return HttpResponse.json([]);
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useDerivedTexts('l1', 'm1'), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current.data).toEqual([]);
    expect(seen).toBe('l1/m1');
  });
});
