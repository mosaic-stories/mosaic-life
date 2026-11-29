import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { createWorldClient, unwrap, WorldApiError, WorldConflictError } from './index';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const WORLD = `*/api/world/v1/legacies/${LEGACY}/world`;

describe('createWorldClient', () => {
  it('returns data and the ETag on 200 and sends the session cookie', async () => {
    let credentials = '';
    server.use(
      http.get(WORLD, ({ request }) => {
        credentials = request.credentials;
        return HttpResponse.json({ cursor: 'c1' }, { headers: { ETag: 'W/"abc"' } });
      }),
    );
    const client = createWorldClient();
    const res = unwrap(
      await client.GET('/api/world/v1/legacies/{legacy_id}/world', {
        params: { path: { legacy_id: LEGACY } },
      }),
    );
    expect(res.notModified).toBe(false);
    expect(res.etag).toBe('W/"abc"');
    expect(res.data).toMatchObject({ cursor: 'c1' });
    expect(credentials).toBe('include');
  });

  it('treats 304 as not modified and sends If-None-Match', async () => {
    let seen: string | null = null;
    server.use(
      http.get(WORLD, ({ request }) => {
        seen = request.headers.get('If-None-Match');
        return new HttpResponse(null, {
          status: 304,
          headers: { ETag: 'W/"abc"' },
        });
      }),
    );
    const res = unwrap(
      await createWorldClient().GET('/api/world/v1/legacies/{legacy_id}/world', {
        params: { path: { legacy_id: LEGACY } },
        headers: { 'If-None-Match': 'W/"abc"' },
      }),
    );
    expect(seen).toBe('W/"abc"');
    expect(res).toEqual({ notModified: true, status: 304, etag: 'W/"abc"' });
  });

  it('surfaces 412 as a WorldConflictError carrying the body', async () => {
    server.use(
      http.put(`*/api/world/v1/legacies/${LEGACY}/apps/web/state/me/k`, () =>
        HttpResponse.json({ detail: 'precondition failed' }, { status: 412 }),
      ),
    );
    const call = async () =>
      unwrap(
        await createWorldClient().PUT(
          '/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state/me/{key}',
          {
            params: {
              path: { legacy_id: LEGACY, app_id: 'web', key: 'k' },
              header: { 'if-match': '"1"' },
            },
            body: { value: 1 },
          },
        ),
      );
    await expect(call()).rejects.toBeInstanceOf(WorldConflictError);
    await expect(call()).rejects.toMatchObject({
      status: 412,
      body: { detail: 'precondition failed' },
    });
  });

  it('surfaces other failures as a WorldApiError with status and body', async () => {
    server.use(
      http.get(WORLD, () => HttpResponse.json({ detail: 'Not a member' }, { status: 403 })),
    );
    const call = async () =>
      unwrap(
        await createWorldClient().GET('/api/world/v1/legacies/{legacy_id}/world', {
          params: { path: { legacy_id: LEGACY } },
        }),
      );
    const err = await call().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(WorldApiError);
    expect(err).not.toBeInstanceOf(WorldConflictError);
    expect(err).toMatchObject({
      status: 403,
      body: { detail: 'Not a member' },
    });
  });

  it('calls onUnauthorized on a 401', async () => {
    server.use(http.get(WORLD, () => new HttpResponse(null, { status: 401 })));
    const onUnauthorized = vi.fn();
    const res = await createWorldClient({ onUnauthorized }).GET(
      '/api/world/v1/legacies/{legacy_id}/world',
      { params: { path: { legacy_id: LEGACY } } },
    );
    expect(res.response.status).toBe(401);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });
});
