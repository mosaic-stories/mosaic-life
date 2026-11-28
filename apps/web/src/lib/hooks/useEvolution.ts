// TanStack Query hooks for story evolution
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  getActiveEvolution,
  saveManualDraft,
  type SaveDraftRequest,
} from '@/lib/api/evolution';

export const evolutionKeys = {
  all: ['evolution'] as const,
  active: (storyId: string) =>
    [...evolutionKeys.all, 'active', storyId] as const,
};

export function useActiveEvolution(
  storyId: string | undefined,
  enabled = true
) {
  return useQuery({
    queryKey: evolutionKeys.active(storyId ?? ''),
    queryFn: () => getActiveEvolution(storyId!),
    enabled: !!storyId && enabled,
    retry: false,
    staleTime: 10_000,
  });
}

export function useSaveManualDraft(storyId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (data: SaveDraftRequest) => saveManualDraft(storyId, data),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: evolutionKeys.active(storyId),
      });
    },
  });
}
