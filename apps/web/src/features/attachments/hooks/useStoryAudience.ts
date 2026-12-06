// Who could read a story and which whole files it opens, read through the World
// SDK. Like the attachments key, the root is its own so the review mutation that
// cancels queries under ['world', id] never touches it. The preview is never
// kept from one visibility to the next: showing another choice's audience would
// say the wrong thing about who sees the story.
import { useQuery, type QueryClient } from '@tanstack/react-query';
import { getStoryAudience, type WorldStoryAudience } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';

export interface AudienceChoice {
  /** The visibility to preview; omit for the story's current one. */
  visibility?: WorldStoryAudience['visibility'] | undefined;
  /** The legacies to preview sharing with; omit for the story's own. */
  legacyIds?: string[] | undefined;
}

export const audienceKeys = {
  all: ['world-audience'] as const,
  story: (legacyId: string, storyId: string) =>
    [...audienceKeys.all, legacyId, storyId] as const,
  preview: (legacyId: string, storyId: string, choice: AudienceChoice) =>
    [
      ...audienceKeys.story(legacyId, storyId),
      choice.visibility ?? 'current',
      choice.legacyIds ? [...choice.legacyIds].sort().join(',') : 'current',
    ] as const,
};

/** Mark every preview of a story stale and refetch the ones on screen. */
export function invalidateAudience(
  queryClient: QueryClient,
  legacyId: string,
  storyId: string,
): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: audienceKeys.story(legacyId, storyId) });
}

/**
 * The audience preview for the story, as it stands or with `visibility` and
 * `legacyIds` applied. Makes no request until there is a story id.
 */
export function useStoryAudience(
  legacyId: string,
  storyId: string | undefined,
  choice: AudienceChoice = {},
) {
  return useQuery<WorldStoryAudience>({
    queryKey: audienceKeys.preview(legacyId, storyId ?? '', choice),
    queryFn: ({ signal }) =>
      getStoryAudience(
        worldClient,
        legacyId,
        storyId ?? '',
        {
          ...(choice.visibility ? { visibility: choice.visibility } : {}),
          ...(choice.legacyIds ? { legacyIds: choice.legacyIds } : {}),
        },
        signal,
      ),
    enabled: Boolean(storyId),
    staleTime: 0,
    retry: false,
  });
}
