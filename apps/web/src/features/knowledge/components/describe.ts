// Plain-language helpers for gathered details. UI copy never uses the API's
// vocabulary (see openspec/changes/archive/2026-11-29-knowledge-layer-postgres/design.md).
import type { WorldNode } from '@/sdk/world';

type NodeType = WorldNode['type'];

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

const RELATIONSHIP_WORDS: Record<string, string> = {
  family_of: 'Family',
  worked_with: 'Worked together',
  friends_with: 'Friend',
  knew: 'Knew each other',
};

/** A relationship in plain words, e.g. "Family · mother's brother"; undefined for a predicate it does not know. */
export function describeRelationship(
  predicate: string,
  qualifier: string | null | undefined,
): string | undefined {
  const word = RELATIONSHIP_WORDS[predicate];
  if (!word) return undefined;
  return qualifier ? `${word} · ${qualifier}` : word;
}
