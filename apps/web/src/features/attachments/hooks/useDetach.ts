// Take a photo off a story. The photo leaves the cached list at once and comes
// back if the write fails; the media item itself is never deleted.
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { detachMedia, type WorldAttachmentList } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { attachmentKeys, invalidateAttachments } from './useStoryAttachments';

interface Rollback {
  held: WorldAttachmentList | undefined;
}

export function useDetach(legacyId: string, storyId: string) {
  const queryClient = useQueryClient();
  return useMutation<void, Error, string, Rollback>({
    mutationFn: (mediaId) => detachMedia(worldClient, legacyId, storyId, mediaId),
    onMutate: async (mediaId) => {
      const key = attachmentKeys.story(legacyId, storyId);
      // A read that lands after the removal would put the photo back.
      await queryClient.cancelQueries({ queryKey: key });
      const held = queryClient.getQueryData<WorldAttachmentList>(key);
      queryClient.setQueryData<WorldAttachmentList>(key, (list) =>
        list
          ? { ...list, attachments: list.attachments.filter((a) => a.media.id !== mediaId) }
          : list,
      );
      return { held };
    },
    onError: (_error, _mediaId, context) => {
      if (context?.held) queryClient.setQueryData(attachmentKeys.story(legacyId, storyId), context.held);
    },
    onSettled: () => invalidateAttachments(queryClient, legacyId, storyId),
  });
}
