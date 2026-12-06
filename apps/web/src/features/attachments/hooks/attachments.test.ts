import { describe, it, expect } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement } from 'react';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import {
  mswPath,
  worldAttachmentFixture,
  worldAttachmentWithMediaFixture,
  worldMediaFixture,
  worldMediaUploadFixture,
  worldPaths,
} from '@/sdk/world/testing';
import { useAddPhotos } from './useAddPhotos';
import { useDetach } from './useDetach';
import { attachmentKeys, useStoryAttachments } from './useStoryAttachments';
import { audienceKeys } from './useStoryAudience';

const LEGACY = 'l1';
const STORY = 's1';
const UPLOADS = mswPath(worldPaths.mediaUploads);
const CONFIRM = mswPath(worldPaths.mediaConfirm);
const ATTACHMENTS = mswPath(worldPaths.storyAttachments);
const ATTACHMENT = mswPath(worldPaths.storyAttachment);
const STORAGE = 'https://uploads.example.test/*';

function setup() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: React.ReactNode }) =>
    createElement(QueryClientProvider, { client: queryClient }, children);
  return { queryClient, wrapper };
}

function photo(name: string, type = 'image/jpeg', size = 8): File {
  return new File([new Uint8Array(size)], name, { type });
}

interface Calls {
  order: string[];
  attached: string[];
  roles: unknown[];
}

/** Mock the whole happy path; `failOn` names a file whose PUT is refused. */
function mockWrites(options: { failPutFor?: () => string | null } = {}): Calls {
  const calls: Calls = { order: [], attached: [], roles: [] };
  const names = new Map<string, string>();
  let n = 0;
  server.use(
    http.post(UPLOADS, async ({ request }) => {
      const body = (await request.json()) as { filename: string; gallery: boolean };
      const id = `m${(n += 1)}`;
      names.set(id, body.filename);
      calls.order.push(`create:${body.filename}:${body.gallery}`);
      return HttpResponse.json(
        worldMediaUploadFixture({
          media_id: id,
          upload_url: `https://uploads.example.test/${id}`,
        }),
        { status: 201 },
      );
    }),
    http.put(STORAGE, ({ request }) => {
      const id = new URL(request.url).pathname.slice(1);
      calls.order.push(`put:${names.get(id)}`);
      if (options.failPutFor?.() === names.get(id)) return new HttpResponse(null, { status: 500 });
      return new HttpResponse(null, { status: 200 });
    }),
    http.post(CONFIRM, ({ params }) => {
      calls.order.push(`confirm:${names.get(String(params.media_id))}`);
      return HttpResponse.json(worldMediaFixture({ id: String(params.media_id) }));
    }),
    http.put(ATTACHMENT, async ({ request, params }) => {
      calls.order.push(`attach:${names.get(String(params.media_id))}`);
      calls.attached.push(String(params.media_id));
      calls.roles.push(await request.json());
      return HttpResponse.json(worldAttachmentFixture({ media_id: String(params.media_id) }));
    }),
  );
  return calls;
}

describe('attachmentKeys', () => {
  it('sits under its own root, per story', () => {
    expect(attachmentKeys.story('l1', 's1')).toEqual(['world-attachments', 'l1', 's1']);
  });

  it('keeps one story opened through two legacies apart', () => {
    expect(attachmentKeys.story('l1', 's1')).not.toEqual(attachmentKeys.story('l2', 's1'));
    expect(audienceKeys.preview('l1', 's1', {})).not.toEqual(audienceKeys.preview('l2', 's1', {}));
  });
});

describe('useStoryAttachments', () => {
  it('reads the story attachments', async () => {
    server.use(
      http.get(ATTACHMENTS, () =>
        HttpResponse.json({ attachments: [worldAttachmentWithMediaFixture()] }),
      ),
    );
    const { wrapper, queryClient } = setup();
    const { result } = renderHook(() => useStoryAttachments(LEGACY, STORY), { wrapper });
    await waitFor(() => expect(result.current.data?.attachments).toHaveLength(1));
    expect(queryClient.getQueryData(['world-attachments', LEGACY, STORY])).toBeDefined();
  });

  it('makes no request without a story', async () => {
    let asked = 0;
    server.use(http.get(ATTACHMENTS, () => (asked++, HttpResponse.json({ attachments: [] }))));
    const { wrapper } = setup();
    renderHook(() => useStoryAttachments(LEGACY, undefined), { wrapper });
    await new Promise((r) => setTimeout(r, 20));
    expect(asked).toBe(0);
  });
});

