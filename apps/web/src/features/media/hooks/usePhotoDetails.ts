// One photo through the World API: its details (the uploader also sees whether
// it is still being prepared and the suggestions read from the file), its
// description, and the actions on both. The gallery list stays on /api/media;
// these hooks add only what that list does not carry.
import { useEffect, useRef } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  getMedia,
  removeMediaDescription,
  requestMediaDescription,
  retryMediaPreparation,
  updateMediaDetails,
  type WorldMediaDetail,
  type WorldMediaDetailsUpdate,
} from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { derivedTextKeys, useDerivedTexts } from '@/features/capture/hooks/useDerivedTexts';
import { MEDIA_PREPARING_POLL_MS, MEDIA_POLL_WINDOW_MS, mediaKeys } from './useMedia';

export const photoDetailKeys = {
  detail: (legacyId: string, mediaId: string) =>
    [...mediaKeys.all, 'detail', legacyId, mediaId] as const,
};

/**
 * Read one photo as the caller may see it. While the photo is being prepared,
 * or its description is queued, the query refreshes every few seconds for at
 * most `MEDIA_POLL_WINDOW_MS` per photo, so a failure or a wait that never
 * ends cannot poll forever. When preparation finishes the gallery list is
 * refreshed too, since it may have stopped polling by then.
 */
export function useMediaDetail(legacyId: string, mediaId: string, enabled: boolean) {
  const queryClient = useQueryClient();
  const pollStart = useRef<{ mediaId: string; at: number } | null>(null);
  const wasPreparing = useRef(false);

  const query = useQuery<WorldMediaDetail>({
    queryKey: photoDetailKeys.detail(legacyId, mediaId),
    queryFn: ({ signal }) => getMedia(worldClient, legacyId, mediaId, signal),
    enabled: enabled && legacyId.length > 0,
    retry: false,
    refetchInterval: (q) => {
      const d = q.state.data;
      if (!d || !(d.preparing || d.description_status === 'queued')) {
        pollStart.current = null;
        return false;
      }
      if (pollStart.current?.mediaId !== mediaId) {
        pollStart.current = { mediaId, at: Date.now() };
      }
      return Date.now() - pollStart.current.at >= MEDIA_POLL_WINDOW_MS
        ? false
        : MEDIA_PREPARING_POLL_MS;
    },
    refetchIntervalInBackground: false,
  });

  const preparing = query.data?.preparing ?? false;
  useEffect(() => {
    if (wasPreparing.current && !preparing) {
      void queryClient.invalidateQueries({ queryKey: mediaKeys.lists() });
    }
    wasPreparing.current = preparing;
  }, [preparing, queryClient]);

  return query;
}

/**
 * The photo's description text, or null while there is none to show. Read only
 * once the detail says it is ready, so a photo with no description costs no
 * request.
 */
export function useMediaDescription(legacyId: string, mediaId: string, ready: boolean) {
  const query = useDerivedTexts(legacyId, mediaId, { enabled: ready && legacyId.length > 0 });
  const text = ready
    ? ([...(query.data ?? [])].reverse().find((t) => t.kind === 'description')?.text ?? null)
    : null;
  return { text, isLoading: query.isLoading };
}

/** The writes a photo's panel makes, each refreshing what it changed. */
export function usePhotoActions(legacyId: string, mediaId: string) {
  const queryClient = useQueryClient();
  const detailKey = photoDetailKeys.detail(legacyId, mediaId);
  const refreshList = () => queryClient.invalidateQueries({ queryKey: mediaKeys.lists() });

  const updateDetails = useMutation({
    mutationFn: (body: WorldMediaDetailsUpdate) =>
      updateMediaDetails(worldClient, legacyId, mediaId, body),
    onSuccess: (detail) => {
      queryClient.setQueryData(detailKey, detail);
      void refreshList();
    },
  });

  const retryPreparation = useMutation({
    mutationFn: () => retryMediaPreparation(worldClient, legacyId, mediaId),
    onSuccess: (detail) => {
      queryClient.setQueryData(detailKey, detail);
      void refreshList();
    },
  });

  const requestDescription = useMutation({
    mutationFn: () => requestMediaDescription(worldClient, legacyId, mediaId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: detailKey });
      void queryClient.invalidateQueries({ queryKey: derivedTextKeys.media(legacyId, mediaId) });
    },
  });

  const removeDescription = useMutation({
    mutationFn: () => removeMediaDescription(worldClient, legacyId, mediaId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: detailKey });
      void queryClient.invalidateQueries({ queryKey: derivedTextKeys.media(legacyId, mediaId) });
    },
  });

  return { updateDetails, retryPreparation, requestDescription, removeDescription };
}
