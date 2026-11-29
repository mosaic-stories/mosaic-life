// Shared fixtures for knowledge tests.
import type {
  Claim,
  KnowledgeNode,
  KnowledgeNodeListResponse,
} from '@/features/knowledge/api/knowledge';

export function makeClaim(overrides: Partial<Claim> = {}): Claim {
  return {
    id: 'claim-1',
    predicate: 'is_a',
    qualifier: null,
    object_node: null,
    object_value: null,
    status: 'proposed',
    source: {
      kind: 'extraction',
      model_id: 'model-1',
      confidence: 0.9,
      asserted_at: '2026-11-01T10:00:00Z',
      asserted_by: null,
    },
    evidence: [{ story_id: 'story-1', title: 'Summers at the Lake', role: 'mentions' }],
    my_mark: null,
    ...overrides,
  };
}

export function makeNode(overrides: Partial<KnowledgeNode> = {}): KnowledgeNode {
  return {
    id: 'node-1',
    legacy_id: 'legacy-1',
    type: 'person',
    name: 'Aunt Rosa',
    can_review: true,
    claims: [makeClaim()],
    ...overrides,
  };
}

export function makeList(
  items: KnowledgeNode[],
  overrides: Partial<KnowledgeNodeListResponse> = {},
): KnowledgeNodeListResponse {
  return { items, next_cursor: null, has_more: false, can_review: true, ...overrides };
}
