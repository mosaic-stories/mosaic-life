// Add photos to a story: for each chosen file, start an upload, PUT the file,
// confirm it and attach it as an illustration. Files go one at a time, in the
// order chosen. A file that fails is marked `failed` and nothing else is
// affected: later files still go, and no story text is touched. `retry` runs
// one failed file again.
import { useCallback, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  attachMedia,
  confirmMediaUpload,
  createMediaUpload,
  putUpload,
  WorldApiError,
} from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { validateFile } from '@/features/media';
import { invalidateAttachments } from './useStoryAttachments';

export type PhotoStatus = 'uploading' | 'failed' | 'done';

export interface PhotoUpload {
  /** Local id, stable for the life of the hook. */
  key: string;
  file: File;
  status: PhotoStatus;
  /** Why the file failed, in words fit to show. Only set when `failed`. */
  error?: string;
}

/** Creates the draft story (the page's create path) and returns its id. */
export type EnsureStory = () => Promise<string>;

/** Messages are plain: the page shows its own warm line and may add this one. */
function describeFailure(error: unknown): string {
  if (error instanceof WorldApiError) {
    if (error.status === 400) return 'The file was not accepted.';
    if (error.status === 403) return 'You do not have permission to add photos here.';
  }
  return 'The upload did not finish.';
}

/**
 * @param story The story's id, or (for a story that does not exist yet) a
 * function that creates the draft and returns its id. The function runs at most
 * once at a time and only when a file is ready to upload; its result is kept.
 */
export function useAddPhotos(legacyId: string, story: string | EnsureStory) {
  const queryClient = useQueryClient();
  const [items, setItems] = useState<PhotoUpload[]>([]);
  const itemsRef = useRef(items);
  itemsRef.current = items;

  // Latest inputs, so a long-running batch never uses a stale story or function.
  const storyRef = useRef(story);
  storyRef.current = story;
  const legacyRef = useRef(legacyId);
  legacyRef.current = legacyId;
  const files = useRef(new Map<string, File>());
  // Media already confirmed for a key whose attach then failed: retry attaches
  // it instead of uploading the file again.
  const confirmed = useRef(new Map<string, string>());
  const created = useRef<Promise<string> | null>(null);
  const counter = useRef(0);
  // Every file waits for the one before it.
  const tail = useRef<Promise<void>>(Promise.resolve());

  const patch = useCallback((key: string, change: Partial<PhotoUpload>) => {
    setItems((all) => all.map((item) => (item.key === key ? { ...item, ...change } : item)));
  }, []);

  const resolveStory = useCallback((): Promise<string> => {
    const current = storyRef.current;
    if (typeof current === 'string') return Promise.resolve(current);
    if (!created.current) {
      const pending = current().catch((error: unknown) => {
        // Let the next file try again.
        created.current = null;
        throw error;
      });
      created.current = pending;
    }
    return created.current;
  }, []);

  const upload = useCallback(
    async (key: string, file: File): Promise<void> => {
      patch(key, { status: 'uploading' });
      try {
        const invalid = validateFile(file);
        if (invalid) {
          patch(key, { status: 'failed', error: invalid });
          return;
        }
        const storyId = await resolveStory();
        const legacy = legacyRef.current;
        let mediaId = confirmed.current.get(key);
        if (!mediaId) {
          const target = await createMediaUpload(worldClient, legacy, {
            filename: file.name,
            contentType: file.type,
            sizeBytes: file.size,
          });
          await putUpload(target, file);
          const media = await confirmMediaUpload(worldClient, legacy, target.media_id);
          mediaId = media.id;
          confirmed.current.set(key, mediaId);
        }
        await attachMedia(worldClient, legacy, storyId, mediaId, { role: 'illustration' });
        patch(key, { status: 'done' });
        await invalidateAttachments(queryClient, legacy, storyId);
      } catch (error) {
        patch(key, { status: 'failed', error: describeFailure(error) });
      }
    },
    [patch, queryClient, resolveStory],
  );

  const enqueue = useCallback(
    (key: string, file: File): Promise<void> => {
      const run = tail.current.then(() => upload(key, file));
      tail.current = run;
      return run;
    },
    [upload],
  );

  /** Upload the chosen files, one after another. Resolves when all have settled. */
  const addFiles = useCallback(
    (chosen: Iterable<File>): Promise<void> => {
      const added: PhotoUpload[] = [];
      for (const file of chosen) {
        const key = `photo-${(counter.current += 1)}`;
        files.current.set(key, file);
        added.push({ key, file, status: 'uploading' });
      }
      if (added.length === 0) return Promise.resolve();
      setItems((all) => [...all, ...added]);
      return Promise.all(added.map((item) => enqueue(item.key, item.file))).then(() => undefined);
    },
    [enqueue],
  );

  /** Run one failed file again. Other files are not touched. */
  const retry = useCallback(
    (key: string): Promise<void> => {
      const file = files.current.get(key);
      const item = itemsRef.current.find((i) => i.key === key);
      if (!file || item?.status !== 'failed') return Promise.resolve();
      patch(key, { status: 'uploading' });
      return enqueue(key, file);
    },
    [enqueue, patch],
  );

  /** Forget one file's row (a failed file the member gives up on, or a done one). */
  const dismiss = useCallback((key: string) => {
    files.current.delete(key);
    confirmed.current.delete(key);
    setItems((all) => all.filter((item) => item.key !== key));
  }, []);

  /** Forget the rows that finished. */
  const clearDone = useCallback(() => {
    itemsRef.current
      .filter((item) => item.status === 'done')
      .forEach((item) => {
        files.current.delete(item.key);
        confirmed.current.delete(item.key);
      });
    setItems((all) => all.filter((item) => item.status !== 'done'));
  }, []);

  return {
    items,
    isUploading: items.some((item) => item.status === 'uploading'),
    addFiles,
    retry,
    dismiss,
    clearDone,
  };
}
