// Photo details: read one media item as its caller sees it (the uploader also
// sees whether preparation is still running or failed, and the suggestions read
// from the file), change its caption, date or place, and retry a failed
// preparation. Experimental, like the rest of the World API.
import { unwrap, type WorldClient } from './client';
import type { components } from './schema';

/** A media item with the uploader-only preparation state and suggestions. */
export type WorldMediaDetail = components['schemas']['WorldMediaDetail'];
/** The date and town-level place a file recorded about itself. */
export type WorldMediaSuggestions = components['schemas']['WorldMediaSuggestions'];
/** Body of `updateMediaDetails`. */
export type WorldMediaDetailsUpdate = components['schemas']['WorldMediaDetailsUpdate'];
/** A suggestion the uploader may dismiss for good. */
export type WorldMediaSuggestionKind = NonNullable<WorldMediaDetailsUpdate['dismiss']>[number];

/**
 * One media item as the caller may see it in this legacy. Throws
 * `WorldApiError`: 404 for an item the caller may not read in this legacy.
 */
export async function getMedia(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  signal?: AbortSignal,
): Promise<WorldMediaDetail> {
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/media/{media_id}', {
      params: { path: { legacy_id: legacyId, media_id: mediaId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Change the fields sent: `caption`, `date_taken`, `location` (`null` clears
 * one). `dismiss` removes a suggestion for good and is for the uploader only.
 * To use a suggestion, send its value and name it in `dismiss` in one call.
 * Throws `WorldApiError`: 403 for a reader who may not change the item, 404 for
 * an item the caller may not read in this legacy.
 */
export async function updateMediaDetails(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  body: WorldMediaDetailsUpdate,
  signal?: AbortSignal,
): Promise<WorldMediaDetail> {
  const res = unwrap(
    await client.PATCH('/api/world/v1/legacies/{legacy_id}/media/{media_id}/details', {
      params: { path: { legacy_id: legacyId, media_id: mediaId } },
      body,
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Run preparation again for a photo whose preparation failed (the uploader
 * only). Throws `WorldApiError`: 409 when the photo is not in that state, 403
 * for a reader who is not the uploader, 404 for an item the caller may not read.
 */
export async function retryMediaPreparation(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  signal?: AbortSignal,
): Promise<WorldMediaDetail> {
  const res = unwrap(
    await client.POST('/api/world/v1/legacies/{legacy_id}/media/{media_id}/preparation', {
      params: { path: { legacy_id: legacyId, media_id: mediaId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}
