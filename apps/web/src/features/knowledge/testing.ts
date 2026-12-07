// Shared fixtures for knowledge tests: World snapshots and the entities in them.
import type { WorldClaim, WorldNode, WorldSnapshot, WorldStory, WorldUser } from '@/sdk/world';

export const LEGACY_ID = 'legacy-1';

/** The stories fixtures refer to; every snapshot carries them unless told otherwise. */
export const STORIES: WorldStory[] = [
  ['story-1', 'Summers at the Lake'],
  ['story-2', 'The Wedding'],
  ['story-3', 'The Old Mill'],
].map(([id, title]) => ({
  id,
  title,
  author_id: 'u1',
  created_at: '2026-11-01T10:00:00Z',
  status: 'published' as const,
  visibility: 'private' as const,
}));

export const USERS: WorldUser[] = [
  { id: 'u1', name: 'Maya Lee' },
  { id: 'u2', name: 'Sam Ortiz' },
];

export function makeClaim(overrides: Partial<WorldClaim> = {}): WorldClaim {
  return {
    id: 'claim-1',
    subject_node_id: 'node-1',
    predicate: 'is_a',
    qualifier: null,
    object_node_id: null,
    object_value: null,
    status: 'proposed',
    source: {
      kind: 'extraction',
      model_id: 'model-1',
      confidence: 0.9,
      asserted_at: '2026-11-01T10:00:00Z',
      asserted_by: null,
    },
    evidence: [{ story_id: 'story-1', role: 'mentions' }],
    my_mark: null,
    ...overrides,
  };
}

export function makeNode(overrides: Partial<WorldNode> = {}): WorldNode {
  return {
    id: 'node-1',
    type: 'person',
    name: 'Aunt Rosa',
    created_at: '2026-11-01T10:00:00Z',
    ...overrides,
  };
}

/** A node and its claims; each claim is attached to the node. */
export interface Entity {
  node: WorldNode;
  claims: WorldClaim[];
}

export function makeEntity(
  node: Partial<WorldNode> = {},
  claims: Array<Partial<WorldClaim>> = [{}],
): Entity {
  const made = makeNode(node);
  return {
    node: made,
    claims: claims.map((claim) => makeClaim({ subject_node_id: made.id, ...claim })),
  };
}

export interface WorldOptions {
  canReview?: boolean;
  subjectNodeId?: string | null;
  stories?: WorldStory[];
  users?: WorldUser[];
}

/** A full snapshot, the JSON the World API answers with. */
export function makeWorld(entities: Entity[], options: WorldOptions = {}): WorldSnapshot {
  const { canReview = true, subjectNodeId = null, stories = STORIES, users = USERS } = options;
  return {
    mode: 'full',
    legacy: { id: LEGACY_ID, name: 'Margaret Ellis', subject_node_id: subjectNodeId },
    viewer: { role: canReview ? 'advocate' : 'admirer', can_review: canReview },
    nodes: entities.map((e) => e.node),
    claims: entities.flatMap((e) => e.claims),
    stories,
    users,
    people: [],
    cursor: 'cursor-1',
    present: null,
    media: [],
  };
}
