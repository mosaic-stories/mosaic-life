// Pure helpers that patch the held World state for review actions. A detail
// moves between the groups and the "Marked as not right" group by itself: the
// selectors read the identity claim's status.
import type { ReviewedClaim, WorldClaim, WorldState } from '@/sdk/world';
import type { ReviewAction } from '@/features/knowledge/selectors';

export function findClaim(state: WorldState, claimId: string): WorldClaim | undefined {
  return state.claims.find((claim) => claim.id === claimId);
}

/** What a claim looks like right after the caller's action, before the server answers. */
export function applyActionToClaim(claim: WorldClaim, action: ReviewAction): WorldClaim {
  if (action === 'confirm') return { ...claim, status: 'confirmed', my_mark: 'confirm' };
  if (action === 'dispute') {
    const { confirmed_by: _gone, ...rest } = claim;
    return { ...rest, status: 'disputed', my_mark: 'dispute' };
  }
  const othersConfirmed = claim.my_mark === 'confirm' && (claim.confirmed_by?.length ?? 0) > 1;
  return { ...claim, status: othersConfirmed ? claim.status : 'proposed', my_mark: null };
}

/** The server's answer for a claim, in the snapshot's shape. */
export function fromReviewed(claim: WorldClaim, reviewed: ReviewedClaim): WorldClaim {
  const { confirmed_by: _old, ...rest } = claim;
  return {
    ...rest,
    status: reviewed.status,
    my_mark: reviewed.my_mark ?? null,
    ...(reviewed.status === 'confirmed' && reviewed.confirmed_by
      ? { confirmed_by: reviewed.confirmed_by.map((member) => member.user_id) }
      : {}),
  };
}

/** Replace a claim by id; `members` are added to `users` when new (they resolve confirmer names). */
export function patchClaim(
  state: WorldState,
  claim: WorldClaim,
  members: ReadonlyArray<{ user_id: string; name: string }> = [],
): WorldState {
  const known = new Set(state.users.map((user) => user.id));
  const added = members
    .filter((member) => !known.has(member.user_id))
    .map((member) => ({ id: member.user_id, name: member.name }));
  return {
    ...state,
    claims: state.claims.map((c) => (c.id === claim.id ? claim : c)),
    ...(added.length > 0 ? { users: [...state.users, ...added] } : {}),
  };
}
