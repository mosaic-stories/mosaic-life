// "Not now" on Overview's waiting card: what the member had in front of them
// when they put a legacy's entry away, remembered on this device only.
//
// Interface state like the saved theme: nothing is sent to the server and the
// details are untouched. One localStorage key per signed-in user, so another
// user on the same device is unaffected:
//
//   mosaic-waiting-put-away:{userId} -> { [legacyId]: { newestAt, count } }
//
// Only the legacy id and the two values seen are stored, never a name.
//
// Storage can be missing or throw (private mode, quota, disabled). Reads then
// behave as "not put away" and writes are ignored on disk, but a choice made
// in this page session is also kept in memory so the entry still goes away
// when the member chooses it; it comes back on the next load.

/** What the read reported for a legacy: the newest gathered time and how many wait. */
export interface WaitingSeen {
  newestAt: string;
  count: number;
}

const KEY_PREFIX = 'mosaic-waiting-put-away:';

// This page session's choices, by user then legacy. Covers unavailable storage.
const session = new Map<string, Map<string, WaitingSeen>>();

function isSeen(value: unknown): value is WaitingSeen {
  if (typeof value !== 'object' || value === null) return false;
  const v = value as Record<string, unknown>;
  return typeof v.newestAt === 'string' && typeof v.count === 'number';
}

function readStored(userId: string): Record<string, WaitingSeen> {
  if (!userId) return {};
  try {
    const raw = window.localStorage.getItem(KEY_PREFIX + userId);
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return {};
    return Object.fromEntries(Object.entries(parsed).filter(([, v]) => isSeen(v)));
  } catch {
    return {};
  }
}

/** Remember that this user chose "Not now" for this legacy, seeing `seen`. */
export function putAway(userId: string, legacyId: string, seen: WaitingSeen): void {
  const mine = session.get(userId) ?? new Map<string, WaitingSeen>();
  mine.set(legacyId, { newestAt: seen.newestAt, count: seen.count });
  session.set(userId, mine);
  if (!userId) return;
  try {
    const next = { ...readStored(userId), [legacyId]: { newestAt: seen.newestAt, count: seen.count } };
    window.localStorage.setItem(KEY_PREFIX + userId, JSON.stringify(next));
  } catch {
    // Kept for this page session only.
  }
}

/**
 * True while `current` reports nothing newer and nothing more than what was
 * seen when the entry was put away. A newer time or a higher count brings it back.
 */
export function isPutAway(userId: string, legacyId: string, current: WaitingSeen): boolean {
  const seen = session.get(userId)?.get(legacyId) ?? readStored(userId)[legacyId];
  if (!seen) return false;
  return Date.parse(current.newestAt) <= Date.parse(seen.newestAt) && current.count <= seen.count;
}
