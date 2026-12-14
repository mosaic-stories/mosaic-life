// A photo's automatic description: ask for one, or remove it. The text itself
// is read through `listDerivedTexts` (kind `description`). Experimental, like
// the rest of the World API.
import { unwrap, type WorldClient } from './client';
import type { components } from './schema';

/** The state of a photo's description after a request. */
export type WorldMediaDescriptionState = components['schemas']['WorldMediaDescriptionState'];

/**
 * Ask for a description of a photo. Answers 202 with the state after the
 * request (`queued`, `waiting`, or the current one when it already exists).
 * Throws `WorldApiError`: 403 for a reader who is neither the owner nor an
 * `advocate`, 404 for media the caller may not read in this legacy, 409 for an
 * item that is not a prepared photo, 429 over the description limit.
 */
export async function requestMediaDescription(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  signal?: AbortSignal,
): Promise<WorldMediaDescriptionState> {
  const res = unwrap(
    await client.POST('/api/world/v1/legacies/{legacy_id}/media/{media_id}/description', {
      params: { path: { legacy_id: legacyId, media_id: mediaId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Remove a photo's description (the member who asked for it, or the photo's
 * owner). Throws `WorldApiError`: 403 for anyone else, 404 when there is no
 * such media in this legacy or no description.
 */
export async function removeMediaDescription(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  signal?: AbortSignal,
): Promise<void> {
  unwrap(
    await client.DELETE('/api/world/v1/legacies/{legacy_id}/media/{media_id}/description', {
      params: { path: { legacy_id: legacyId, media_id: mediaId } },
      ...(signal ? { signal } : {}),
    }),
  );
}
