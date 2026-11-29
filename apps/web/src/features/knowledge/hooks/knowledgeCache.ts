// Pure helpers that patch the knowledge query caches for review actions.
// A detail lives in the main list unless its identity claim is disputed, in
// which case it lives in the "Marked as not right" list (status=disputed).
import type { InfiniteData, QueryClient } from '@tanstack/react-query';
import type {
  Claim,
  KnowledgeNode,
  KnowledgeNodeFilters,
  KnowledgeNodeListResponse,
  ReviewAction,
} from '@/features/knowledge/api/knowledge';
import { identityClaim } from '@/features/knowledge/components/describe';
import { knowledgeKeys } from './useKnowledge';

type NodePages = InfiniteData<KnowledgeNodeListResponse, string | undefined>;

function isNodePages(data: unknown): data is NodePages {
  return typeof data === 'object' && data !== null && 'pages' in data;
}

function isNode(data: unknown): data is KnowledgeNode {
  return typeof data === 'object' && data !== null && 'claims' in data && 'type' in data;
}

export function isDisputed(node: KnowledgeNode): boolean {
  return identityClaim(node)?.status === 'disputed';
}

/** Find a detail in any cached list, preferring the main list (all claims). */
export function findCachedNode(
  queryClient: QueryClient,
  legacyId: string,
  nodeId: string,
): KnowledgeNode | undefined {
  let fallback: KnowledgeNode | undefined;
  for (const [key, data] of queryClient.getQueriesData({
    queryKey: knowledgeKeys.legacy(legacyId),
  })) {
    if (!isNodePages(data)) continue;
    const found = data.pages.flatMap((page) => page.items).find((n) => n.id === nodeId);
    if (!found) continue;
    if ((key[2] as KnowledgeNodeFilters).status === undefined) return found;
    fallback ??= found;
  }
  return fallback;
}

/** What a claim looks like right after the caller's action, before the server answers. */
export function applyActionToClaim(claim: Claim, action: ReviewAction): Claim {
  if (action === 'confirm') return { ...claim, status: 'confirmed', my_mark: 'confirm' };
  if (action === 'dispute') return { ...claim, status: 'disputed', my_mark: 'dispute' };
  const othersConfirmed = claim.my_mark === 'confirm' && (claim.confirmed_by?.length ?? 0) > 1;
  return {
    ...claim,
    status: othersConfirmed ? claim.status : 'proposed',
    my_mark: null,
  };
}

export function replaceClaim(node: KnowledgeNode, claim: Claim): KnowledgeNode {
  return { ...node, claims: node.claims.map((c) => (c.id === claim.id ? claim : c)) };
}

/**
 * Put a detail where it belongs in every cached list: the main list unless
 * its identity claim is disputed, the disputed list when it is.
 */
export function placeNode(queryClient: QueryClient, legacyId: string, node: KnowledgeNode): void {
  const disputed = isDisputed(node);
  for (const [key, data] of queryClient.getQueriesData({
    queryKey: knowledgeKeys.legacy(legacyId),
  })) {
    if (isNode(data)) {
      if (data.id === node.id) queryClient.setQueryData(key, node);
      continue;
    }
    if (!isNodePages(data)) continue;
    const filters = key[2] as KnowledgeNodeFilters;
    let belongs: boolean | null;
    if (filters.type && filters.type !== node.type) belongs = false;
    else if (filters.status === undefined) belongs = !disputed;
    else if (filters.status === 'disputed') belongs = disputed;
    else belongs = null;

    const present = data.pages.some((page) => page.items.some((n) => n.id === node.id));
    let pages = data.pages;
    if (present && belongs === false) {
      pages = pages.map((page) => ({ ...page, items: page.items.filter((n) => n.id !== node.id) }));
    } else if (present) {
      pages = pages.map((page) => ({
        ...page,
        items: page.items.map((n) => (n.id === node.id ? node : n)),
      }));
    } else if (belongs === true && pages.length > 0) {
      pages = pages.map((page, index) =>
        index === 0 ? { ...page, items: [node, ...page.items] } : page,
      );
    } else {
      continue;
    }
    queryClient.setQueryData(key, { ...data, pages });
  }
}
