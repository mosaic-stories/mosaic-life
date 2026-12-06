import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { worldMediaFixture } from './testing';
import {
  applyWorldResponse,
  createWorldClient,
  fetchWorld,
  type WorldClaim,
  type WorldNode,
  type WorldSnapshot,
  type WorldState,
} from './index';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const WORLD = `*/api/world/v1/legacies/${LEGACY}/world`;

const node = (id: string, name = id): WorldNode => ({
  id,
  name,
  type: 'person',
  created_at: '2026-01-01T00:00:00Z',
});
const claim = (id: string, status: WorldClaim['status'] = 'proposed'): WorldClaim => ({
  id,
  status,
  predicate: 'family_of',
  subject_node_id: 'n1',
  object_node_id: 'n2',
  evidence: [],
  source: { kind: 'extraction', asserted_at: '2026-01-01T00:00:00Z' },
});

function snapshot(over: Partial<WorldSnapshot> = {}): WorldSnapshot {
  return {
    mode: 'full',
    cursor: 'c1',
    legacy: { id: LEGACY, name: 'Ada' },
    viewer: { role: 'advocate', can_review: true },
    nodes: [node('n1'), node('n2')],
    claims: [claim('k1'), claim('k2')],
    stories: [],
    users: [],
    people: [],
    media: [],
    present: null,
    ...over,
  };
}

const held = (): WorldState =>
  applyWorldResponse(undefined, snapshot(), 'W/"a"', false) as WorldState;

function reply(body: WorldSnapshot, etag: string) {
  return HttpResponse.json(body, { headers: { ETag: etag } });
}

