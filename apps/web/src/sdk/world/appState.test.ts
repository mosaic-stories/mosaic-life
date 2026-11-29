import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { createAppState, createWorldClient, WorldConflictError } from './index';
import type { AppStateRef } from './index';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const BASE = `*/api/world/v1/legacies/${LEGACY}/apps/web/state`;
const ref: AppStateRef = {
  legacyId: LEGACY,
  appId: 'web',
  scope: 'me',
  key: 'layout',
};

/** A one-document server enforcing If-Match and If-None-Match: * like the API. */
function fakeStore(initial?: { value: unknown; version: number }) {
  let doc = initial ?? null;
  const writes: Array<{ ifMatch: string | null; ifNoneMatch: string | null }> = [];
  const meta = (version: number) => ({
    key: 'layout',
    scope: 'me',
    version,
    updated_at: '2026-11-29T00:00:00Z',
  });
  server.use(
    http.get(`${BASE}/me/layout`, () =>
      doc
        ? HttpResponse.json(
            { ...meta(doc.version), value: doc.value },
            { headers: { ETag: `"${doc.version}"` } },
          )
        : HttpResponse.json({ detail: 'not found' }, { status: 404 }),
    ),
    http.put(`${BASE}/me/layout`, async ({ request }) => {
      const ifMatch = request.headers.get('If-Match');
      const ifNoneMatch = request.headers.get('If-None-Match');
      writes.push({ ifMatch, ifNoneMatch });
      const body = (await request.json()) as { value: unknown };
      const stale =
        (ifNoneMatch === '*' && doc !== null) ||
        (ifMatch !== null && ifMatch !== `"${doc?.version}"`);
      if (stale) return HttpResponse.json({ detail: 'precondition failed' }, { status: 412 });
      doc = { value: body.value, version: (doc?.version ?? 0) + 1 };
      return HttpResponse.json(meta(doc.version), {
        headers: { ETag: `"${doc.version}"` },
      });
    }),
  );
  return { writes };
}

describe('app-state helpers', () => {
  it('carries the version from a read into the next write', async () => {
    const { writes } = fakeStore({ value: { a: 1 }, version: 3 });
    const state = createAppState(createWorldClient());
    const entry = await state.read<{ a: number }>(ref);
    expect(entry).toMatchObject({ value: { a: 1 }, version: 3 });

    const next = await state.write(entry, { a: 2 });
    expect(writes[0]).toEqual({ ifMatch: '"3"', ifNoneMatch: null });
    expect(next).toMatchObject({ value: { a: 2 }, version: 4 });

    // The returned entry carries version 4 into the following write.
    await state.write(next, { a: 3 });
    expect(writes[1].ifMatch).toBe('"4"');
  });

  it('surfaces a stale write as a WorldConflictError', async () => {
    fakeStore({ value: { a: 1 }, version: 3 });
    const state = createAppState(createWorldClient());
    const mine = await state.read(ref);
    const theirs = await state.read(ref);
    await state.write(theirs, { a: 'theirs' });

    await expect(state.write(mine, { a: 'mine' })).rejects.toBeInstanceOf(WorldConflictError);
    const fresh = await state.read(ref);
    expect(fresh.value).toEqual({ a: 'theirs' });
  });

  it('creates only when the key is free', async () => {
    const { writes } = fakeStore();
    const state = createAppState(createWorldClient());
    const created = await state.create(ref, { a: 1 });
    expect(created.version).toBe(1);
    expect(writes[0]).toEqual({ ifMatch: null, ifNoneMatch: '*' });

    await expect(state.create(ref, { a: 2 })).rejects.toBeInstanceOf(WorldConflictError);
  });

  it('lists documents without values and removes one', async () => {
    let removed = false;
    server.use(
      http.get(`${BASE}/`, () =>
        HttpResponse.json({
          items: [
            {
              scope: 'shared',
              key: 'k',
              version: 2,
              updated_at: '2026-11-29T00:00:00Z',
            },
          ],
        }),
      ),
      http.delete(`${BASE}/shared/k`, () => {
        removed = true;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const state = createAppState(createWorldClient());
    expect(await state.list(LEGACY, 'web')).toEqual([
      {
        scope: 'shared',
        key: 'k',
        version: 2,
        updatedAt: '2026-11-29T00:00:00Z',
      },
    ]);
    await state.remove({ ...ref, scope: 'shared', key: 'k' });
    expect(removed).toBe(true);
  });
});
