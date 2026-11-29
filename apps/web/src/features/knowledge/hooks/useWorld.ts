// The World snapshot of one legacy, held as TanStack Query data under
// ['world', legacyId]. Query is the store: the SDK's fetchWorld turns the
// state already held into a conditional request (304 or delta) and returns the
// next state.
//
// Disputed claims are always requested. The server honors `include=disputed`
// for reviewers only and ignores it for every other member, so the first load
// needs no role: one request, no refetch once the viewer's role is known.
import { queryOptions, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { fetchWorld, type WorldState } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { holdBackSaving } from './heldMarks';

export const worldKeys = {
  all: ['world'] as const,
  legacy: (legacyId: string) => [...worldKeys.all, legacyId] as const,
};

/**
 * The query's definition, shared by the hook and by live updates. A sync keeps
 * the value held for any claim the member is still saving; `full` loads a whole
 * snapshot instead of a sync.
 */
export function worldQuery(queryClient: QueryClient, legacyId: string, full = false) {
  const key = worldKeys.legacy(legacyId);
  const held = () => queryClient.getQueryData<WorldState>(key);
  return queryOptions({
    queryKey: key,
    queryFn: ({ signal }) =>
      fetchWorld(worldClient, legacyId, {
        prev: held(),
        includeDisputed: true,
        full,
        signal,
        reconcile: holdBackSaving(queryClient, held),
      }),
  });
}

export function useWorld(legacyId: string | undefined, enabled = true) {
  const queryClient = useQueryClient();
  return useQuery({
    ...worldQuery(queryClient, legacyId ?? ''),
    enabled: !!legacyId && enabled,
  });
}
