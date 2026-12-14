import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import {
  createWorldClient,
  removeMediaDescription,
  requestMediaDescription,
  WorldApiError,
} from './index';
import { mswPath, worldPaths } from './testing';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const MEDIA = '33333333-3333-4333-8333-333333333333';

function concrete(template: string): string {
  return template.replace('{legacy_id}', LEGACY).replace('{media_id}', MEDIA);
}

describe('requestMediaDescription', () => {
  it('POSTs to the description path and returns the state after the request', async () => {
    let method = '';
    let pathname = '';
    server.use(
      http.post(mswPath(worldPaths.mediaDescription), ({ request }) => {
        method = request.method;
        pathname = new URL(request.url).pathname;
        return HttpResponse.json({ description_status: 'queued' }, { status: 202 });
      }),
    );

    const res = await requestMediaDescription(createWorldClient(), LEGACY, MEDIA);

    expect(method).toBe('POST');
    expect(pathname).toBe(concrete(worldPaths.mediaDescription));
    expect(res).toEqual({ description_status: 'queued' });
  });

  it.each([403, 404, 409, 429])('throws WorldApiError with %i', async (status) => {
    server.use(
      http.post(mswPath(worldPaths.mediaDescription), () => new HttpResponse(null, { status })),
    );

    const call = requestMediaDescription(createWorldClient(), LEGACY, MEDIA);
    await expect(call).rejects.toMatchObject({ status });
    await expect(
      requestMediaDescription(createWorldClient(), LEGACY, MEDIA),
    ).rejects.toBeInstanceOf(WorldApiError);
  });
});

describe('removeMediaDescription', () => {
  it('DELETEs the description path and resolves on 204', async () => {
    let method = '';
    let pathname = '';
    server.use(
      http.delete(mswPath(worldPaths.mediaDescription), ({ request }) => {
        method = request.method;
        pathname = new URL(request.url).pathname;
        return new HttpResponse(null, { status: 204 });
      }),
    );

    await expect(
      removeMediaDescription(createWorldClient(), LEGACY, MEDIA),
    ).resolves.toBeUndefined();

    expect(method).toBe('DELETE');
    expect(pathname).toBe(concrete(worldPaths.mediaDescription));
  });

  it('throws WorldApiError with 403 for anyone but the requester or the owner', async () => {
    server.use(
      http.delete(mswPath(worldPaths.mediaDescription), () => new HttpResponse(null, { status: 403 })),
    );

    await expect(removeMediaDescription(createWorldClient(), LEGACY, MEDIA)).rejects.toMatchObject({
      status: 403,
    });
  });
});
