// Open questions for one legacy, read through the World SDK. The list is one
// member's own view, so it is asked for again whenever the tab comes back into
// view, and callers that already hold a World event stream for the legacy can
// mark it stale with `invalidateQuestions` (no stream is opened here).
import { keepPreviousData, useQuery, type QueryClient } from '@tanstack/react-query';
import { listQuestions, type WorldQuestions } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';

// A root of its own: the review mutation cancels queries under ['world', id],
// and that must not touch these.
export const questionKeys = {
  all: ['world-questions'] as const,
  /** Every list for one legacy, whatever its limit. */
  legacy: (legacyId: string) => [...questionKeys.all, legacyId] as const,
  list: (legacyId: string, limit: number | undefined) =>
    [...questionKeys.legacy(legacyId), { limit: limit ?? null }] as const,
};

/** Mark a legacy's questions stale and refetch the ones on screen. */
export function invalidateQuestions(queryClient: QueryClient, legacyId: string): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: questionKeys.legacy(legacyId) });
}

export interface UseQuestionsOptions {
  /** Most questions to ask for, 1 to 20. The server default is 3. */
  limit?: number;
  /** Pass false to make no request (for example, a member below `advocate`). */
  enabled?: boolean;
}

export function useQuestions(legacyId: string, options: UseQuestionsOptions = {}) {
  const { limit, enabled = true } = options;
  return useQuery<WorldQuestions>({
    queryKey: questionKeys.list(legacyId, limit),
    queryFn: ({ signal }) =>
      listQuestions(worldClient, legacyId, { ...(limit !== undefined ? { limit } : {}), signal }),
    enabled,
    staleTime: 0,
    refetchOnWindowFocus: true,
    // While a larger limit loads, keep showing the smaller list.
    placeholderData: keepPreviousData,
  });
}
