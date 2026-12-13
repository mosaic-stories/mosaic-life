import {
  abortUpload,
  completeUpload,
  getUploadProgress,
  signUploadParts,
  startMediaUpload,
  WorldApiError,
  type WorldClient,
  type WorldMedia,
} from '@/sdk/world';
import type { components } from '@/sdk/world';
import { stored } from '../storage';

type Consent = components['schemas']['Consent'];
type Part = components['schemas']['PartTag'];
type Resume = { mediaId: string; consent: Consent };
interface Options {
  client: WorldClient;
  legacyId: string;
  userId: string;
  file: File;
  consent: Consent;
  signal: AbortSignal;
  progress: (fraction: number) => void;
}

function wait(signal: AbortSignal, delay?: number) {
  signal.throwIfAborted();
  return new Promise<void>((resolve, reject) => {
    const timer = delay === undefined ? undefined : setTimeout(done, delay);
    function cleanup() {
      clearTimeout(timer);
      signal.removeEventListener('abort', cancel);
      window.removeEventListener('online', done);
    }
    function done() {
      cleanup();
      resolve();
    }
    function cancel() {
      cleanup();
      reject(signal.reason);
    }
    signal.addEventListener('abort', cancel, { once: true });
    if (delay === undefined) window.addEventListener('online', done, { once: true });
  });
}

function put(url: string, blob: Blob, signal: AbortSignal, report: (bytes: number) => void) {
  signal.throwIfAborted();
  return new Promise<string>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    xhr.open('PUT', url);
    xhr.timeout = 180000;
    xhr.upload.onprogress = (event) => report(event.loaded);
    xhr.onload = () => {
      const etag = xhr.getResponseHeader('ETag');
      if (xhr.status >= 200 && xhr.status < 300 && etag) resolve(etag);
      else reject(new Error('Part was not received'));
    };
    xhr.onerror = xhr.ontimeout = () => reject(new Error('Upload interrupted'));
    xhr.onabort = () => reject(signal.reason);
    xhr.onloadend = () => signal.removeEventListener('abort', abort);
    signal.addEventListener('abort', abort, { once: true });
    xhr.send(blob);
  });
}

export async function uploadRecording(options: Options): Promise<WorldMedia> {
  const { client, legacyId, userId, file, consent, progress, signal } = options;
  const key = JSON.stringify(['upload', userId, legacyId, file.name, file.size, file.lastModified]);
  // Private browsing can disable IndexedDB. A backup failure must not
  // prevent the upload or turn a successful completion into an error.
  const remember = (value: Resume | null) => stored(key, value).catch(() => undefined);
  let record = await stored<Resume>(key).catch(() => undefined);
  const group = new AbortController();
  const active = AbortSignal.any([signal, group.signal]);

  async function retry<T>(send: () => Promise<T>): Promise<T> {
    for (let attempt = 0; ;) {
      active.throwIfAborted();
      if (!navigator.onLine) await wait(active);
      try {
        return await send();
      } catch (error) {
        active.throwIfAborted();
        if (!navigator.onLine) continue;
        if (attempt >= 3 || (error instanceof WorldApiError && error.status < 500)) throw error;
        await wait(active, 500 * 2 ** attempt++);
      }
    }
  }

  async function discard(id: string) {
    try {
      await abortUpload(client, legacyId, id);
    } catch (error) {
      if (!(error instanceof WorldApiError && error.status === 404)) throw error;
    }
    await remember(null);
  }

  try {
    if (
      record &&
      (record.consent.version !== consent.version || record.consent.basis !== consent.basis)
    ) {
      await discard(record.mediaId);
      record = undefined;
    }
    let state;
    if (record) {
      const id = record.mediaId;
      try {
        state = await retry(() => getUploadProgress(client, legacyId, id, active));
      } catch (error) {
        if (!(error instanceof WorldApiError && error.status === 404)) throw error;
        await remember(null);
      }
    }
    if (!state) {
      active.throwIfAborted();
      if (!navigator.onLine) await wait(active);
      const start = await startMediaUpload(client, legacyId, {
        filename: file.name,
        sizeBytes: file.size,
        contentType: file.type,
        consent,
      });
      if (!('mode' in start)) throw new Error('Multipart upload unavailable');
      record = { mediaId: start.media_id, consent };
      await remember(record);
      state = { ...start, received: [] };
    }
    if (!record) throw new Error('Missing upload');
    const { mediaId } = record;
    const { part_size: size, part_count: count } = state;
    const tags = new Map<number, Part>();
    const sent = new Map<number, number>();
    const report = (number: number, bytes: number) => {
      sent.set(number, bytes);
      progress([...sent.values()].reduce((total, n) => total + n, 0) / file.size);
    };
    for (const part of state.received) {
      if (part.size !== Math.min(size, file.size - (part.number - 1) * size)) continue;
      tags.set(part.number, { number: part.number, etag: part.etag });
      report(part.number, part.size);
    }
    let next = 1;
    const worker = async () => {
      while (next <= count) {
        const number = next++;
        if (tags.has(number)) continue;
        const blob = file.slice((number - 1) * size, number * size);
        const etag = await retry(async () => {
          const { parts } = await signUploadParts(
            client,
            legacyId,
            mediaId,
            { part_numbers: [number] },
            active,
          );
          return put(parts[0].url, blob, active, (bytes) => report(number, bytes));
        });
        report(number, blob.size);
        tags.set(number, { number, etag });
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    const parts = [...tags.values()].sort((a, b) => a.number - b.number);
    if (!navigator.onLine) await wait(active);
    active.throwIfAborted();
    const result = await completeUpload(client, legacyId, mediaId, { parts }, active);
    await remember(null);
    return result;
  } catch (error) {
    group.abort();
    if (signal.aborted && record) await discard(record.mediaId);
    throw error;
  }
}