describe('applyWorldResponse', () => {
  it('replaces everything on a full response', () => {
    const next = applyWorldResponse(
      held(),
      snapshot({ cursor: 'c9', nodes: [node('n9')], claims: [] }),
      'W/"z"',
      false,
    );
    expect(next?.nodes.map((n) => n.id)).toEqual(['n9']);
    expect(next?.claims).toEqual([]);
    expect(next).toMatchObject({ cursor: 'c9', etag: 'W/"z"' });
  });

  it('updates and inserts changed items and keeps the others by identity', () => {
    const prev = held();
    const next = applyWorldResponse(
      prev,
      snapshot({
        mode: 'delta',
        people: [],
        cursor: 'c2',
        nodes: [node('n3')],
        claims: [claim('k1', 'confirmed')],
        present: {
          people: [],
          media: [],
          nodes: ['n1', 'n2', 'n3'],
          claims: ['k1', 'k2'],
          stories: [],
          users: [],
        },
      }),
      'W/"b"',
      false,
    );
    expect(next?.nodes.map((n) => n.id)).toEqual(['n1', 'n2', 'n3']);
    expect(next?.claims[0]?.status).toBe('confirmed');
    expect(next?.claims[1]).toBe(prev.claims[1]);
    expect(next?.nodes[0]).toBe(prev.nodes[0]);
    expect(next).toMatchObject({ cursor: 'c2', etag: 'W/"b"' });
    expect(prev.claims[0]?.status).toBe('proposed');
  });

  it('drops items missing from present', () => {
    const next = applyWorldResponse(
      held(),
      snapshot({
        mode: 'delta',
        people: [],
        cursor: 'c2',
        nodes: [],
        claims: [],
        present: { people: [], nodes: ['n1'], claims: ['k2'], stories: [], users: [], media: [] },
      }),
      null,
      false,
    );
    expect(next?.nodes.map((n) => n.id)).toEqual(['n1']);
    expect(next?.claims.map((c) => c.id)).toEqual(['k2']);
  });

  it('returns null when present names an item it does not hold', () => {
    const next = applyWorldResponse(
      held(),
      snapshot({
        mode: 'delta',
        people: [],
        nodes: [],
        claims: [],
        present: {
          people: [],
          media: [],
          nodes: ['n1', 'ghost'],
          claims: ['k1'],
          stories: [],
          users: [],
        },
      }),
      null,
      false,
    );
    expect(next).toBeNull();
  });

  describe('media', () => {
    const photo = (id: string, caption: string | null = null) =>
      worldMediaFixture({ id, caption });
    const heldWithMedia = (): WorldState =>
      applyWorldResponse(
        undefined,
        snapshot({ media: [photo('m1'), photo('m2')] }),
        'W/"a"',
        false,
      ) as WorldState;
    const present = (media: string[]) => ({
      nodes: ['n1', 'n2'],
      claims: ['k1', 'k2'],
      stories: [],
      users: [],
      people: [],
      media,
    });

    it('keeps media from a full snapshot', () => {
      const state = heldWithMedia();
      expect(state.media.map((m) => m.id)).toEqual(['m1', 'm2']);
    });

    it('adds, updates and drops media in a delta', () => {
      const prev = heldWithMedia();
      const next = applyWorldResponse(
        prev,
        snapshot({
          mode: 'delta',
          people: [],
          cursor: 'c2',
          nodes: [],
          claims: [],
          media: [photo('m1', 'On the porch'), photo('m3')],
          present: present(['m1', 'm3']),
        }),
        'W/"b"',
        false,
      );
      expect(next?.media.map((m) => m.id)).toEqual(['m1', 'm3']);
      expect(next?.media[0]?.caption).toBe('On the porch');
      expect(prev.media.map((m) => m.id)).toEqual(['m1', 'm2']);
    });

    it('keeps unchanged media by identity', () => {
      const prev = heldWithMedia();
      const next = applyWorldResponse(
        prev,
        snapshot({
          mode: 'delta',
          people: [],
          nodes: [],
          claims: [],
          media: [],
          present: present(['m1', 'm2']),
        }),
        null,
        false,
      );
      expect(next?.media[0]).toBe(prev.media[0]);
    });

    it('returns null when present.media names an unknown id', () => {
      const next = applyWorldResponse(
        heldWithMedia(),
        snapshot({
          mode: 'delta',
          people: [],
          nodes: [],
          claims: [],
          media: [],
          present: present(['m1', 'ghost']),
        }),
        null,
        false,
      );
      expect(next).toBeNull();
    });
  });

  it('returns null for a delta with nothing to apply it to', () => {
    const delta = snapshot({
      mode: 'delta',
      people: [],
      present: { people: [], nodes: [], claims: [], stories: [], users: [], media: [] },
    });
    expect(applyWorldResponse(undefined, delta, null, false)).toBeNull();
    expect(applyWorldResponse(held(), delta, null, true)).toBeNull();
  });
});

