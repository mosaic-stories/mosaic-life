// Snapshot store: pure functions over plain data, no React and no hidden state.
//
// Why functions and not a class with listeners: group 16 keeps the snapshot as
// TanStack Query data under `['world', legacyId]`. Query already is the store
// (cache, subscribers, dedupe, retry), so a second store would only duplicate
// it. The hook's `queryFn` is one call:
//
//   queryFn: ({ signal }) =>
//     fetchWorld(client, legacyId, {
//       prev: queryClient.getQueryData<WorldState>(['world', legacyId]),
//       includeDisputed, signal,
//     })
//
// "Sync" is the same call (it finds the cursor in `prev`), so a stream event
// just invalidates or refetches that query. Each state is a new object and
// unchanged items keep their identity, so selectors can memoize per item.
import type { WorldClient } from './client';
import { unwrap } from './client';
import type { WorldMedia } from './attachments';
import type { components } from './schema';

export type WorldSnapshot = components['schemas']['WorldSnapshot'];
type Present = components['schemas']['WorldPresent'];
export type WorldNode = components['schemas']['WorldNode'];
export type WorldClaim = components['schemas']['WorldClaim'];
export type WorldStory = components['schemas']['WorldStory'];
export type WorldUser = components['schemas']['WorldUser'];
export type WorldPerson = components['schemas']['WorldPerson'];

/** What the store holds: the snapshot's content plus how to ask for the next one. */
export interface WorldState {
  legacy: WorldSnapshot['legacy'];
  viewer: WorldSnapshot['viewer'];
  nodes: WorldNode[];
  claims: WorldClaim[];
  stories: WorldStory[];
  users: WorldUser[];
  people: WorldPerson[];
  media: WorldMedia[];
  /** Send back as `since`. */
  cursor: string;
  /** Send back as `If-None-Match`. Null when the server sent none. */
  etag: string | null;
  /** The `include=disputed` setting this state was fetched with. */
  includeDisputed: boolean;
}

export interface FetchWorldOptions {
  /** The state currently held (query data). Omit for a first load. */
  prev?: WorldState;
  includeDisputed?: boolean;
  /** Ignore `prev`'s cursor and tag and load a full snapshot. */
  full?: boolean;
  signal?: AbortSignal;
  /**
   * Hook for a caller that must hold back a synced value, for example a claim
   * whose own mark is still being saved. It receives the state the server
   * produced and the state held before, and returns what to store. Return `next`
   * unchanged to hold nothing back. Keep it pure.
   *
   * Held-back values are the caller's to settle: when the save finishes, call
   * `fetchWorld` again with `full: true` (or let the next sync deliver the
   * claim) so the store converges on the server's view.
   */
  reconcile?: (next: WorldState, prev: WorldState | undefined) => WorldState;
}

function fromFull(s: WorldSnapshot, etag: string | null, includeDisputed: boolean): WorldState {
  return {
    legacy: s.legacy,
    viewer: s.viewer,
    nodes: s.nodes,
    claims: s.claims,
    stories: s.stories,
    users: s.users,
    people: s.people,
    media: s.media,
    cursor: s.cursor,
    etag,
    includeDisputed,
  };
}

/**
 * Update or insert the changed items by id, then keep exactly the ids in
 * `present`, in `present`'s order. Returns null when `present` names an id the
 * client holds neither before nor in the delta: the caller must then fetch a
 * full snapshot (design D4's safety net).
 */
function mergeCollection<T extends { id: string }>(
  held: T[],
  changed: T[],
  present: string[],
): T[] | null {
  const byId = new Map<string, T>();
  for (const item of held) byId.set(item.id, item);
  for (const item of changed) byId.set(item.id, item);
  const out: T[] = [];
  for (const id of present) {
    const item = byId.get(id);
    if (item === undefined) return null;
    out.push(item);
  }
  return out;
}

/**
 * Apply a snapshot response to the state held. A `full` response replaces
 * everything. A `delta` is merged as described in `mergeCollection`. Returns
 * null when a delta cannot be applied safely (nothing held to apply it to, a
 * different `include`, or the safety net); fetch a full snapshot then.
 */
export function applyWorldResponse(
  prev: WorldState | undefined,
  snapshot: WorldSnapshot,
  etag: string | null,
  includeDisputed: boolean,
): WorldState | null {
  if (snapshot.mode === 'full') return fromFull(snapshot, etag, includeDisputed);
  const present: Present | null | undefined = snapshot.present;
  if (!prev || !present || prev.includeDisputed !== includeDisputed) return null;
  const nodes = mergeCollection(prev.nodes, snapshot.nodes, present.nodes);
  const claims = mergeCollection(prev.claims, snapshot.claims, present.claims);
  const stories = mergeCollection(prev.stories, snapshot.stories, present.stories);
  const users = mergeCollection(prev.users, snapshot.users, present.users);
  const people = mergeCollection(prev.people, snapshot.people, present.people);
  const media = mergeCollection(prev.media, snapshot.media, present.media);
  if (!nodes || !claims || !stories || !users || !people || !media) return null;
  return {
    legacy: snapshot.legacy,
    viewer: snapshot.viewer,
    nodes,
    claims,
    stories,
    users,
    people,
    media,
    cursor: snapshot.cursor,
    etag,
    includeDisputed,
  };
}

type Answer =
  { notModified: true } | { notModified: false; data: WorldSnapshot; etag: string | null };

async function request(
  client: WorldClient,
  legacyId: string,
  includeDisputed: boolean,
  from: WorldState | undefined,
  signal: AbortSignal | undefined,
): Promise<Answer> {
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/world', {
      params: {
        path: { legacy_id: legacyId },
        query: {
          ...(includeDisputed ? { include: 'disputed' as const } : {}),
          ...(from ? { since: from.cursor } : {}),
        },
      },
      ...(from?.etag ? { headers: { 'If-None-Match': from.etag } } : {}),
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified) return { notModified: true };
  if (!res.data) throw new Error('World API answered without a body');
  return { notModified: false, data: res.data, etag: res.etag };
}

/**
 * Load or sync the world of one legacy and return the next state.
 *
 * - No usable `prev` (none, `full`, or a different `includeDisputed`): a full
 *   load.
 * - Otherwise a sync from `prev.cursor`, sending `prev.etag` as
 *   `If-None-Match`. A 304 returns `prev` itself (same reference, so Query keeps
 *   its structural sharing and nothing re-renders).
 * - A `full` answer replaces everything; a delta is applied; a delta that
 *   cannot be applied triggers one full load.
 */
export async function fetchWorld(
  client: WorldClient,
  legacyId: string,
  options: FetchWorldOptions = {},
): Promise<WorldState> {
  const { includeDisputed = false, full = false, signal, reconcile } = options;
  const prev = options.prev;
  const usable = prev && !full && prev.includeDisputed === includeDisputed ? prev : undefined;

  const first = await request(client, legacyId, includeDisputed, usable, signal);
  let next: WorldState;
  if (first.notModified) {
    if (!usable) throw new Error('World API answered 304 to a request without a tag');
    next = usable;
  } else {
    const applied = applyWorldResponse(usable, first.data, first.etag, includeDisputed);
    if (applied) {
      next = applied;
    } else {
      const again = await request(client, legacyId, includeDisputed, undefined, signal);
      if (again.notModified || again.data.mode !== 'full') {
        throw new Error('World API did not answer a full snapshot');
      }
      next = fromFull(again.data, again.etag, includeDisputed);
    }
  }
  return reconcile && next !== prev ? reconcile(next, prev) : next;
}
