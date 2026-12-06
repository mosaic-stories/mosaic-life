// The people the author may name as a story's teller in a legacy, read through
// the World SDK. Empty for members who may not add stories.
import { useQuery } from '@tanstack/react-query';
import { listPeople, type WorldVisiblePerson } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';

export const peopleKeys = {
  all: ['world-people'] as const,
  legacy: (legacyId: string) => [...peopleKeys.all, legacyId] as const,
};

export function usePeople(legacyId: string) {
  return useQuery<WorldVisiblePerson[]>({
    queryKey: peopleKeys.legacy(legacyId),
    queryFn: async ({ signal }) => (await listPeople(worldClient, legacyId, { signal })).people,
    enabled: Boolean(legacyId),
    staleTime: 30_000,
    retry: false,
  });
}
