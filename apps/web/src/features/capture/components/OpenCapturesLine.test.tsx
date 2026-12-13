import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { captureFixture } from '../testing';
import OpenCapturesLine from './OpenCapturesLine';

const CAPTURES = mswPath(worldPaths.captures);

function renderLine(enabled = true) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <OpenCapturesLine legacyId="l1" enabled={enabled} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function list(captures: ReturnType<typeof captureFixture>[]) {
  server.use(http.get(CAPTURES, () => HttpResponse.json({ captures })));
}

describe('OpenCapturesLine', () => {
  it('says a page is being read and links to its progress', async () => {
    list([captureFixture({ id: 'c1', status: 'working' })]);
    renderLine();
    const line = await screen.findByRole('status');
    expect(line).toHaveTextContent('A page is being read');
    expect(screen.getByRole('link', { name: /see how it's going/i })).toHaveAttribute(
      'href',
      '/legacy/l1/capture/c1',
    );
  });

  it('counts pages that are waiting, linking to the newest', async () => {
    list([
      captureFixture({ id: 'new', status: 'waiting' }),
      captureFixture({ id: 'old', status: 'failed' }),
    ]);
    renderLine();
    expect(await screen.findByRole('status')).toHaveTextContent('2 pages are waiting');
    expect(screen.getByRole('link')).toHaveAttribute('href', '/legacy/l1/capture/new');
  });

  it('counts several pages being read', async () => {
    list([captureFixture({ id: 'a' }), captureFixture({ id: 'b', status: 'working' })]);
    renderLine();
    expect(await screen.findByRole('status')).toHaveTextContent('2 pages are being read');
  });

  it('has its own words for one waiting and one failed capture', async () => {
    list([captureFixture({ status: 'failed' })]);
    renderLine();
    expect(await screen.findByRole('status')).toHaveTextContent("A page couldn't be read");
  });

  it('shows nothing when there are none', async () => {
    let asked = 0;
    server.use(http.get(CAPTURES, () => (asked++, HttpResponse.json({ captures: [] }))));
    renderLine();
    await new Promise((r) => setTimeout(r, 50));
    expect(asked).toBe(1);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('makes no request and shows nothing when disabled', async () => {
    let asked = 0;
    server.use(
      http.get(CAPTURES, () => (asked++, HttpResponse.json({ captures: [captureFixture()] }))),
    );
    renderLine(false);
    await new Promise((r) => setTimeout(r, 50));
    expect(asked).toBe(0);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
