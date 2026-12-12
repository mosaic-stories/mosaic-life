import { http, HttpResponse } from 'msw';
import { mswPath, worldPaths } from '@/sdk/world/testing';
import { server } from '@/test/mocks/server';
import { createWorldClient } from '@/sdk/world';
import { uploadRecording } from '.';

let storageBlocked = false;
const records = new Map<string, unknown>();
vi.mock('../storage', () => ({
  stored: async (key: string, value?: unknown) => {
    if (storageBlocked) throw new Error('Storage blocked');
    if (value === undefined) return records.get(key);
    if (value === null) records.delete(key);
    else records.set(key, value);
  },
}));

const root = mswPath(worldPaths.mediaUploads).replace(/\/uploads$/, '');
let requests: string[];
let controller: AbortController;
let cancelled: boolean;
let onSend: () => boolean;

class FakeRequest {
  upload = { onprogress: (_event: { loaded: number }) => {} };
  status = 200;
  onload = () => {};
  onerror = () => {};
  onabort = () => {};
  onloadend = () => {};
  url = '';
  open(_method: string, url: string) {
    this.url = url;
  }
  getResponseHeader() {
    return this.url;
  }
  abort() {
    this.onabort();
    this.onloadend();
  }
  send(blob: Blob) {
    requests.push(this.url);
    this.upload.onprogress({ loaded: blob.size });
    if (onSend()) this.onload();
    else this.onerror();
    this.onloadend();
  }
}

const consent = { version: 1, basis: 'knows' as const };
const progress = vi.fn();
const upload = () =>
  uploadRecording({
    client: createWorldClient(),
    legacyId: 'test',
    userId: 'me',
    file: new File(['abcdef'], 'hello.mp3', { type: 'audio/mpeg', lastModified: 1 }),
    consent,
    signal: controller.signal,
    progress,
  });

beforeEach(() => {
  vi.stubGlobal('XMLHttpRequest', FakeRequest);
  requests = [];
  controller = new AbortController();
  cancelled = false;
  onSend = () => true;
  storageBlocked = false;
  records.clear();
  progress.mockClear();
  server.use(
    http.post(root + '/uploads', () =>
      HttpResponse.json({ mode: 'parts', media_id: 'id', part_size: 3, part_count: 2 }),
    ),
    http.get(root + '/id/upload', () =>
      HttpResponse.json({
        part_size: 3,
        part_count: 2,
        received: [{ number: 1, size: 3, etag: 'one' }],
      }),
    ),
    http.post(root + '/id/upload/parts', async ({ request }) => {
      const body = (await request.json()) as { part_numbers: number[] };
      return HttpResponse.json({ parts: [{ url: String(body.part_numbers[0]) }] });
    }),
    http.post(root + '/id/upload/complete', () => HttpResponse.json({ id: 'id' })),
    http.delete(root + '/id/upload', () => {
      cancelled = true;
      return new HttpResponse(null, { status: 204 });
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('reports byte progress and retries a failed part', async () => {
  onSend = () => requests.length > 1;
  expect(await upload()).toEqual({ id: 'id' });
  expect(requests).toHaveLength(3);
  expect(progress).toHaveBeenCalledWith(0.5);
  expect(progress).toHaveBeenLastCalledWith(1);
  expect(records.size).toBe(0);
});

it('resumes a saved upload using only missing parts', async () => {
  records.set(JSON.stringify(['upload', 'me', 'test', 'hello.mp3', 6, 1]), {
    mediaId: 'id',
    consent,
  });
  await upload();
  expect(requests).toEqual(['2']);
});

it('waits for the browser to regain its connection', async () => {
  const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
  const pending = upload();
  await new Promise((resolve) => setTimeout(resolve, 10));
  expect(requests).toEqual([]);
  online.mockReturnValue(true);
  window.dispatchEvent(new Event('online'));
  await pending;
  expect(requests).toHaveLength(2);
});

it('aborts the server upload and clears state on cancel', async () => {
  onSend = () => {
    controller.abort();
    return false;
  };
  await expect(upload()).rejects.toBeDefined();
  expect(cancelled).toBe(true);
  expect(records.size).toBe(0);
});

it('uploads without a resume record when device storage is blocked', async () => {
  storageBlocked = true;
  expect(await upload()).toEqual({ id: 'id' });
  expect(requests).toHaveLength(2);
});
