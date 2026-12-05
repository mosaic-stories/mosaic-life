// Which legacy Overview asks its one question about. Chosen in the web app from
// the list Overview already loads, so it costs no request.
import type { Legacy } from '@/features/legacy/api/legacies';

const CONTRIBUTOR_ROLES: ReadonlySet<string> = new Set(['creator', 'admin', 'advocate']);

function time(value: string): number {
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
}

/**
 * The legacy for Overview's question card, or null when the member contributes
 * to none (admirer everywhere, no legacies, or the list has not loaded).
 *
 * Only legacies where the member is `advocate` or above count. The list carries
 * no "last wrote" time, so the most recently updated legacy wins; on a tie the
 * list's own order (newest created first) decides.
 */
export function chooseQuestionLegacy(legacies: readonly Legacy[] | undefined): Legacy | null {
  let best: Legacy | null = null;
  for (const legacy of legacies ?? []) {
    if (!CONTRIBUTOR_ROLES.has(legacy.current_user_role ?? '')) continue;
    if (best === null || time(legacy.updated_at) > time(best.updated_at)) best = legacy;
  }
  return best;
}
