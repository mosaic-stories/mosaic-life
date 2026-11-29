// Plain-language helpers for gathered details. UI copy never uses the API's
// vocabulary (see openspec/changes/knowledge-layer-postgres/design.md).
import type {
  Claim,
  ClaimEvidence,
  ClaimPredicate,
  KnowledgeNode,
  NodeType,
} from '@/features/knowledge/api/knowledge';

export interface DetailGroup {
  type: NodeType;
  label: string;
}

/** Display order and labels; objects are shown as Keepsakes. */
export const DETAIL_GROUPS: readonly DetailGroup[] = [
  { type: 'person', label: 'People' },
  { type: 'place', label: 'Places' },
  { type: 'event', label: 'Events' },
  { type: 'object', label: 'Keepsakes' },
];

const RELATIONSHIP_WORDS: Record<Exclude<ClaimPredicate, 'is_a'>, string> = {
  family_of: 'Family',
  worked_with: 'Worked together',
  friends_with: 'Friend',
  knew: 'Knew each other',
};

/** The identity claim says the detail exists; it is always the first claim. */
export function identityClaim(node: KnowledgeNode): Claim | undefined {
  return node.claims.find((claim) => claim.predicate === 'is_a');
}

/** Relationship notes in plain words, e.g. "Family · mother's brother". */
export function relationshipNotes(node: KnowledgeNode): string[] {
  return node.claims
    .filter((claim) => claim.predicate !== 'is_a' && claim.status !== 'disputed')
    .map((claim) => {
      const word = RELATIONSHIP_WORDS[claim.predicate as Exclude<ClaimPredicate, 'is_a'>];
      return claim.qualifier ? `${word} · ${claim.qualifier}` : word;
    });
}

/** Source stories across the detail's claims, de-duplicated by story. */
export function sourceStories(node: KnowledgeNode): ClaimEvidence[] {
  const seen = new Set<string>();
  const stories: ClaimEvidence[] = [];
  const ordered = [...node.claims].sort(
    (a, b) => Number(b.predicate === 'is_a') - Number(a.predicate === 'is_a'),
  );
  for (const claim of ordered) {
    for (const item of claim.evidence) {
      if (seen.has(item.story_id)) continue;
      seen.add(item.story_id);
      stories.push(item);
    }
  }
  return stories;
}