describe('fetchWorld', () => {
  // Created per test: MSW patches the global fetch in `beforeAll`.
  let client: ReturnType<typeof createWorldClient>;
  beforeEach(() => {
    client = createWorldClient();
  });

  it('does a full load, sends include=disputed and keeps the ETag', async () => {
    let url: URL | null = null;
    server.use(
      http.get(WORLD, ({ request }) => {
        url = new URL(request.url);
        return reply(snapshot(), 'W/"a"');
      }),
    );
    const state = await fetchWorld(client, LEGACY, { includeDisputed: true });
    expect(url!.searchParams.get('include')).toBe('disputed');
    expect(url!.searchParams.has('since')).toBe(false);
    expect(state).toMatchObject({
      cursor: 'c1',
      etag: 'W/"a"',
      includeDisputed: true,
    });
    expect(state.nodes).toHaveLength(2);
  });

  it('syncs from the cursor with If-None-Match and returns prev on 304', async () => {
    const prev = held();
    let seen: { since: string | null; inm: string | null } | null = null;
    server.use(
      http.get(WORLD, ({ request }) => {
        seen = {
          since: new URL(request.url).searchParams.get('since'),
          inm: request.headers.get('If-None-Match'),
        };
        return new HttpResponse(null, {
          status: 304,
          headers: { ETag: 'W/"a"' },
        });
      }),
    );
    const state = await fetchWorld(client, LEGACY, { prev });
    expect(seen).toEqual({ since: 'c1', inm: 'W/"a"' });
    expect(state).toBe(prev);
  });

  it('applies a delta (update and drop)', async () => {
    server.use(
      http.get(WORLD, () =>
        reply(
          snapshot({
            mode: 'delta',
            people: [],
            cursor: 'c2',
            nodes: [],
            claims: [claim('k1', 'confirmed')],
            present: {
              people: [],
              media: [],
              nodes: ['n1', 'n2'],
              claims: ['k1'],
              stories: [],
              users: [],
            },
          }),
          'W/"b"',
        ),
      ),
    );
    const state = await fetchWorld(client, LEGACY, { prev: held() });
    expect(state.claims).toEqual([claim('k1', 'confirmed')]);
    expect(state).toMatchObject({ cursor: 'c2', etag: 'W/"b"' });
  });

  it('replaces everything when the server answers full to a sync', async () => {
    server.use(
      http.get(WORLD, () => reply(snapshot({ cursor: 'c7', nodes: [node('n7')] }), 'W/"c"')),
    );
    const state = await fetchWorld(client, LEGACY, { prev: held() });
    expect(state.nodes.map((n) => n.id)).toEqual(['n7']);
    expect(state.cursor).toBe('c7');
  });

  it('fetches a full snapshot, without cursor or tag, when present names an unknown id', async () => {
    const calls: Array<{ since: string | null; inm: string | null }> = [];
    server.use(
      http.get(WORLD, ({ request }) => {
        const since = new URL(request.url).searchParams.get('since');
        calls.push({ since, inm: request.headers.get('If-None-Match') });
        return since
          ? reply(
              snapshot({
                mode: 'delta',
                people: [],
                cursor: 'c2',
                nodes: [],
                claims: [],
                present: {
                  people: [],
                  media: [],
                  nodes: ['n1', 'ghost'],
                  claims: [],
                  stories: [],
                  users: [],
                },
              }),
              'W/"b"',
            )
          : reply(snapshot({ cursor: 'c3', nodes: [node('n1'), node('ghost')] }), 'W/"c"');
      }),
    );
    const state = await fetchWorld(client, LEGACY, { prev: held() });
    expect(calls).toEqual([
      { since: 'c1', inm: 'W/"a"' },
      { since: null, inm: null },
    ]);
    expect(state.nodes.map((n) => n.id)).toEqual(['n1', 'ghost']);
    expect(state.cursor).toBe('c3');
  });

  it('loads in full when forced or when include changed', async () => {
    const sinces: Array<string | null> = [];
    server.use(
      http.get(WORLD, ({ request }) => {
        sinces.push(new URL(request.url).searchParams.get('since'));
        return reply(snapshot(), 'W/"a"');
      }),
    );
    await fetchWorld(client, LEGACY, { prev: held(), full: true });
    await fetchWorld(client, LEGACY, { prev: held(), includeDisputed: true });
    expect(sinces).toEqual([null, null]);
  });

  it('lets the caller hold back a value through reconcile', async () => {
    const prev = held();
    server.use(
      http.get(WORLD, () =>
        reply(
          snapshot({
            mode: 'delta',
            people: [],
            cursor: 'c2',
            claims: [claim('k1', 'disputed')],
            nodes: [],
            present: {
              people: [],
              media: [],
              nodes: ['n1', 'n2'],
              claims: ['k1', 'k2'],
              stories: [],
              users: [],
            },
          }),
          'W/"b"',
        ),
      ),
    );
    const state = await fetchWorld(client, LEGACY, {
      prev,
      reconcile: (next, before) => ({
        ...next,
        claims: next.claims.map((c) =>
          c.id === 'k1' ? (before?.claims.find((p) => p.id === 'k1') ?? c) : c,
        ),
      }),
    });
    expect(state.claims[0]?.status).toBe('proposed');
    expect(state.cursor).toBe('c2');
  });
});
