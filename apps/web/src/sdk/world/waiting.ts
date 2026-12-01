// What waits for the caller in one legacy: a small read that lets a surface
// outside the legacy page (Overview) invite a reviewer in without loading a
// whole snapshot.
import { unwrap, type WorldClient } from './client';
import type { components } from './schema';

/** What waits for the caller in one legacy, and whether they may review it. */
export type WorldWaiting = components['schemas']['WorldWaiting'];
/** A gathered detail no member has reviewed yet. */
export type WaitingDetail = components['schemas']['WorldWaitingDetail'];

/**
 * Read what waits for the caller in a legacy. Throws `WorldApiError`: 403 when
 * the caller is not a member of the legacy (or it does not exist).
 */
export async function getWaiting(
  client: WorldClient,
  legacyId: string,
  options: { signal?: AbortSignal } = {},
): Promise<WorldWaiting> {
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/waiting', {
      params: { path: { legacy_id: legacyId } },
      ...(options.signal ? { signal: options.signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}
