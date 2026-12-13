// Captures: a member photographs pages of writing (or a question's answer) and
// the server reads them in the background and makes a draft story. Also lists
// the machine-made texts (transcriptions, descriptions) of a media item. Tagged
// `world-captures` and experimental, like the rest of the World API.
import { unwrap, type WorldClient } from './client';
import type { components } from './schema';

/** A member's capture and where it has got to. Carries no error text. */
export type WorldCapture = components['schemas']['WorldCapture'];
/** Body of `createCapture`. */
export type WorldCaptureCreate = components['schemas']['WorldCaptureCreate'] | components['schemas']['RecordingCaptureCreate'];
/** The caller's captures in one legacy, newest first. */
export type WorldCaptureList = components['schemas']['WorldCaptureList'];
/** One machine-made text of a media item the caller can read. */
export type WorldDerivedText = components['schemas']['WorldDerivedText'];

/**
 * The caller's own captures in a legacy, newest first, at most 20. Pass `open`
 * to get only those that are not `ready`. Pass `storyId` to get only the capture
 * that made that story. Other members' captures are never listed. Throws
 * `WorldApiError`: 403 for a non-member or an unknown legacy.
 */
export async function listCaptures(
  client: WorldClient,
  legacyId: string,
  options: { open?: boolean; storyId?: string; signal?: AbortSignal } = {},
): Promise<WorldCaptureList> {
  const query: { open?: boolean; story_id?: string } = {};
  if (options.open !== undefined) query.open = options.open;
  if (options.storyId !== undefined) query.story_id = options.storyId;
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/captures', {
      params: {
        path: { legacy_id: legacyId },
        ...(Object.keys(query).length > 0 ? { query } : {}),
      },
      ...(options.signal ? { signal: options.signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Start a capture of one to ten confirmed, private page images the caller
 * uploaded to this legacy, in the order given. Answers 202 with the capture
 * `pending`: poll `getCapture` until it is `ready` and read `story_id`. Throws
 * `WorldApiError`: 403 for a non-member or a role below `advocate`, 422 when a
 * page is not acceptable or the question is not open, 429 over the capture
 * limit (20 an hour, 60 a day; check `Retry-After`).
 */
export async function createCapture(
  client: WorldClient,
  legacyId: string,
  body: WorldCaptureCreate,
  signal?: AbortSignal,
): Promise<WorldCapture> {
  const res = unwrap(
    await client.POST('/api/world/v1/legacies/{legacy_id}/captures', {
      params: { path: { legacy_id: legacyId } },
      body,
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Read one of the caller's captures and where it has got to. Throws
 * `WorldApiError`: 403 for a non-member, 404 when the capture is not the
 * caller's (another member's looks the same as a missing one).
 */
export async function getCapture(
  client: WorldClient,
  legacyId: string,
  captureId: string,
  signal?: AbortSignal,
): Promise<WorldCapture> {
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/captures/{capture_id}', {
      params: { path: { legacy_id: legacyId, capture_id: captureId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Turn a `waiting` or `failed` capture into an author-only draft by hand and
 * stop the reading. Returns the capture, now `ready`, with `story_id`. Throws
 * `WorldApiError`: 403 for a non-member or a role below `advocate`, 404 for a
 * capture that is not the caller's, 409 when the capture is in any other state.
 */
export async function draftCapture(
  client: WorldClient,
  legacyId: string,
  captureId: string,
  signal?: AbortSignal,
): Promise<WorldCapture> {
  const res = unwrap(
    await client.POST('/api/world/v1/legacies/{legacy_id}/captures/{capture_id}/draft', {
      params: { path: { legacy_id: legacyId, capture_id: captureId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Start a fresh reading of a `failed` capture; text already read is kept. Returns
 * the capture, now `pending`. Throws `WorldApiError`: 403 for a non-member or a
 * role below `advocate`, 404 for a capture that is not the caller's, 409 when
 * the capture is not `failed`, 429 over the capture limit.
 */
export async function retryCapture(
  client: WorldClient,
  legacyId: string,
  captureId: string,
  signal?: AbortSignal,
): Promise<WorldCapture> {
  const res = unwrap(
    await client.POST('/api/world/v1/legacies/{legacy_id}/captures/{capture_id}/retry', {
      params: { path: { legacy_id: legacyId, capture_id: captureId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}

/**
 * Every machine-made text of one media item (a page's transcription, an audio
 * transcript, a photo's description), oldest first; an item with none gives an
 * empty list. Throws `WorldApiError`: 403 for a non-member or an unknown legacy,
 * 404 for media the caller may not read or that is outside this legacy.
 */
export async function listDerivedTexts(
  client: WorldClient,
  legacyId: string,
  mediaId: string,
  signal?: AbortSignal,
): Promise<WorldDerivedText[]> {
  const res = unwrap(
    await client.GET('/api/world/v1/legacies/{legacy_id}/media/{media_id}/derived-texts', {
      params: { path: { legacy_id: legacyId, media_id: mediaId } },
      ...(signal ? { signal } : {}),
    }),
  );
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}
