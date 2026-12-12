import { http, HttpResponse } from 'msw';
import source from './attachments.ts?raw';
import { server } from '@/test/mocks/server';
import {
  attachMedia,
  confirmMediaUpload,
  createMediaUpload,
  createWorldClient,
  detachMedia,
  listStoryAttachments,
  putUpload,
  WorldApiError,
} from './index';
import {
  mswPath,
  worldAttachmentFixture,
  worldAttachmentWithMediaFixture,
  worldMediaFixture,
  worldMediaUploadFixture,
  worldPaths,
} from './testing';

const LEGACY = '11111111-1111-4111-8111-111111111111';
const STORY = '22222222-2222-4222-8222-222222222222';
const MEDIA = '33333333-3333-4333-8333-333333333333';

describe('createMediaUpload', () => {
  it('posts the snake_case body with gallery defaulting to false', async () => {
    let body: unknown;
    let pathname = '';
    server.use(
      http.post(mswPath(worldPaths.mediaUploads), async ({ request }) => {
        body = await request.json();
        pathname = new URL(request.url).pathname;
        return HttpResponse.json(worldMediaUploadFixture(), { status: 201 });
      }),
    );

    const res = await createMediaUpload(createWorldClient(), LEGACY, {
      filename: 'porch.jpg',
      contentType: 'image/jpeg',
      sizeBytes: 1024,
    });

    expect(pathname).toBe(worldPaths.mediaUploads.replace('{legacy_id}', LEGACY));
    expect(body).toEqual({
      filename: 'porch.jpg',
      content_type: 'image/jpeg',
      size_bytes: 1024,
      gallery: false,
    });
    expect(res).toEqual(worldMediaUploadFixture());
  });

  it('throws WorldApiError for a disallowed file', async () => {
    server.use(
      http.post(mswPath(worldPaths.mediaUploads), () => new HttpResponse(null, { status: 400 })),
    );

    await expect(
      createMediaUpload(createWorldClient(), LEGACY, {
        filename: 'x.exe',
        contentType: 'application/x-msdownload',
        sizeBytes: 1,
      }),
    ).rejects.toMatchObject({ status: 400 });
  });
});

describe('putUpload', () => {
  it.each([
    ['/media/user/letter.png', 'same-origin'],
    ['/other/letter.png', 'omit'],
    ['https://uploads.example.test/media/letter.png?sig=abc', 'omit'],
    ['//uploads.example.test/media/letter.png', 'omit'],
  ])('uses the expected credentials mode for %s', async (upload_url, credentials) => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response());
    try {
      await putUpload(worldMediaUploadFixture({ upload_url }), new Blob(['page']));
      expect(fetchSpy).toHaveBeenCalledWith(upload_url, expect.objectContaining({ credentials }));
    } finally {
      fetchSpy.mockRestore();
    }
  });

  it('PUTs the file to the given URL with the given headers and no credentials', async () => {
    const upload = worldMediaUploadFixture({ upload_headers: { 'Content-Type': 'image/png', 'x-amz-meta': 'a' } });
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response(null, { status: 200 }));
    const file = new File(['abc'], 'a.png', { type: 'image/png' });

    await putUpload(upload, file);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0]!;
    expect(url).toBe(upload.upload_url);
    expect(init?.method).toBe('PUT');
    expect(init?.credentials).toBe('omit');
    expect(init?.headers).toEqual(upload.upload_headers);
    expect(init?.body).toBe(file);
    fetchSpy.mockRestore();
  });

  it('throws WorldApiError carrying the storage status', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response(null, { status: 403 }));

    const error = await putUpload(worldMediaUploadFixture(), new Blob(['x'])).catch(
      (e: unknown) => e,
    );

    expect(error).toBeInstanceOf(WorldApiError);
    expect((error as WorldApiError).status).toBe(403);
    fetchSpy.mockRestore();
  });
});

