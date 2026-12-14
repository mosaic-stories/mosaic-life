// Upload many photos into a legacy's gallery. Each file goes on its own:
// World `createMediaUpload` (gallery: true), a transfer with progress, then
// World `confirmMediaUpload`. Three files run at a time and nothing is
// attached to a story. A file that fails keeps its `File` in memory, so it can
// be tried again or removed without touching the rest.
//
// A file's state moves waiting -> uploading (with progress) -> preparing ->
// done, or ends in `failed` (can be retried) or `rejected` (a client check
// refused it, so it was never sent and cannot be retried).
import { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  confirmMediaUpload,
  createMediaUpload,
  putUploadWithProgress,
  WorldApiError,
} from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { mediaKeys } from './useMedia';

/** Photos taken per selection; the rest are left for the member to choose again. */
export const MAX_PHOTOS_PER_SELECTION = 50;
/** Files transferring at once. */
export const MAX_CONCURRENT_UPLOADS = 3;
const MAX_PHOTO_BYTES = 10 * 1024 * 1024;
const ALLOWED_TYPES = ['image/jpeg', 'image/png', 'image/gif', 'image/webp'];

export type GalleryUploadStatus =
  | 'waiting'
  | 'uploading'
  | 'preparing'
  | 'done'
  | 'failed'
  | 'rejected';

export interface GalleryUpload {
  /** Local id, stable for the life of the hook. */
  key: string;
  file: File;
  status: GalleryUploadStatus;
  /** Fraction sent, 0 to 1. Meaningful while `uploading`. */
  progress: number;
  /** Why the file did not go, in words fit to show. Set for `failed` and `rejected`. */
  error?: string;
}

export interface AddFilesResult {
  /** Files taken (including any refused by a client check, which show as rejected). */
  taken: number;
  /** Files left out because the selection was over the cap. */
  skipped: number;
}

function isHeic(file: File): boolean {
  return /^image\/hei[cf]/i.test(file.type) || /\.hei[cf]$/i.test(file.name);
}

/** A reason to refuse the file before sending it, or null when it is fine. */
export function checkPhoto(file: File): string | null {
  if (isHeic(file)) {
    return 'This is an iPhone HEIC photo, which we cannot use yet. Please choose a JPEG version.';
  }
  if (!ALLOWED_TYPES.includes(file.type)) {
    return 'This kind of file cannot be added. Please use a JPEG, PNG, GIF or WebP photo.';
  }
  if (file.size > MAX_PHOTO_BYTES) {
    return 'This photo is larger than 10 MB. Please choose a smaller one.';
  }
  return null;
}

/** Messages are plain and kind: the member can try again. */
function describeFailure(error: unknown): string {
  if (error instanceof WorldApiError) {
    if (error.status === 400) return 'The photo was not accepted.';
    if (error.status === 403) return 'You do not have permission to add photos here.';
  }
  return 'The upload did not finish.';
}

