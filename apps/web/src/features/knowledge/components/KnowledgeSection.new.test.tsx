import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { makeEntity, makeWorld, type Entity } from '@/features/knowledge/testing';
import { FakeEventSource, renderSection } from './liveTesting';

const SNAPSHOT = mswPath(worldPaths.snapshot);
const LAST_SEEN = mswPath(worldPaths.myState);

const person = (id: string, name: string, createdAt: string): Entity =>
  makeEntity({ id: `node-${id}`, name, created_at: createdAt }, [{ id: `claim-${id}` }]);
const OLD = '2026-11-01T10:00:00Z';
const FRESH = '2026-11-20T10:00:00Z';

/** One private document, like the server: 404 until written, version on each write. */
function fakeLastSeen(initial: string | null, { failRead = false, serverTime = '' } = {}) {
  let doc = initial === null ? null : { value: initial, version: 1 };
  const writes: Array<{ ifMatch: string | null; ifNoneMatch: string | null; value: string }> = [];
  server.use(
    http.get(LAST_SEEN, () => {
      if (failRead) return HttpResponse.json({ detail: 'boom' }, { status: 500 });
      return doc
        ? HttpResponse.json({
            key: 'details.last-seen',
            scope: 'me',
            version: doc.version,
            updated_at: OLD,
            value: doc.value,
          })
        : HttpResponse.json({ detail: 'not found' }, { status: 404 });
    }),
    http.put(LAST_SEEN, async ({ request }) => {
      const { value } = (await request.json()) as { value: string };
      writes.push({
        ifMatch: request.headers.get('If-Match'),
        ifNoneMatch: request.headers.get('If-None-Match'),
        value,
      });
      doc = { value, version: (doc?.version ?? 0) + 1 };
      return HttpResponse.json({
        key: 'details.last-seen',
        scope: 'me',
        version: doc.version,
        updated_at: serverTime || new Date().toISOString(),
      });
    }),
  );
  return { writes, stored: () => doc?.value };
}

function serveWorld(world: { entities: Entity[] }) {
  server.use(http.get(SNAPSHOT, () => HttpResponse.json(makeWorld(world.entities))));
}

const settle = () => new Promise((r) => setTimeout(r, 40));
const card = (name: string) =>
  screen.getByText(name).closest('[data-testid="detail-card"]') as HTMLElement;

beforeEach(() => {
  FakeEventSource.all = [];
  vi.stubGlobal('EventSource', FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

describe('Newly gathered details are marked quietly', () => {
  it('labels what was gathered since the last visit, and nothing the member had seen', async () => {
    const seen = fakeLastSeen('2026-11-10T00:00:00Z');
    serveWorld({ entities: [person('1', 'Aunt Rosa', OLD), person('2', 'Mill Street', FRESH)] });
    renderSection();

    await screen.findByText('Mill Street');
    await waitFor(() => expect(seen.writes).toHaveLength(1));
    expect(within(card('Mill Street')).getByText('New')).toBeInTheDocument();
    expect(within(card('Aunt Rosa')).queryByText('New')).not.toBeInTheDocument();
    // The visit's own write is a versioned replace of the document read.
    expect(seen.writes[0]).toMatchObject({ ifMatch: '"1"', ifNoneMatch: null });
    // Writing the new time does not clear the labels mid-visit.
    await settle();
    expect(within(card('Mill Street')).getByText('New')).toBeInTheDocument();
  });

  it('shows no label when the section is opened again with nothing gathered between', async () => {
    const seen = fakeLastSeen('2026-11-10T00:00:00Z');
    serveWorld({ entities: [person('2', 'Mill Street', FRESH)] });
    const first = renderSection();
    await screen.findByText('New');
    await waitFor(() => expect(seen.writes).toHaveLength(1));
    first.unmount();

    renderSection();
    await screen.findByText('Mill Street');
    await waitFor(() => expect(seen.writes).toHaveLength(2));
    await settle();
    expect(screen.queryByText('New')).not.toBeInTheDocument();
  });

  it('labels nothing on a first visit, and records the visit', async () => {
    const seen = fakeLastSeen(null);
    serveWorld({ entities: [person('1', 'Aunt Rosa', FRESH), person('2', 'Mill Street', FRESH)] });
    renderSection();

    await screen.findByText('Mill Street');
    await waitFor(() => expect(seen.writes).toHaveLength(1));
    expect(seen.writes[0]).toMatchObject({ ifMatch: null, ifNoneMatch: '*' });
    await settle();
    expect(screen.queryByText('New')).not.toBeInTheDocument();
  });

  it('labels each new detail on its own and states no count anywhere', async () => {
    fakeLastSeen('2026-11-10T00:00:00Z');
    serveWorld({
      entities: [
        person('1', 'Aunt Rosa', FRESH),
        person('2', 'Mill Street', FRESH),
        person('3', 'Harvest Fair', FRESH),
        person('4', 'Pocket watch', OLD),
      ],
    });
    const { container } = renderSection();

    expect(await screen.findAllByText('New')).toHaveLength(3);
    const text = container.textContent ?? '';
    expect(text).not.toMatch(/\d+\s+new|new\s+(details|people|places)|\(\d+\)/i);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('labels a detail that arrives while the section is open', async () => {
    fakeLastSeen('2026-11-10T00:00:00Z');
    const world = { entities: [person('1', 'Aunt Rosa', OLD)] };
    serveWorld(world);
    renderSection();
    await screen.findByText('Aunt Rosa');
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));

    world.entities = [...world.entities, person('2', 'Mill Street', new Date().toISOString())];
    act(() => FakeEventSource.last().emit('claim.proposed'));
    await screen.findByText('Mill Street');
    expect(within(card('Mill Street')).getByText('New')).toBeInTheDocument();
  });

  it('stores the server time when the device clock is far off', async () => {
    const seen = fakeLastSeen('2026-11-10T00:00:00Z', { serverTime: '2026-11-29T10:00:00Z' });
    serveWorld({ entities: [person('1', 'Aunt Rosa', OLD)] });
    renderSection();
    await waitFor(() => expect(seen.writes).toHaveLength(2));
    expect(seen.writes[1]).toMatchObject({ ifMatch: null, ifNoneMatch: null, value: '2026-11-29T10:00:00Z' });
  });

  it('shows no label, no error and writes nothing when the document cannot be read', async () => {
    const seen = fakeLastSeen('2026-11-10T00:00:00Z', { failRead: true });
    serveWorld({ entities: [person('2', 'Mill Street', FRESH)] });
    renderSection();
    await screen.findByText('Mill Street');
    await settle();
    expect(screen.queryByText('New')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(seen.writes).toHaveLength(0);
  });
});
