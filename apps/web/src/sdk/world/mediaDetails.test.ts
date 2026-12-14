import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import {
  createWorldClient,
  getMedia,
  retryMediaPreparation,
  updateMediaDetails,
  WorldApiError,
} from './index';
import { mswPath, worldMediaDetailFixture, worldPaths } from './testing';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const MEDIA = '33333333-3333-4333-8333-333333333333';

function concrete(template: string): string {
  return template.replace('{legacy_id}', LEGACY).replace('{media_id}', MEDIA);
}

describe('getMedia', () => {
  it('reads the item and returns the uploader view with suggestions', async () => {
    let pathname = '';
    const detail = worldMediaDetailFixture({
      preparing: true,
      suggestions: { taken_on: '2019-07-04', place: 'Rye, NH' },
    });
    server.use(
      http.get(mswPath(worldPaths.media), ({ request }) => {
        pathname = new URL(request.url).pathname;
        return HttpResponse.json(detail);
      }),
    );

    const res = await getMedia(createWorldClient(), LEGACY, MEDIA);

    expect(pathname).toBe(concrete(worldPaths.media));
    expect(res).toEqual(detail);
  });

  it('throws WorldApiError with 404 for an item the caller may not read', async () => {
    server.use(
      http.get(mswPath(worldPaths.media), () => new HttpResponse(null, { status: 404 })),
    );

    await expect(getMedia(createWorldClient(), LEGACY, MEDIA)).rejects.toMatchObject({
      status: 404,
    });
    await expect(getMedia(createWorldClient(), LEGACY, MEDIA)).rejects.toBeInstanceOf(
      WorldApiError,
    );
  });
});

describe('updateMediaDetails', () => {
  it('PATCHes only the fields sent, in snake_case, including a dismissed suggestion', async () => {
    let body: unknown;
    let method = '';
    let pathname = '';
    const detail = worldMediaDetailFixture({ date_taken: '2019-07-04', location: 'Rye, NH' });
    server.use(
      http.patch(mswPath(worldPaths.mediaDetails), async ({ request }) => {
        method = request.method;
        pathname = new URL(request.url).pathname;
        body = await request.json();
        return HttpResponse.json(detail);
      }),
    );

    const res = await updateMediaDetails(createWorldClient(), LEGACY, MEDIA, {
      date_taken: '2019-07-04',
      location: 'Rye, NH',
      dismiss: ['taken_on', 'place'],
    });

    expect(method).toBe('PATCH');
    expect(pathname).toBe(concrete(worldPaths.mediaDetails));
    expect(body).toEqual({
      date_taken: '2019-07-04',
      location: 'Rye, NH',
      dismiss: ['taken_on', 'place'],
    });
    expect(res).toEqual(detail);
  });

  it('sends null to clear a field', async () => {
    let body: unknown;
    server.use(
      http.patch(mswPath(worldPaths.mediaDetails), async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(worldMediaDetailFixture());
      }),
    );

    await updateMediaDetails(createWorldClient(), LEGACY, MEDIA, { caption: null });

    expect(body).toEqual({ caption: null });
  });

  it('throws WorldApiError with 403 for a reader who may not change the item', async () => {
    server.use(
      http.patch(mswPath(worldPaths.mediaDetails), () => new HttpResponse(null, { status: 403 })),
    );

    await expect(
      updateMediaDetails(createWorldClient(), LEGACY, MEDIA, { caption: 'x' }),
    ).rejects.toMatchObject({ status: 403 });
  });
});

describe('retryMediaPreparation', () => {
  it('POSTs to the preparation path and returns the item', async () => {
    let method = '';
    let pathname = '';
    const detail = worldMediaDetailFixture({ preparation_failed: false, preparing: true });
    server.use(
      http.post(mswPath(worldPaths.mediaPreparation), ({ request }) => {
        method = request.method;
        pathname = new URL(request.url).pathname;
        return HttpResponse.json(detail);
      }),
    );

    const res = await retryMediaPreparation(createWorldClient(), LEGACY, MEDIA);

    expect(method).toBe('POST');
    expect(pathname).toBe(concrete(worldPaths.mediaPreparation));
    expect(res).toEqual(detail);
  });

  it('throws WorldApiError with 409 when the photo is not in a failed state', async () => {
    server.use(
      http.post(mswPath(worldPaths.mediaPreparation), () => new HttpResponse(null, { status: 409 })),
    );

    await expect(retryMediaPreparation(createWorldClient(), LEGACY, MEDIA)).rejects.toMatchObject({
      status: 409,
    });
  });
});
