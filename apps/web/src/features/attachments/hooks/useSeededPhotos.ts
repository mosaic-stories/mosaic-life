// Photos shown on a new story before its first input (a photo question's own
// photo). They belong to someone's gallery already, so nothing is uploaded: each
// is only attached, as an illustration, once the draft exists. Until then they
// are tiles marked "Not attached yet" that the member may remove, and nothing is
// written. A photo whose attach fails stays as a failed row that can be retried
// or skipped, and the draft and its text are untouched.
import { useCallback, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { attachMedia } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { invalidateAttachments } from './useStoryAttachments';

export type SeededStatus = 'pending' | 'attaching' | 'failed';

export interface SeededPhoto {
  mediaId: string;
  status: SeededStatus;
}

export function useSeededPhotos(legacyId: string, initialMediaIds: readonly string[] = []) {
  const queryClient = useQueryClient();
  const [items, setItems] = useState<SeededPhoto[]>(() =>
    [...new Set(initialMediaIds)].map((mediaId) => ({ mediaId, status: 'pending' as const })),
  );
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const legacyRef = useRef(legacyId);
  legacyRef.current = legacyId;
  // The draft the photos attach to, once there is one: a retry needs it.
  const storyIdRef = useRef<string | null>(null);

  const set = useCallback((next: SeededPhoto[]) => {
    itemsRef.current = next;
    setItems(next);
  }, []);

  const patch = useCallback(
    (mediaId: string, status: SeededStatus) => {
      set(itemsRef.current.map((item) => (item.mediaId === mediaId ? { ...item, status } : item)));
    },
    [set],
  );

  const attachOne = useCallback(
    async (storyId: string, mediaId: string): Promise<void> => {
      patch(mediaId, 'attaching');
      const legacy = legacyRef.current;
      try {
        await attachMedia(worldClient, legacy, storyId, mediaId, { role: 'illustration' });
      } catch (error) {
        console.warn('Could not attach the photo:', error);
        patch(mediaId, 'failed');
        return;
      }
      // Keep the tile until the refreshed list can show the photo.
      await invalidateAttachments(queryClient, legacy, storyId).catch(() => undefined);
      set(itemsRef.current.filter((item) => item.mediaId !== mediaId));
    },
    [patch, queryClient, set],
  );

  /** True while a photo is waiting for a draft to attach to. */
  const hasPending = useCallback(
    () => itemsRef.current.some((item) => item.status === 'pending'),
    [],
  );

  /**
   * Attach every photo still waiting, one after another. Never throws: a photo
   * that fails is marked `failed` and the rest still go.
   */
  const attachAll = useCallback(
    async (storyId: string): Promise<void> => {
      storyIdRef.current = storyId;
      const waiting = itemsRef.current.filter((item) => item.status === 'pending');
      for (const item of waiting) {
        // A photo removed while an earlier one was attaching is not attached.
        if (!itemsRef.current.some((i) => i.mediaId === item.mediaId)) continue;
        await attachOne(storyId, item.mediaId);
      }
    },
    [attachOne],
  );

  /** Try one failed photo again. */
  const retry = useCallback(
    async (mediaId: string): Promise<void> => {
      const storyId = storyIdRef.current;
      const item = itemsRef.current.find((i) => i.mediaId === mediaId);
      if (!storyId || item?.status !== 'failed') return;
      await attachOne(storyId, mediaId);
    },
    [attachOne],
  );

  /** Take a photo off the list (before the draft, or a failed one given up on). */
  const remove = useCallback(
    (mediaId: string) => {
      set(itemsRef.current.filter((item) => item.mediaId !== mediaId));
    },
    [set],
  );

  return {
    items,
    /** Not yet on the story: waiting for the draft, going on, or failed. */
    unsettled: items.length > 0,
    hasPending,
    attachAll,
    retry,
    remove,
  };
}

export type SeededPhotos = ReturnType<typeof useSeededPhotos>;