describe('useAddPhotos', () => {
  it('uploads, confirms and attaches each file in turn as an illustration, not to the gallery', async () => {
    const calls = mockWrites();
    const { wrapper } = setup();
    const { result } = renderHook(() => useAddPhotos(LEGACY, STORY), { wrapper });

    await act(() => result.current.addFiles([photo('a.jpg'), photo('b.png', 'image/png')]));

    expect(calls.order).toEqual([
      'create:a.jpg:false',
      'put:a.jpg',
      'confirm:a.jpg',
      'attach:a.jpg',
      'create:b.png:false',
      'put:b.png',
      'confirm:b.png',
      'attach:b.png',
    ]);
    expect(calls.roles).toEqual([{ role: 'illustration' }, { role: 'illustration' }]);
    expect(result.current.items.map((i) => i.status)).toEqual(['done', 'done']);
    expect(result.current.isUploading).toBe(false);
  });

  it('shows each file as uploading until it is done, and refreshes the list', async () => {
    mockWrites();
    let listed = 0;
    server.use(
      http.get(ATTACHMENTS, () => (listed++, HttpResponse.json({ attachments: [] }))),
    );
    const { wrapper } = setup();
    const list = renderHook(() => useStoryAttachments(LEGACY, STORY), { wrapper });
    await waitFor(() => expect(listed).toBe(1));
    const { result } = renderHook(() => useAddPhotos(LEGACY, STORY), { wrapper });

    let done: Promise<void> = Promise.resolve();
    act(() => {
      done = result.current.addFiles([photo('a.jpg')]);
    });
    expect(result.current.items.map((i) => i.status)).toEqual(['uploading']);
    expect(result.current.isUploading).toBe(true);
    await act(() => done);

    expect(result.current.items.map((i) => i.status)).toEqual(['done']);
    await waitFor(() => expect(listed).toBe(2));
    expect(list.result.current.isSuccess).toBe(true);
  });

  it('marks a failed file and still uploads the others', async () => {
    const calls = mockWrites({ failPutFor: () => 'b.jpg' });
    const { wrapper } = setup();
    const { result } = renderHook(() => useAddPhotos(LEGACY, STORY), { wrapper });

    await act(() => result.current.addFiles([photo('a.jpg'), photo('b.jpg'), photo('c.jpg')]));

    expect(result.current.items.map((i) => i.status)).toEqual(['done', 'failed', 'done']);
    expect(result.current.items[1]?.error).toBeTruthy();
    expect(calls.order).not.toContain('confirm:b.jpg');
    expect(calls.order).toContain('attach:c.jpg');
  });

  it('retries one failed file without touching the others', async () => {
    let fail: string | null = 'b.jpg';
    const calls = mockWrites({ failPutFor: () => fail });
    const { wrapper } = setup();
    const { result } = renderHook(() => useAddPhotos(LEGACY, STORY), { wrapper });
    await act(() => result.current.addFiles([photo('a.jpg'), photo('b.jpg')]));
    expect(result.current.items.map((i) => i.status)).toEqual(['done', 'failed']);
    const before = calls.order.length;

    fail = null;
    await act(() => result.current.retry(result.current.items[1]!.key));

    expect(result.current.items.map((i) => i.status)).toEqual(['done', 'done']);
    expect(calls.order.slice(before)).toEqual([
      'create:b.jpg:false',
      'put:b.jpg',
      'confirm:b.jpg',
      'attach:b.jpg',
    ]);
  });

  it('retries only the attach when the file was already confirmed', async () => {
    const calls = mockWrites();
    let failAttach = true;
    server.use(
      http.put(ATTACHMENT, ({ params }) => {
        if (failAttach) return new HttpResponse(null, { status: 500 });
        calls.order.push(`attach:${String(params.media_id)}`);
        return HttpResponse.json(worldAttachmentFixture());
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useAddPhotos(LEGACY, STORY), { wrapper });
    await act(() => result.current.addFiles([photo('a.jpg')]));
    expect(result.current.items[0]?.status).toBe('failed');

    failAttach = false;
    await act(() => result.current.retry(result.current.items[0]!.key));

    expect(result.current.items[0]?.status).toBe('done');
    expect(calls.order.filter((c) => c.startsWith('create:'))).toHaveLength(1);
    expect(calls.order.at(-1)).toBe('attach:m1');
  });

  it('refuses a file validateFile rejects without any request', async () => {
    const calls = mockWrites();
    const { wrapper } = setup();
    const { result } = renderHook(() => useAddPhotos(LEGACY, STORY), { wrapper });

    await act(() =>
      result.current.addFiles([photo('notes.txt', 'text/plain'), photo('ok.jpg')]),
    );

    expect(result.current.items.map((i) => i.status)).toEqual(['failed', 'done']);
    expect(result.current.items[0]?.error).toMatch(/not allowed/);
    expect(calls.order.some((c) => c.includes('notes.txt'))).toBe(false);
  });

  it('creates the draft once, first, when given a function', async () => {
    const calls = mockWrites();
    let ensured = 0;
    const ensure = async () => {
      ensured += 1;
      calls.order.push('ensure');
      return 'new-story';
    };
    const { wrapper } = setup();
    const { result } = renderHook(() => useAddPhotos(LEGACY, ensure), { wrapper });

    await act(() => result.current.addFiles([photo('a.jpg'), photo('b.jpg')]));

    expect(ensured).toBe(1);
    expect(calls.order[0]).toBe('ensure');
    expect(result.current.items.map((i) => i.status)).toEqual(['done', 'done']);
  });

  it('does not create a draft for a file that fails validation', async () => {
    mockWrites();
    let ensured = 0;
    const ensure = async () => {
      ensured += 1;
      return 'new-story';
    };
    const { wrapper } = setup();
    const { result } = renderHook(() => useAddPhotos(LEGACY, ensure), { wrapper });

    await act(() => result.current.addFiles([photo('notes.txt', 'text/plain')]));

    expect(ensured).toBe(0);
    expect(result.current.items[0]?.status).toBe('failed');
  });

  it('fails the file, and tries creating again next time, when the draft cannot be created', async () => {
    const calls = mockWrites();
    let attempts = 0;
    const ensure = async () => {
      attempts += 1;
      if (attempts === 1) throw new Error('offline');
      return 'new-story';
    };
    const { wrapper } = setup();
    const { result } = renderHook(() => useAddPhotos(LEGACY, ensure), { wrapper });

    await act(() => result.current.addFiles([photo('a.jpg')]));
    expect(result.current.items[0]?.status).toBe('failed');
    expect(calls.order).toEqual([]);

    await act(() => result.current.retry(result.current.items[0]!.key));
    expect(result.current.items[0]?.status).toBe('done');
    expect(attempts).toBe(2);
  });

  it('dismisses and clears rows', async () => {
    mockWrites({ failPutFor: () => 'b.jpg' });
    const { wrapper } = setup();
    const { result } = renderHook(() => useAddPhotos(LEGACY, STORY), { wrapper });
    await act(() => result.current.addFiles([photo('a.jpg'), photo('b.jpg')]));

    act(() => result.current.clearDone());
    expect(result.current.items.map((i) => i.file.name)).toEqual(['b.jpg']);
    act(() => result.current.dismiss(result.current.items[0]!.key));
    expect(result.current.items).toEqual([]);
  });
});

describe('useDetach', () => {
  const MEDIA = '33333333-3333-4333-8333-333333333333';

  it('removes the photo at once, deletes the attachment and asks again', async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((r) => (release = r));
    let deleted = '';
    let attachments = [worldAttachmentWithMediaFixture()];
    server.use(
      http.get(ATTACHMENTS, () => HttpResponse.json({ attachments })),
      http.delete(ATTACHMENT, async ({ params }) => {
        deleted = String(params.media_id);
        await gate;
        attachments = [];
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const { wrapper } = setup();
    const list = renderHook(() => useStoryAttachments(LEGACY, STORY), { wrapper });
    await waitFor(() => expect(list.result.current.data?.attachments).toHaveLength(1));
    const detach = renderHook(() => useDetach(LEGACY, STORY), { wrapper });

    act(() => detach.result.current.mutate(MEDIA));
    await waitFor(() => expect(list.result.current.data?.attachments).toHaveLength(0));
    expect(detach.result.current.isSuccess).toBe(false);

    release();
    await waitFor(() => expect(detach.result.current.isSuccess).toBe(true));
    expect(deleted).toBe(MEDIA);
  });

  it('puts the photo back when the write fails', async () => {
    server.use(
      http.get(ATTACHMENTS, () =>
        HttpResponse.json({ attachments: [worldAttachmentWithMediaFixture()] }),
      ),
      http.delete(ATTACHMENT, () => new HttpResponse(null, { status: 500 })),
    );
    const { wrapper } = setup();
    const list = renderHook(() => useStoryAttachments(LEGACY, STORY), { wrapper });
    await waitFor(() => expect(list.result.current.data?.attachments).toHaveLength(1));
    const detach = renderHook(() => useDetach(LEGACY, STORY), { wrapper });

    act(() => detach.result.current.mutate(MEDIA));
    await waitFor(() => expect(detach.result.current.isError).toBe(true));

    await waitFor(() => expect(list.result.current.data?.attachments).toHaveLength(1));
  });
});
