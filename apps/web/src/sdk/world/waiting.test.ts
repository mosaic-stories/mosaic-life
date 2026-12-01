import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { createWorldClient, getWaiting, WorldApiError } from './index';
import { mswPath, worldPaths } from './testing';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const WAITING = mswPath(worldPaths.waiting);

const ANSWER = {
  viewer: { role: 'advocate', can_review: true },
  details: {
    count: 2,
    newest_at: '2026-11-29T10:00:00Z',
    sample: [{ id: '22222222-2222-4222-8222-222222222222', type: 'person', name: 'Aunt Rosa' }],
  },
};

describe('getWaiting', () => {
  it('asks the legacy-scoped path and returns the body', async () => {
    let path = '';
    server.use(
      http.get(WAITING, ({ request }) => {
        path = new URL(request.url).pathname;
        return HttpResponse.json(ANSWER);
      }),
    );

    const res = await getWaiting(createWorldClient(), LEGACY);

    expect(path).toBe(worldPaths.waiting.replace('{legacy_id}', LEGACY));
    expect(res).toEqual(ANSWER);
  });

  it('throws WorldApiError carrying the status for a non-member', async () => {
    server.use(http.get(WAITING, () => HttpResponse.json({ detail: 'no' }, { status: 403 })));

    const error = await getWaiting(createWorldClient(), LEGACY).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(WorldApiError);
    expect((error as WorldApiError).status).toBe(403);
  });

  it('throws WorldApiError for a server failure', async () => {
    server.use(http.get(WAITING, () => HttpResponse.json({ detail: 'boom' }, { status: 500 })));

    await expect(getWaiting(createWorldClient(), LEGACY)).rejects.toMatchObject({ status: 500 });
  });
});