/** @param onConfirmed Called after each photo is stored. */
export function useGalleryUpload(legacyId: string, onConfirmed?: () => void) {
  const queryClient = useQueryClient();
  const [items, setItems] = useState<GalleryUpload[]>([]);
  const itemsRef = useRef(items);
  itemsRef.current = items;

  const legacyRef = useRef(legacyId);
  legacyRef.current = legacyId;
  const confirmedRef = useRef(onConfirmed);
  confirmedRef.current = onConfirmed;
  const files = useRef(new Map<string, File>());
  const controllers = useRef(new Map<string, AbortController>());
  const waiting = useRef<string[]>([]);
  const running = useRef(0);
  const counter = useRef(0);
  const mounted = useRef(true);

  const patch = useCallback((key: string, change: Partial<GalleryUpload>) => {
    setItems((all) => all.map((item) => (item.key === key ? { ...item, ...change } : item)));
  }, []);

  const runOne = useCallback(
    async (key: string): Promise<void> => {
      const file = files.current.get(key);
      const controller = new AbortController();
      if (!file) return;
      controllers.current.set(key, controller);
      const { signal } = controller;
      const legacy = legacyRef.current;
      patch(key, { status: 'uploading', progress: 0, error: undefined });
      try {
        const target = await createMediaUpload(
          worldClient,
          legacy,
          { filename: file.name, contentType: file.type, sizeBytes: file.size, gallery: true },
          signal,
        );
        await putUploadWithProgress(target, file, {
          signal,
          progress: (fraction) => patch(key, { progress: fraction }),
        });
        patch(key, { status: 'preparing', progress: 1 });
        await confirmMediaUpload(worldClient, legacy, target.media_id, signal);
        patch(key, { status: 'done', progress: 1 });
        void queryClient.invalidateQueries({ queryKey: mediaKeys.list(legacy) });
        confirmedRef.current?.();
      } catch (error) {
        // A removed file (or an unmounted page) aborted this on purpose.
        if (signal.aborted) return;
        patch(key, { status: 'failed', error: describeFailure(error) });
      } finally {
        controllers.current.delete(key);
      }
    },
    [patch, queryClient],
  );

  const pump = useCallback(() => {
    while (mounted.current && running.current < MAX_CONCURRENT_UPLOADS && waiting.current.length > 0) {
      const key = waiting.current.shift();
      if (!key) break;
      running.current += 1;
      void runOne(key).finally(() => {
        running.current -= 1;
        pump();
      });
    }
  }, [runOne]);

  useEffect(() => {
    mounted.current = true;
    const active = controllers.current;
    return () => {
      mounted.current = false;
      waiting.current = [];
      active.forEach((controller) => controller.abort());
    };
  }, []);

  // Leaving the page now would drop files that are still going.
  const busy = items.some(
    (item) => item.status === 'waiting' || item.status === 'uploading' || item.status === 'preparing',
  );
  useEffect(() => {
    if (!busy) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      // Some browsers still need a value here to show their own prompt.
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [busy]);

  /**
   * Take a selection. At most 50 files are taken; files that fail a client
   * check are listed as `rejected` and never sent.
   */
  const addFiles = useCallback(
    (chosen: Iterable<File>): AddFilesResult => {
      const all = Array.from(chosen);
      const taken = all.slice(0, MAX_PHOTOS_PER_SELECTION);
      const added: GalleryUpload[] = taken.map((file) => {
        const key = `gallery-photo-${(counter.current += 1)}`;
        files.current.set(key, file);
        const invalid = checkPhoto(file);
        return invalid
          ? { key, file, status: 'rejected', progress: 0, error: invalid }
          : { key, file, status: 'waiting', progress: 0 };
      });
      if (added.length > 0) {
        setItems((current) => [...current, ...added]);
        waiting.current.push(...added.filter((i) => i.status === 'waiting').map((i) => i.key));
        pump();
      }
      return { taken: taken.length, skipped: all.length - taken.length };
    },
    [pump],
  );

  /** Run one failed file again. Other files are not touched. */
  const retry = useCallback(
    (key: string) => {
      const item = itemsRef.current.find((i) => i.key === key);
      if (!item || item.status !== 'failed' || !files.current.has(key)) return;
      patch(key, { status: 'waiting', progress: 0, error: undefined });
      waiting.current.push(key);
      pump();
    },
    [patch, pump],
  );

  /** Forget one file's row, stopping it first if it is still going. */
  const dismiss = useCallback((key: string) => {
    controllers.current.get(key)?.abort();
    waiting.current = waiting.current.filter((k) => k !== key);
    files.current.delete(key);
    setItems((all) => all.filter((item) => item.key !== key));
  }, []);

  /** Forget the rows that finished. */
  const clearDone = useCallback(() => {
    itemsRef.current
      .filter((item) => item.status === 'done')
      .forEach((item) => files.current.delete(item.key));
    setItems((all) => all.filter((item) => item.status !== 'done'));
  }, []);

  return { items, isUploading: busy, addFiles, retry, dismiss, clearDone };
}
