// The people a caller may name as a story's teller in one legacy: the subject,
// non-pending members and person records without an account.
import { unwrap, type WorldClient } from './client';
import type { components } from './schema';

/** The people the caller may name as a teller in a legacy. */
export type WorldPeople = components['schemas']['WorldPeople'];
/** One person the caller may name as a story's teller. */
export type WorldVisiblePerson = components['schemas']['WorldVisiblePerson'];

/**
 * Read the people a caller may name as a story's teller in a legacy. Throws
 * `WorldApiError`: 401 when not signed in, 403 when the caller is not a member
 * of the legacy (or it does not exist).
 */
export async function listPeople(
  client: WorldClient,
  legacyId: string,
  options: { signal?: AbortSignal } = {},
): Promise<WorldPeople> {
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/people', {
      params: { path: { legacy_id: legacyId } },
      ...(options.signal ? { signal: options.signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}
