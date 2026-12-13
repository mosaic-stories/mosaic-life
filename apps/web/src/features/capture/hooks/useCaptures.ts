// Captures for one legacy, read and written through the World SDK. A capture is
// the member's own: a set of page images being read into a draft story. The
// keys have a root of their own so the review mutation, which cancels queries
// under ['world', id], never touches them.
import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query';
import {
  createCapture,
  draftCapture,
  getCapture,
  listCaptures,
  retryCapture,
  WorldApiError,
  type WorldCapture,
  type WorldCaptureCreate,
  type WorldCaptureList,
} from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { storyKeys } from '@/features/story/hooks/useStories';

export const captureKeys = {
  all: ['world-captures'] as const,
  /** Everything held for one legacy. */
  legacy: (legacyId: string) => [...captureKeys.all, legacyId] as const,
  /** The member's unfinished captures in one legacy. */
  open: (legacyId: string) => [...captureKeys.legacy(legacyId), 'open'] as const,
  detail: (legacyId: string, captureId: string) =>
    [...captureKeys.legacy(legacyId), 'detail', captureId] as const,
  /** The capture that made one story. */
  forStory: (legacyId: string, storyId: string) =>
    [...captureKeys.legacy(legacyId), 'story', storyId] as const,
};

/** How often a capture that is not yet `ready` is read again while the tab is in view. */
export const CAPTURE_POLL_MS = 3000;

/** Mark the legacy's unfinished-captures list stale and refetch it if on screen. */
export function invalidateOpenCaptures(queryClient: QueryClient, legacyId: string): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: captureKeys.open(legacyId) });
}

/** A member's capture is answered 403 (not a member) or 404 (not theirs): neither will change. */
function isSettledError(error: unknown): boolean {
  return error instanceof WorldApiError && (error.status === 403 || error.status === 404);
}

/** `ready` and `failed` change only when the member acts, not by themselves. */
function isTerminal(status: WorldCapture['status'] | undefined): boolean {
  return status === 'ready' || status === 'failed';
}

/**
 * One capture. Read again every 3 s until it is `ready` or `failed` (both stay
 * as they are until the member acts, and each action refreshes the query), but
 * only while the document is visible (TanStack pauses the interval in a hidden tab and reads
 * once when the tab returns). A 403 or 404 is not retried or polled.
 */
export function useCapture(legacyId: string, captureId: string) {
  return useQuery<WorldCapture>({
    queryKey: captureKeys.detail(legacyId, captureId),
    queryFn: ({ signal }) => getCapture(worldClient, legacyId, captureId, signal),
    enabled: Boolean(legacyId && captureId),
    retry: (count, error) => !isSettledError(error) && count < 2,
    refetchInterval: (query) =>
      isTerminal(query.state.data?.status) || isSettledError(query.state.error)
        ? false
        : CAPTURE_POLL_MS,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
}

/** The member's own unfinished captures in a legacy, newest first. */
export function useOpenCaptures(legacyId: string, options: { enabled?: boolean } = {}) {
  const { enabled = true } = options;
  return useQuery<WorldCaptureList>({
    queryKey: captureKeys.open(legacyId),
    queryFn: ({ signal }) => listCaptures(worldClient, legacyId, { open: true, signal }),
    enabled: enabled && Boolean(legacyId),
    refetchOnWindowFocus: true,
  });
}

/**
 * The member's own capture that made a story, or null when there is none (the
 * story was not made from one of their captures). Makes no request until there
 * is a story id.
 */
export function useStoryCapture(
  legacyId: string,
  storyId: string | undefined,
  options: { enabled?: boolean } = {},
) {
  const { enabled = true } = options;
  return useQuery<WorldCapture | null>({
    queryKey: captureKeys.forStory(legacyId, storyId ?? ''),
    queryFn: async ({ signal }) => {
      const list = await listCaptures(worldClient, legacyId, {
        storyId: storyId ?? '',
        signal,
      });
      return list.captures[0] ?? null;
    },
    enabled: enabled && Boolean(legacyId && storyId),
    retry: (count, error) => !isSettledError(error) && count < 2,
  });
}

/** Hold a changed capture in the cache and refresh the list of unfinished ones. */
async function settle(queryClient: QueryClient, legacyId: string, capture: WorldCapture) {
  queryClient.setQueryData(captureKeys.detail(legacyId, capture.id), capture);
  await invalidateOpenCaptures(queryClient, legacyId);
}

/** Start a capture from confirmed, private page images, in order. */
export function useCreateCapture(legacyId: string) {
  const queryClient = useQueryClient();
  return useMutation<WorldCapture, Error, WorldCaptureCreate>({
    mutationFn: (body) => createCapture(worldClient, legacyId, body),
    onSuccess: (capture) => settle(queryClient, legacyId, capture),
  });
}

/** Turn a `waiting` or `failed` capture into a draft by hand. */
export function useDraftCapture(legacyId: string) {
  const queryClient = useQueryClient();
  return useMutation<WorldCapture, Error, string>({
    mutationFn: (captureId) => draftCapture(worldClient, legacyId, captureId),
    onSuccess: async (capture) => {
      await settle(queryClient, legacyId, capture);
      // The new draft belongs in the legacy's story lists.
      await queryClient.invalidateQueries({ queryKey: storyKeys.lists() });
    },
  });
}

/** Start a fresh reading of a `failed` capture. */
export function useRetryCapture(legacyId: string) {
  const queryClient = useQueryClient();
  return useMutation<WorldCapture, Error, string>({
    mutationFn: (captureId) => retryCapture(worldClient, legacyId, captureId),
    onSuccess: (capture) => settle(queryClient, legacyId, capture),
  });
}
