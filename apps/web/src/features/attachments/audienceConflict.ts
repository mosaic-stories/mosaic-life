// The 409 a captured story's update answers when the audience changed after the
// author looked: `{detail: {code: "audience_changed", message, audience}}`.
// `audience` is the refreshed preview, so the page can show it and ask again.
import { ApiError } from '@/lib/api/client';
import type { WorldStoryAudience } from '@/sdk/world';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function isAudience(value: unknown): value is WorldStoryAudience {
  return (
    isRecord(value) &&
    typeof value.audience_version === 'string' &&
    typeof value.visibility === 'string' &&
    Array.isArray(value.audiences) &&
    Array.isArray(value.files)
  );
}

/** The refreshed audience when `error` is the `audience_changed` conflict, else null. */
export function audienceFromConflict(error: unknown): WorldStoryAudience | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const data = error.data;
  const detail = isRecord(data) && isRecord(data.detail) ? data.detail : data;
  if (!isRecord(detail) || detail.code !== 'audience_changed') return null;
  return isAudience(detail.audience) ? detail.audience : null;
}
