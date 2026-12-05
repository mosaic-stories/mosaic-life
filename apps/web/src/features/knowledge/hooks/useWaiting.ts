// What waits for the member across their legacies, for Overview. One small
// World read per legacy (getWaiting), asked for the legacies Overview already
// lists. No stream: answers go stale after a minute and are asked for again
// when Overview or the browser tab comes back into view, and a review action
// marks its own legacy stale at once (useKnowledgeReview).
import { useQueries } from '@tanstack/react-query';
import { getWaiting, type WaitingDetail, type WorldWaiting } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import type { Legacy } from '@/features/legacy/api/legacies';

/** At most this many legacies are asked about: the first of the list, newest created first. */
export const WAITING_LEGACY_CAP = 24;
const STALE_MS = 60_000;

// A root of its own: the review mutation cancels queries under ['world', id],
// and that must not touch these.
export const waitingKeys = {
  all: ['world-waiting'] as const,
  legacy: (legacyId: string) => [...waitingKeys.all, legacyId] as const,
};

/** One thing waiting in a legacy. Other kinds (open questions) join this union later. */
export type WaitingItem = {
  kind: 'details';
  count: number;
  newestAt: string;
  /** Up to three, most recently gathered first. */
  sample: WaitingDetail[];
};

export interface WaitingLegacy {
  legacyId: string;
  name: string;
  profileImageId: string | null;
  profileImageUrl: string | null;
  items: WaitingItem[];
  /** When the newest waiting thing was gathered; the order of the list. */
  newestAt: string;
}

export interface UseWaiting {
  /** Legacies with something waiting for a member who can review, newest first. */
  legacies: WaitingLegacy[];
  /** True until every request has answered or failed. */
  isLoading: boolean;
}

function toEntry(legacy: Legacy, answer: WorldWaiting): WaitingLegacy | null {
  const { count, newest_at: newestAt, sample } = answer.details;
  if (!answer.viewer.can_review || count <= 0 || !newestAt) return null;
  return {
    legacyId: legacy.id,
    name: legacy.name,
    profileImageId: legacy.profile_image_id ?? null,
    profileImageUrl: legacy.profile_image_url ?? null,
    items: [{ kind: 'details', count, newestAt, sample }],
    newestAt,
  };
}

/**
 * `legacies` is the list Overview already loads (newest created first). Entries
 * marked `admirer` are skipped as a hint that saves requests; what is shown
 * depends only on each answer's own `can_review`. A failed request leaves that
 * legacy out.
 */
export function useWaiting(legacies: Legacy[] | undefined): UseWaiting {
  const asked = (legacies ?? [])
    .filter((legacy) => legacy.current_user_role !== 'admirer')
    .slice(0, WAITING_LEGACY_CAP);

  const results = useQueries({
    queries: asked.map((legacy) => ({
      queryKey: waitingKeys.legacy(legacy.id),
      queryFn: ({ signal }: { signal: AbortSignal }) => getWaiting(worldClient, legacy.id, { signal }),
      staleTime: STALE_MS,
    })),
  });

  const entries: WaitingLegacy[] = [];
  asked.forEach((legacy, i) => {
    const answer = results[i]?.isError ? undefined : results[i]?.data;
    const entry = answer && toEntry(legacy, answer);
    if (entry) entries.push(entry);
  });
  // Array.sort is stable: equal times keep the list's order.
  entries.sort((a, b) => Date.parse(b.newestAt) - Date.parse(a.newestAt));

  return { legacies: entries, isLoading: results.some((r) => r.isLoading) };
}
