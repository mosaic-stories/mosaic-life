import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createElement } from 'react';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { FakeXhr } from '@/test/fakeXhr';
import {
  mswPath,
  worldMediaFixture,
  worldMediaUploadFixture,
  worldPaths,
} from '@/sdk/world/testing';
import { checkPhoto, useGalleryUpload } from './useGalleryUpload';
import { mediaKeys } from './useMedia';

const LEGACY = 'l1';
const UPLOADS = mswPath(worldPaths.mediaUploads);
const CONFIRM = mswPath(worldPaths.mediaConfirm);

function setup() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
  const wrapper = ({ children }: { children: React.ReactNode }) =>
    createElement(QueryClientProvider, { client: queryClient }, children);
  return { queryClient, invalidate, wrapper };
}

function photo(name: string, type = 'image/jpeg', size = 8): File {
  return new File([new Uint8Array(size)], name, { type });
}

interface Calls {
  creates: { filename: string; gallery: boolean }[];
  confirms: string[];
  /** Which file a transfer URL belongs to. */
  names: Map<string, string>;
}

function mockWorld(): Calls {
  const calls: Calls = { creates: [], confirms: [], names: new Map() };
  let n = 0;
  server.use(
    http.post(UPLOADS, async ({ request }) => {
      const body = (await request.json()) as { filename: string; gallery: boolean };
      const id = `m${(n += 1)}`;
      calls.names.set(`https://uploads.example.test/${id}`, body.filename);
      calls.creates.push({ filename: body.filename, gallery: body.gallery });
      return HttpResponse.json(
        worldMediaUploadFixture({ media_id: id, upload_url: `https://uploads.example.test/${id}` }),
        { status: 201 },
      );
    }),
    http.post(CONFIRM, ({ params }) => {
      calls.confirms.push(String(params.media_id));
      return HttpResponse.json(worldMediaFixture({ id: String(params.media_id), in_gallery: true }));
    }),
  );
  return calls;
}

beforeEach(() => FakeXhr.install());
afterEach(() => FakeXhr.uninstall());

describe('checkPhoto', () => {
  it('accepts jpeg, png, gif and webp up to 10 MB', () => {
    for (const type of ['image/jpeg', 'image/png', 'image/gif', 'image/webp']) {
      expect(checkPhoto(photo('a', type))).toBeNull();
    }
    expect(checkPhoto(photo('big.jpg', 'image/jpeg', 10 * 1024 * 1024))).toBeNull();
  });

  it('refuses a file over 10 MB, another type, and HEIC with its own words', () => {
    expect(checkPhoto(photo('big.jpg', 'image/jpeg', 10 * 1024 * 1024 + 1))).toMatch(/10 MB/);
    expect(checkPhoto(photo('a.pdf', 'application/pdf'))).toMatch(/JPEG, PNG, GIF or WebP/);
    expect(checkPhoto(photo('a.heic', 'image/heic'))).toMatch(/HEIC.*JPEG/);
    // Some desktops send HEIC with no type at all.
    expect(checkPhoto(photo('IMG_1.HEIC', ''))).toMatch(/HEIC.*JPEG/);
  });
});

