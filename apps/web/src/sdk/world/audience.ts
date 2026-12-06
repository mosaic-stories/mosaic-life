// The audience preview for a story: who could read it and which whole files it
// opens, from the same grants the server reads with. Experimental, like the
// rest of the World API.
import { unwrap, type WorldClient } from './client';
import type { components } from './schema';

/** Who could read a story and its files, plus the version to confirm. */
export type WorldStoryAudience = components['schemas']['WorldStoryAudience'];
/** One legacy whose members could read the story, and how it is reached. */
export type WorldAudienceLegacy = components['schemas']['WorldAudienceLegacy'];
/** A whole file the story opens to its audience. */
export type WorldAudienceFile = components['schemas']['WorldAudienceFile'];
/** A legacy whose gallery already holds a file. */
export type WorldAudienceGalleryLegacy = components['schemas']['WorldAudienceGalleryLegacy'];
/** Text made from a file; empty until a later change fills it. */
export type WorldAudienceDerivedText = components['schemas']['WorldAudienceDerivedText'];

export interface StoryAudienceOptions {
  /** Preview this visibility instead of the story's current one. */
  visibility?: WorldStoryAudience['visibility'];
  /** Preview sharing with these legacies (the caller's own), replacing the story's. */
  legacyIds?: string[];
}

/**
 * Preview who could read a story. Author only. Throws `WorldApiError`: 403 for
 * anyone but the author, 404 when the story is not in this legacy, 422 when a
 * legacy to preview is not one of the caller's.
 */
export async function getStoryAudience(
  client: WorldClient,
  legacyId: string,
  storyId: string,
  options: StoryAudienceOptions = {},
  signal?: AbortSignal,
): Promise<WorldStoryAudience> {
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/stories/{story_id}/audience', {
      params: {
        path: { legacy_id: legacyId, story_id: storyId },
        query: {
          ...(options.visibility ? { visibility: options.visibility } : {}),
          ...(options.legacyIds ? { legacy_ids: options.legacyIds } : {}),
        },
      },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}
