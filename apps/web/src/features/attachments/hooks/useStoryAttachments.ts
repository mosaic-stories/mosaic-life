// The photos attached to one story, read through the World SDK. The key has a
// root of its own so that the review mutation, which cancels queries under
// ['world', id], never touches it.
import { useQuery, type QueryClient } from '@tanstack/react-query';
import { listStoryAttachments, type WorldAttachmentList } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { invalidateAudience } from './useStoryAudience';

export const attachmentKeys = {
  all: ['world-attachments'] as const,
  story: (legacyId: string, storyId: string) =>
    [...attachmentKeys.all, legacyId, storyId] as const,
};

/**
 * Mark a story's attachments stale and refetch them if they are on screen. The
 * audience preview lists the story's whole files, so it goes stale with them.
 */
export async function invalidateAttachments(
  queryClient: QueryClient,
  legacyId: string,
  storyId: string,
): Promise<void> {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: attachmentKeys.story(legacyId, storyId) }),
    invalidateAudience(queryClient, legacyId, storyId),
  ]);
}

/**
 * The story's attachments in position order. Makes no request until there is a
 * story id (a new story has none until its first input).
 */
export function useStoryAttachments(legacyId: string, storyId: string | undefined) {
  return useQuery<WorldAttachmentList>({
    queryKey: attachmentKeys.story(legacyId, storyId ?? ''),
    queryFn: ({ signal }) => listStoryAttachments(worldClient, legacyId, storyId ?? '', signal),
    enabled: Boolean(storyId),
  });
}