describe('confirmMediaUpload', () => {
  it('posts to the confirm path and returns the media', async () => {
    let pathname = '';
    server.use(
      http.post(mswPath(worldPaths.mediaConfirm), ({ request }) => {
        pathname = new URL(request.url).pathname;
        return HttpResponse.json(worldMediaFixture());
      }),
    );

    const res = await confirmMediaUpload(createWorldClient(), LEGACY, MEDIA);

    expect(pathname).toBe(
      worldPaths.mediaConfirm.replace('{legacy_id}', LEGACY).replace('{media_id}', MEDIA),
    );
    expect(res).toEqual(worldMediaFixture());
  });

  it('throws WorldApiError when the stored file does not match', async () => {
    server.use(
      http.post(mswPath(worldPaths.mediaConfirm), () => new HttpResponse(null, { status: 400 })),
    );

    await expect(confirmMediaUpload(createWorldClient(), LEGACY, MEDIA)).rejects.toMatchObject({
      status: 400,
    });
  });
});

describe('listStoryAttachments', () => {
  it('returns the attachments of the story', async () => {
    let pathname = '';
    const answer = { attachments: [worldAttachmentWithMediaFixture()] };
    server.use(
      http.get(mswPath(worldPaths.storyAttachments), ({ request }) => {
        pathname = new URL(request.url).pathname;
        return HttpResponse.json(answer);
      }),
    );

    const res = await listStoryAttachments(createWorldClient(), LEGACY, STORY);

    expect(pathname).toBe(
      worldPaths.storyAttachments.replace('{legacy_id}', LEGACY).replace('{story_id}', STORY),
    );
    expect(res).toEqual(answer);
  });

  it('throws WorldApiError for an unreadable story', async () => {
    server.use(
      http.get(mswPath(worldPaths.storyAttachments), () => new HttpResponse(null, { status: 404 })),
    );

    await expect(listStoryAttachments(createWorldClient(), LEGACY, STORY)).rejects.toMatchObject({
      status: 404,
    });
  });
});

describe('attachMedia', () => {
  it('puts the role to the attachment path', async () => {
    let body: unknown;
    let pathname = '';
    server.use(
      http.put(mswPath(worldPaths.storyAttachment), async ({ request }) => {
        body = await request.json();
        pathname = new URL(request.url).pathname;
        return HttpResponse.json(worldAttachmentFixture());
      }),
    );

    const res = await attachMedia(createWorldClient(), LEGACY, STORY, MEDIA, {
      role: 'illustration',
    });

    expect(pathname).toBe(
      worldPaths.storyAttachment
        .replace('{legacy_id}', LEGACY)
        .replace('{story_id}', STORY)
        .replace('{media_id}', MEDIA),
    );
    expect(body).toEqual({ role: 'illustration' });
    expect(res).toEqual(worldAttachmentFixture());
  });

  it('throws WorldApiError when the media is not acceptable', async () => {
    server.use(
      http.put(mswPath(worldPaths.storyAttachment), () => new HttpResponse(null, { status: 422 })),
    );

    await expect(
      attachMedia(createWorldClient(), LEGACY, STORY, MEDIA, { role: 'illustration' }),
    ).rejects.toMatchObject({ status: 422 });
  });
});

describe('detachMedia', () => {
  it('deletes the attachment and resolves on 204', async () => {
    let method = '';
    server.use(
      http.delete(mswPath(worldPaths.storyAttachment), ({ request }) => {
        method = request.method;
        return new HttpResponse(null, { status: 204 });
      }),
    );

    await expect(
      detachMedia(createWorldClient(), LEGACY, STORY, MEDIA),
    ).resolves.toBeUndefined();
    expect(method).toBe('DELETE');
  });

  it('throws WorldApiError when there is no such attachment', async () => {
    server.use(
      http.delete(
        mswPath(worldPaths.storyAttachment),
        () => new HttpResponse(null, { status: 404 }),
      ),
    );

    await expect(detachMedia(createWorldClient(), LEGACY, STORY, MEDIA)).rejects.toMatchObject({
      status: 404,
    });
  });
});

describe('the attachments module', () => {
  it('names World paths only as typed client arguments, never a hand-built URL', () => {
    // Every `/api/world` literal must be the first argument of a client call,
    // which the generated `paths` type checks against the contract.
    const mentions = source.match(/'\/api\/world[^']*'/g) ?? [];
    const calls = source.match(/client\.(GET|PUT|POST|DELETE)\(\s*'\/api\/world[^']*'/g) ?? [];
    expect(mentions.length).toBeGreaterThan(0);
    expect(mentions).toHaveLength(calls.length);
    expect(source).not.toMatch(/`[^`\n]*\/api\/world/);
  });
});
