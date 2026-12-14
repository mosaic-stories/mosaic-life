import { FakeXhr } from '@/test/fakeXhr';
import { putUploadWithProgress, WorldApiError } from './index';
import { worldMediaUploadFixture } from './testing';

describe('putUploadWithProgress', () => {
  beforeEach(() => FakeXhr.install());
  afterEach(() => FakeXhr.uninstall());

  it('PUTs the file with the given headers and no credentials, reporting progress, and needs no ETag', async () => {
    const upload = worldMediaUploadFixture({
      upload_headers: { 'Content-Type': 'image/png', 'x-amz-meta': 'a' },
    });
    const file = new File(['abc'], 'a.png', { type: 'image/png' });
    const seen: number[] = [];
    FakeXhr.onSend = (xhr) => {
      xhr.progress(1, 4);
      xhr.progress(2, 4);
      xhr.succeed();
    };

    await putUploadWithProgress(upload, file, { progress: (f) => seen.push(f) });

    const xhr = FakeXhr.instances[0]!;
    expect(xhr.method).toBe('PUT');
    expect(xhr.url).toBe(upload.upload_url);
    expect(xhr.headers).toEqual(upload.upload_headers);
    expect(xhr.withCredentials).toBe(false);
    expect(xhr.body).toBe(file);
    expect(seen).toEqual([0.25, 0.5, 1]);
  });

  it('throws WorldApiError carrying the storage status', async () => {
    FakeXhr.onSend = (xhr) => xhr.respond(403, 'Forbidden');

    const error = await putUploadWithProgress(worldMediaUploadFixture(), new Blob(['x'])).catch(
      (e: unknown) => e,
    );

    expect(error).toBeInstanceOf(WorldApiError);
    expect((error as WorldApiError).status).toBe(403);
  });

  it('rejects with a plain error when the connection drops', async () => {
    FakeXhr.onSend = (xhr) => xhr.fail();

    await expect(
      putUploadWithProgress(worldMediaUploadFixture(), new Blob(['x'])),
    ).rejects.toThrow('Upload interrupted');
  });

  it('stops the transfer when the signal aborts, and never starts if it already has', async () => {
    FakeXhr.onSend = () => undefined;
    const controller = new AbortController();
    const pending = putUploadWithProgress(worldMediaUploadFixture(), new Blob(['x']), {
      signal: controller.signal,
    });
    controller.abort(new Error('stopped'));
    await expect(pending).rejects.toThrow('stopped');
    expect(FakeXhr.instances[0]!.aborted).toBe(true);

    await expect(
      putUploadWithProgress(worldMediaUploadFixture(), new Blob(['x']), {
        signal: controller.signal,
      }),
    ).rejects.toThrow('stopped');
    expect(FakeXhr.instances).toHaveLength(1);
  });
});
