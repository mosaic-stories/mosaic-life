// Marks the member is saving right now, so a sync that arrives meanwhile does
// not put the older server state back over the optimistic one.
//
// The set lives beside the query client (one per app, one per test), not in
// React state: `fetchWorld`'s `reconcile` runs inside the query function,
// outside any component.
import type { QueryClient } from '@tanstack/react-query';
import type { WorldState } from '@/sdk/world';

interface Saves {
  claims: Map<string, number>;
  /** A sync arrived during a save and kept the held value for a claim. */
  heldBack: boolean;
}

const stores = new WeakMap<QueryClient, Saves>();

function savesOf(queryClient: QueryClient): Saves {
  let saves = stores.get(queryClient);
  if (!saves) {
    saves = { claims: new Map(), heldBack: false };
    stores.set(queryClient, saves);
  }
  return saves;
}

export function beginSave(queryClient: QueryClient, claimId: string): void {
  const { claims } = savesOf(queryClient);
  claims.set(claimId, (claims.get(claimId) ?? 0) + 1);
}

/**
 * A save settled. Returns true when it was the last one and a sync kept a held
 * value meanwhile: the store may disagree with the server, so the caller
 * should load a full snapshot.
 */
export function endSave(queryClient: QueryClient, claimId: string): boolean {
  const saves = savesOf(queryClient);
  const left = (saves.claims.get(claimId) ?? 1) - 1;
  if (left > 0) saves.claims.set(claimId, left);
  else saves.claims.delete(claimId);
  if (saves.claims.size > 0 || !saves.heldBack) return false;
  saves.heldBack = false;
  return true;
}

/** `reconcile` for `fetchWorld`: claims being saved keep the form the store holds. */
export function holdBackSaving(
  queryClient: QueryClient,
  held: () => WorldState | undefined,
): (next: WorldState) => WorldState {
  return (next) => {
    const saves = savesOf(queryClient);
    const current = held();
    if (saves.claims.size === 0 || !current) return next;
    const mine = new Map(
      current.claims.filter((c) => saves.claims.has(c.id)).map((c) => [c.id, c]),
    );
    let changed = false;
    const claims = next.claims.map((claim) => {
      const kept = mine.get(claim.id);
      if (!kept || kept === claim) return claim;
      changed = true;
      return kept;
    });
    if (!changed) return next;
    saves.heldBack = true;
    return { ...next, claims };
  };
}
