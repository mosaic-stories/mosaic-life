import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { makeEntity, makeWorld, USERS, type Entity } from '@/features/knowledge/testing';
import { FakeEventSource, renderSection } from './liveTesting';

const SNAPSHOT = mswPath(worldPaths.snapshot);
const EVENTS = mswPath(worldPaths.events);
const REVIEW = mswPath(worldPaths.confirm);

const rosa = () => makeEntity({}, [{ id: 'c-rosa' }]);
const mill = () =>
  makeEntity({ id: 'node-2', type: 'place', name: 'Mill Street' }, [
    { id: 'c-mill', evidence: [{ story_id: 'story-3', role: 'mentions' }] },
  ]);

/** Serves whatever `world.entities` holds; records each request's URL. */
function serve(world: { entities: Entity[] }) {
  const urls: URL[] = [];
  server.use(
    http.get(SNAPSHOT, ({ request }) => {
      urls.push(new URL(request.url));
      return HttpResponse.json(makeWorld(world.entities));
    }),
    // A first visit: the "New" label has nothing to show.
    http.get(mswPath(worldPaths.myState), () => HttpResponse.json({}, { status: 404 })),
    http.put(mswPath(worldPaths.myState), () =>
      HttpResponse.json({ key: 'details.last-seen', scope: 'me', version: 1, updated_at: new Date().toISOString() }),
    ),
  );
  return urls;
}

const card = (name: string) =>
  screen.getByText(name).closest('[data-testid="detail-card"]') as HTMLElement;

beforeEach(() => {
  FakeEventSource.all = [];
  vi.stubGlobal('EventSource', FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

describe('The section stays current', () => {
  it('shows a person from a story saved elsewhere, as suggested, without a reload', async () => {
    const world = { entities: [rosa()] };
    serve(world);
    renderSection();
    await screen.findByText('Aunt Rosa');
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    expect(FakeEventSource.last().url).toContain('/events?include=disputed');

    world.entities = [rosa(), mill()];
    act(() => FakeEventSource.last().emit('claim.proposed', { kind: 'claim', id: 'c-mill' }));

    expect(await screen.findByText('Mill Street')).toBeInTheDocument();
    expect(within(card('Mill Street')).getByText(/Suggested from/)).toBeInTheDocument();
  });

  it('shows another member confirming a detail, with their name', async () => {
    const world = { entities: [rosa()] };
    serve(world);
    renderSection();
    await screen.findByText('Aunt Rosa');
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));

    world.entities = [makeEntity({}, [{ id: 'c-rosa', status: 'confirmed', confirmed_by: ['u2'] }])];
    act(() => FakeEventSource.last().emit('claim.confirmed', { kind: 'claim', id: 'c-rosa' }));

    expect(await screen.findByText(/Confirmed by Sam Ortiz/)).toBeInTheDocument();
  });

  it("keeps the member's own mark while it is being saved, then settles on the server's view", async () => {
    const world = { entities: [rosa()] };
    const urls = serve(world);
    let release: () => void = () => {};
    const saving = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.post(REVIEW, async () => {
        await saving;
        world.entities = [makeEntity({}, [{ id: 'c-rosa', status: 'confirmed', confirmed_by: ['u1'], my_mark: 'confirm' }])];
        return HttpResponse.json({
          ...world.entities[0]!.claims[0],
          confirmed_by: [{ user_id: 'u1', name: USERS[0]!.name }],
        });
      }),
    );
    renderSection();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Looks right: Aunt Rosa' }));
    expect(within(card('Aunt Rosa')).getByText(/Confirmed by/)).toBeInTheDocument();

    // An update arrives from elsewhere; the server has not recorded the mark yet.
    const before = urls.length;
    act(() => FakeEventSource.last().emit('story.updated', { kind: 'story', id: 'story-1' }));
    await waitFor(() => expect(urls.length).toBeGreaterThan(before));
    await new Promise((r) => setTimeout(r, 30));
    expect(within(card('Aunt Rosa')).getByText(/Confirmed by/)).toBeInTheDocument();
    expect(within(card('Aunt Rosa')).queryByText(/Suggested from/)).not.toBeInTheDocument();

    // The save finishes; a held-back sync leads to one full load, ending on the server's view.
    const afterSync = urls.length;
    release();
    await waitFor(() => expect(urls.length).toBeGreaterThan(afterSync));
    expect(urls[urls.length - 1]!.searchParams.has('since')).toBe(false);
    await waitFor(() =>
      expect(within(card('Aunt Rosa')).getByText(/Confirmed by Maya Lee/)).toBeInTheDocument(),
    );
  });

  it('loads without any error when the stream is refused, and refreshes on returning', async () => {
    const world = { entities: [rosa()] };
    serve(world);
    server.use(http.get(EVENTS, () => new HttpResponse(null, { status: 503 })));
    renderSection();
    await screen.findByText('Aunt Rosa');
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));
    act(() => FakeEventSource.last().refuse());
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('Aunt Rosa')).toBeInTheDocument();

    world.entities = [rosa(), mill()];
    act(() => {
      window.dispatchEvent(new Event('focus'));
    });
    expect(await screen.findByText('Mill Street')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('works the same where the browser has no EventSource', async () => {
    vi.stubGlobal('EventSource', undefined);
    const world = { entities: [rosa()] };
    serve(world);
    renderSection();
    await screen.findByText('Aunt Rosa');

    world.entities = [rosa(), mill()];
    act(() => {
      window.dispatchEvent(new Event('focus'));
    });
    expect(await screen.findByText('Mill Street')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps showing what it has when a background refresh fails', async () => {
    const world = { entities: [rosa()] };
    serve(world);
    renderSection();
    await screen.findByText('Aunt Rosa');
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(1));

    server.use(http.get(SNAPSHOT, () => HttpResponse.json({ detail: 'boom' }, { status: 500 })));
    act(() => FakeEventSource.last().emit('sync', {}));
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('Aunt Rosa')).toBeInTheDocument();
  });
});
