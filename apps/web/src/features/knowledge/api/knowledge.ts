// Knowledge (World API) read client.
// Paths and shapes mirror /api/world/v1/legacies/{legacy_id}/nodes so the
// generated World SDK can replace this module without touching components.
import { apiGet, apiPost } from '@/lib/api/client';

export type NodeType = 'person' | 'place' | 'event' | 'object';
export type ClaimPredicate =
  | 'is_a'
  | 'family_of'
  | 'worked_with'
  | 'friends_with'
  | 'knew';
export type ClaimStatus = 'proposed' | 'confirmed' | 'disputed';
export type ClaimSourceKind = 'extraction' | 'member' | 'app';
export type EvidenceRole = 'about' | 'mentions' | 'set_at' | 'references';
export type ClaimMark = 'confirm' | 'dispute';
/** Review actions: the two marks plus taking a mark back. */
export type ReviewAction = ClaimMark | 'withdraw';

export interface UserRef {
  user_id: string;
  name: string;
}

export interface NodeRef {
  id: string;
  type: NodeType;
  name: string;
}

export interface ClaimSource {
  kind: ClaimSourceKind;
  model_id: string | null;
  confidence: number | null;
  asserted_at: string;
  asserted_by: UserRef | null;
}

export interface ClaimEvidence {
  story_id: string;
  title: string;
  role: EvidenceRole;
}

export interface Claim {
  id: string;
  predicate: ClaimPredicate;
  qualifier: string | null;
  object_node: NodeRef | null;
  object_value: string | null;
  status: ClaimStatus;
  source: ClaimSource;
  evidence: ClaimEvidence[];
  /** Present only when the claim is confirmed. */
  confirmed_by?: UserRef[];
  my_mark: ClaimMark | null;
}

export interface KnowledgeNode {
  id: string;
  legacy_id: string;
  type: NodeType;
  name: string;
  can_review: boolean;
  /** The identity (`is_a`) claim comes first. */
  claims: Claim[];
}

export interface KnowledgeNodeListResponse {
  items: KnowledgeNode[];
  next_cursor: string | null;
  has_more: boolean;
  can_review: boolean;
}

export interface KnowledgeNodeFilters {
  type?: NodeType;
  status?: ClaimStatus;
}

const worldBase = (legacyId: string): string =>
  `/api/world/v1/legacies/${encodeURIComponent(legacyId)}`;

export async function listNodes(
  legacyId: string,
  filters: KnowledgeNodeFilters = {},
  cursor?: string,
  limit = 50,
): Promise<KnowledgeNodeListResponse> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (filters.type) params.set('type', filters.type);
  if (filters.status) params.set('status', filters.status);
  if (cursor) params.set('cursor', cursor);
  return apiGet<KnowledgeNodeListResponse>(
    `${worldBase(legacyId)}/nodes?${params.toString()}`,
  );
}

export async function getNode(
  legacyId: string,
  nodeId: string,
): Promise<KnowledgeNode> {
  return apiGet<KnowledgeNode>(
    `${worldBase(legacyId)}/nodes/${encodeURIComponent(nodeId)}`,
  );
}

/**
 * Store (or take back) the caller's review mark on a claim. Idempotent; the
 * response is the claim as the reviewer now sees it. 403 means the caller's
 * role cannot review, 404 means the claim is not visible to them.
 */
export async function reviewClaim(
  legacyId: string,
  claimId: string,
  action: ReviewAction,
): Promise<Claim> {
  return apiPost<Claim>(
    `${worldBase(legacyId)}/claims/${encodeURIComponent(claimId)}/${action}`,
  );
}
