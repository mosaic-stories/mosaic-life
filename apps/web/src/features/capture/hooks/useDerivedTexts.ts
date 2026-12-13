// The machine-made texts of one media item (a page's transcription, an audio
// transcript, a photo's description), read through the World SDK. The key has a
// root of its own so that nothing else's invalidation touches it. Nothing is
// requested until the caller turns `enabled` on, so a closed toggle costs no
// request.
import { useQuery } from '@tanstack/react-query';
import { listDerivedTexts, type WorldDerivedText } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';

export const derivedTextKeys = {
  all: ['world-derived-texts'] as const,
  media: (legacyId: string, mediaId: string) =>
    [...derivedTextKeys.all, legacyId, mediaId] as const,
};

export interface UseDerivedTextsOptions {
  /** Pass false to make no request (for example, while a toggle is closed). */
  enabled?: boolean;
}

export function useDerivedTexts(
  legacyId: string,
  mediaId: string,
  options: UseDerivedTextsOptions = {},
) {
  const { enabled = true } = options;
  return useQuery<WorldDerivedText[]>({
    queryKey: derivedTextKeys.media(legacyId, mediaId),
    queryFn: ({ signal }) => listDerivedTexts(worldClient, legacyId, mediaId, signal),
    enabled,
  });
}