describe('useGalleryUpload', () => {
  it('uploads twelve files three at a time into the gallery, confirming each and refreshing the gallery list', async () => {
    const calls = mockWorld();
    const held: FakeXhr[] = [];
    FakeXhr.onSend = (xhr) => void held.push(xhr);
    const { wrapper, invalidate } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });

    const files = Array.from({ length: 12 }, (_, i) => photo(`p${i + 1}.jpg`));
    let summary = { taken: 0, skipped: 0 };
    act(() => {
      summary = result.current.addFiles(files);
    });
    expect(summary).toEqual({ taken: 12, skipped: 0 });

    // Exactly three transfers start; the other nine wait.
    await waitFor(() => expect(FakeXhr.inFlight).toHaveLength(3));
    expect(result.current.items.filter((i) => i.status === 'waiting')).toHaveLength(9);
    expect(result.current.isUploading).toBe(true);

    let peak = 0;
    while (result.current.items.some((i) => i.status !== 'done')) {
      peak = Math.max(peak, FakeXhr.inFlight.length);
      const next = FakeXhr.inFlight[0];
      if (next) await act(async () => next.succeed());
      await act(async () => undefined);
    }

    expect(peak).toBe(3);
    expect(held).toHaveLength(12);
    expect(calls.creates).toHaveLength(12);
    expect(calls.creates.every((c) => c.gallery)).toBe(true);
    expect(calls.confirms).toHaveLength(12);
    expect(result.current.items.every((i) => i.status === 'done')).toBe(true);
    expect(result.current.isUploading).toBe(false);
    const listCalls = invalidate.mock.calls.filter(
      ([filter]) => JSON.stringify(filter?.queryKey) === JSON.stringify(mediaKeys.list(LEGACY)),
    );
    expect(listCalls).toHaveLength(12);
  });

  it('shows a file as preparing after the transfer and before the confirm answers', async () => {
    mockWorld();
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.post(CONFIRM, async ({ params }) => {
        await gate;
        return HttpResponse.json(worldMediaFixture({ id: String(params.media_id) }));
      }),
    );
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });

    act(() => void result.current.addFiles([photo('a.jpg')]));
    await waitFor(() => expect(result.current.items[0]?.status).toBe('preparing'));
    release();
    await waitFor(() => expect(result.current.items[0]?.status).toBe('done'));
  });

  it('marks one failure, leaves the rest alone, and retries only that file', async () => {
    const calls = mockWorld();
    let refuse = true;
    FakeXhr.onSend = (xhr) => {
      if (calls.names.get(xhr.url) === 'b.jpg' && refuse) xhr.respond(500, 'Server Error');
      else xhr.succeed();
    };
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });

    await act(async () => void result.current.addFiles([photo('a.jpg'), photo('b.jpg'), photo('c.jpg')]));
    await waitFor(() => expect(result.current.isUploading).toBe(false));

    expect(result.current.items.map((i) => i.status)).toEqual(['done', 'failed', 'done']);
    expect(result.current.items[1]?.error).toBe('The upload did not finish.');
    expect(calls.confirms).toHaveLength(2);

    refuse = false;
    act(() => result.current.retry(result.current.items[1]!.key));
    await waitFor(() => expect(result.current.items[1]?.status).toBe('done'));

    expect(result.current.items.map((i) => i.status)).toEqual(['done', 'done', 'done']);
    // Only the failed file went again.
    expect(calls.creates.map((c) => c.filename)).toEqual(['a.jpg', 'b.jpg', 'c.jpg', 'b.jpg']);
    expect(calls.confirms).toHaveLength(3);
  });

  it('retry does nothing for a file that is not failed', async () => {
    mockWorld();
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });
    await act(async () => void result.current.addFiles([photo('a.jpg')]));
    await waitFor(() => expect(result.current.items[0]?.status).toBe('done'));
    act(() => result.current.retry(result.current.items[0]!.key));
    expect(FakeXhr.instances).toHaveLength(1);
  });

  it('takes 50 of 60 files and reports the 10 left out', async () => {
    const calls = mockWorld();
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });

    let summary = { taken: 0, skipped: 0 };
    await act(async () => {
      summary = result.current.addFiles(Array.from({ length: 60 }, (_, i) => photo(`p${i}.jpg`)));
    });
    expect(summary).toEqual({ taken: 50, skipped: 10 });
    await waitFor(() => expect(result.current.items.every((i) => i.status === 'done')).toBe(true));

    expect(result.current.items).toHaveLength(50);
    expect(calls.creates).toHaveLength(50);
  });

  it('lists a HEIC file as rejected, never sends it, and cannot retry it', async () => {
    const calls = mockWorld();
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });

    await act(async () => {
      result.current.addFiles([photo('IMG_1.heic', 'image/heic'), photo('ok.jpg')]);
    });
    await waitFor(() => expect(result.current.items[1]?.status).toBe('done'));

    expect(result.current.items[0]).toMatchObject({ status: 'rejected' });
    expect(result.current.items[0]?.error).toMatch(/JPEG/);
    expect(calls.creates.map((c) => c.filename)).toEqual(['ok.jpg']);
    act(() => result.current.retry(result.current.items[0]!.key));
    expect(result.current.items[0]?.status).toBe('rejected');
    expect(calls.creates).toHaveLength(1);
  });

  it('fails a file whose connection drops mid-transfer, keeping its progress honest, then retries it', async () => {
    const calls = mockWorld();
    let drop = true;
    FakeXhr.onSend = (xhr) => {
      if (drop) {
        xhr.progress(4, 10);
        xhr.fail();
      } else xhr.succeed();
    };
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });

    await act(async () => void result.current.addFiles([photo('a.jpg', 'image/jpeg', 10)]));
    await waitFor(() => expect(result.current.items[0]?.status).toBe('failed'));

    expect(result.current.items[0]?.error).toBe('The upload did not finish.');
    expect(calls.confirms).toHaveLength(0);

    drop = false;
    act(() => result.current.retry(result.current.items[0]!.key));
    await waitFor(() => expect(result.current.items[0]?.status).toBe('done'));
    expect(calls.confirms).toHaveLength(1);
  });

  it('reports progress while a file is going', async () => {
    mockWorld();
    FakeXhr.onSend = () => undefined;
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });

    act(() => void result.current.addFiles([photo('a.jpg')]));
    await waitFor(() => expect(FakeXhr.inFlight).toHaveLength(1));
    act(() => FakeXhr.inFlight[0]!.progress(3, 4));
    expect(result.current.items[0]).toMatchObject({ status: 'uploading', progress: 0.75 });
  });

  it('removing a running file stops it and drops its row; a waiting file never starts', async () => {
    const calls = mockWorld();
    FakeXhr.onSend = () => undefined;
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });

    act(() => void result.current.addFiles(Array.from({ length: 4 }, (_, i) => photo(`p${i}.jpg`))));
    await waitFor(() => expect(FakeXhr.inFlight).toHaveLength(3));
    const [running, , , waitingItem] = result.current.items;

    act(() => result.current.dismiss(waitingItem!.key));
    act(() => result.current.dismiss(running!.key));

    expect(result.current.items).toHaveLength(2);
    expect(FakeXhr.instances[0]!.aborted).toBe(true);
    // The freed slot is not given to the removed waiting file.
    await act(async () => undefined);
    expect(calls.creates).toHaveLength(3);
    expect(result.current.items.every((i) => i.status !== 'failed')).toBe(true);
  });

  it('asks before the page is left while files are going, and stops asking when they finish', async () => {
    mockWorld();
    FakeXhr.onSend = () => undefined;
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });

    const leave = () => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };

    expect(leave()).toBe(false);
    act(() => void result.current.addFiles([photo('a.jpg')]));
    await waitFor(() => expect(FakeXhr.inFlight).toHaveLength(1));
    expect(leave()).toBe(true);

    await act(async () => FakeXhr.inFlight[0]!.succeed());
    await waitFor(() => expect(result.current.items[0]?.status).toBe('done'));
    expect(leave()).toBe(false);
  });

  it('clearDone forgets finished rows only', async () => {
    const calls = mockWorld();
    FakeXhr.onSend = (xhr) => {
      if (calls.names.get(xhr.url) === 'b.jpg') xhr.respond(500);
      else xhr.succeed();
    };
    const { wrapper } = setup();
    const { result } = renderHook(() => useGalleryUpload(LEGACY), { wrapper });
    await act(async () => void result.current.addFiles([photo('a.jpg'), photo('b.jpg')]));
    await waitFor(() => expect(result.current.isUploading).toBe(false));

    act(() => result.current.clearDone());

    expect(result.current.items.map((i) => i.file.name)).toEqual(['b.jpg']);
  });
});
