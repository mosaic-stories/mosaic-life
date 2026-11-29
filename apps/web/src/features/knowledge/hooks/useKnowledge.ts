// TanStack Query hooks for gathered knowledge (People & Places).
// Keys follow ['knowledge', legacyId, filters] so review mutations can
// invalidate or patch every list for a legacy via knowledgeKeys.legacy().
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import {
  getNode,
  listNodes,
  type KnowledgeNodeFilters,
} from '@/features/knowledge/api/knowledge';

export const knowledgeKeys = {
  all: ['knowledge'] as const,
  legacy: (legacyId: string) => [...knowledgeKeys.all, legacyId] as const,
  list: (legacyId: string, filters: KnowledgeNodeFilters = {}) =>
    [...knowledgeKeys.legacy(legacyId), filters] as const,
  node: (legacyId: string, nodeId: string) =>
    [...knowledgeKeys.legacy(legacyId), 'node', nodeId] as const,
};

export function useKnowledgeNodes(
  legacyId: string | undefined,
  filters: KnowledgeNodeFilters = {},
  enabled = true,
) {
  return useInfiniteQuery({
    queryKey: knowledgeKeys.list(legacyId ?? '', filters),
    queryFn: ({ pageParam }) => listNodes(legacyId!, filters, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (lastPage) =>
      lastPage.has_more ? (lastPage.next_cursor ?? undefined) : undefined,
    enabled: !!legacyId && enabled,
  });
}

export function useKnowledgeNode(
  legacyId: string | undefined,
  nodeId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: knowledgeKeys.node(legacyId ?? '', nodeId ?? ''),
    queryFn: () => getNode(legacyId!, nodeId!),
    enabled: !!legacyId && !!nodeId && enabled,
  });
}
