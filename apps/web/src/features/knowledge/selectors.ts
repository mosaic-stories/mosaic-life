// What the People & Places section shows, derived from the World snapshot.
// Pure functions: the snapshot is the only source of truth, nothing is cached
// here. The section's vocabulary stays plain (see describe.ts); `Detail` is the
// section's word for a gathered entity.
import type { WorldClaim, WorldNode, WorldState } from '@/sdk/world';
import { describeRelationship } from '@/features/knowledge/components/describe';

export type NodeType = WorldNode['type'];
export type ClaimStatus = WorldClaim['status'];
export type ClaimMark = 'confirm' | 'dispute';
export type { ReviewAction } from '@/sdk/world';

export interface DetailStory {
  id: string;
  title: string;
}

/** One person, place, event or keepsake, ready to show. */
export interface Detail {
  id: string;
  type: NodeType;
  name: string;
  /** When the detail was first gathered (server time, ISO). */
  createdAt: string;
  /** The identity (`is_a`) claim: review acts on it. */
  claimId: string;
  status: ClaimStatus;
  /** The viewer's own mark on the identity claim. */
  myMark: ClaimMark | null;
  /** Names of the members whose confirmation stands. */
  confirmedBy: string[];
  /** Relationship notes in plain words, e.g. "Family · mother's brother". */
  notes: string[];
  /** Stories the detail came from, identity claim's first. */
  stories: DetailStory[];
}

export interface Details {
  /** Details shown in the groups, by name. */
  main: Detail[];
  /** Details marked not right, by name; reviewers only (the server omits them otherwise). */
  notRight: Detail[];
  canReview: boolean;
}

const byName = (a: Detail, b: Detail) => a.name.localeCompare(b.name);

/** The main list in its two parts; each keeps the order it came in (by name). */
export interface DetailParts {
  /** Details whose identity claim stands as confirmed. */
  confirmed: Detail[];
  /** Details no member's mark stands on yet. */
  suggested: Detail[];
}

export function splitDetails(main: readonly Detail[]): DetailParts {
  return {
    confirmed: main.filter((detail) => detail.status === 'confirmed'),
    suggested: main.filter((detail) => detail.status !== 'confirmed'),
  };
}

export function selectDetails(state: WorldState): Details {
  const users = new Map(state.users.map((user) => [user.id, user.name]));
  const titles = new Map(state.stories.map((story) => [story.id, story.title]));
  const claimsByNode = new Map<string, WorldClaim[]>();
  for (const claim of state.claims) {
    const list = claimsByNode.get(claim.subject_node_id);
    if (list) list.push(claim);
    else claimsByNode.set(claim.subject_node_id, [claim]);
  }

  const main: Detail[] = [];
  const notRight: Detail[] = [];
  for (const node of state.nodes) {
    // The legacy's own entity is not a gathered detail.
    if (node.id === state.legacy.subject_node_id) continue;
    const claims = claimsByNode.get(node.id) ?? [];
    const identity = claims.find((claim) => claim.predicate === 'is_a');
    if (!identity) continue;

    const seen = new Set<string>();
    const stories: DetailStory[] = [];
    for (const claim of [identity, ...claims.filter((c) => c !== identity)]) {
      for (const { story_id } of claim.evidence) {
        const title = titles.get(story_id);
        if (title === undefined || seen.has(story_id)) continue;
        seen.add(story_id);
        stories.push({ id: story_id, title });
      }
    }

    const detail: Detail = {
      id: node.id,
      type: node.type,
      name: node.name,
      createdAt: node.created_at,
      claimId: identity.id,
      status: identity.status,
      myMark: identity.my_mark ?? null,
      confirmedBy:
        identity.status === 'confirmed'
          ? (identity.confirmed_by ?? []).flatMap((id) => users.get(id) ?? [])
          : [],
      notes: [
        ...new Set(
          claims.flatMap((claim) =>
            claim.predicate === 'is_a' || claim.status === 'disputed'
              ? []
              : (describeRelationship(claim.predicate, claim.qualifier) ?? []),
          ),
        ),
      ],
      stories,
    };
    (identity.status === 'disputed' ? notRight : main).push(detail);
  }

  return {
    main: main.sort(byName),
    notRight: state.viewer.can_review ? notRight.sort(byName) : [],
    canReview: state.viewer.can_review,
  };
}
