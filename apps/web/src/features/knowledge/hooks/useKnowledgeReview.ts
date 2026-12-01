// Review mutations for gathered details: confirm ("Looks right"), dispute
// ("Not right") and withdraw, with optimistic patches to the World snapshot,
// rollback on failure (with a retry message) and an undo affordance.
//
// Review acts on a detail's identity claim. Undo restores that claim exactly as
// it was before the action and sends the inverse request (withdraw, or the
// previous mark), so the server ends where the member started.
import { useCallback, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  reviewClaim,
  WorldApiError,
  type ReviewedClaim,
  type WorldClaim,
  type WorldState,
} from '@/sdk/world';
import type { Detail, ReviewAction } from '@/features/knowledge/selectors';
import { worldClient } from '@/features/knowledge/worldClient';
import { applyActionToClaim, findClaim, fromReviewed, patchClaim } from './worldPatch';
import { beginSave, endSave } from './heldMarks';
import { worldKeys, worldQuery } from './useWorld';
import { waitingKeys } from './useWaiting';

export type ReviewNotice =
  | { kind: 'done'; text: string; undo: () => void }
  | { kind: 'error'; text: string; retry?: () => void };

interface ReviewVariables {
  nodeName: string;
  claimId: string;
  action: ReviewAction;
  /** Set for an undo: the claim exactly as it was before the action. */
  restore?: WorldClaim;
}

interface ReviewContext {
  /** The claim as held before this change; the rollback target. */
  before: WorldClaim | undefined;
}

function doneText(action: ReviewAction, name: string): string {
  if (action === 'confirm') return `Marked ${name} as right.`;
  if (action === 'dispute') return `Marked ${name} as not right.`;
  return `Took back your mark on ${name}.`;
}

function inverseOf(previous: WorldClaim): ReviewAction {
  return previous.my_mark ?? 'withdraw';
}

export function useKnowledgeReview(legacyId: string) {
  const queryClient = useQueryClient();
  const key = worldKeys.legacy(legacyId);
  const [notice, setNotice] = useState<ReviewNotice | null>(null);
  // Undo and retry re-enter the mutation from inside its own callbacks.
  const mutateRef = useRef<(vars: ReviewVariables) => void>(() => {});

  const patch = (update: (state: WorldState) => WorldState) =>
    queryClient.setQueryData<WorldState>(key, (state) => (state ? update(state) : state));

  const mutation = useMutation<ReviewedClaim, Error, ReviewVariables, ReviewContext>({
    mutationFn: (vars) => reviewClaim(worldClient, legacyId, vars.claimId, vars.action),
    onMutate: async (vars) => {
      // A sync arriving while this saves keeps the claim as held.
      beginSave(queryClient, vars.claimId);
      // Stop in-flight reads from overwriting the optimistic state.
      await queryClient.cancelQueries({
        queryKey: key,
        predicate: (query) => query.state.data !== undefined,
      });
      const state = queryClient.getQueryData<WorldState>(key);
      const before = state && findClaim(state, vars.claimId);
      if (before) {
        const next = vars.restore ?? applyActionToClaim(before, vars.action);
        patch((s) => patchClaim(s, next));
      }
      return { before };
    },
    onSuccess: (reviewed, vars, context) => {
      // The server's answer is the truth (status and who confirmed).
      patch((s) => {
        const current = findClaim(s, vars.claimId);
        return current
          ? patchClaim(s, fromReviewed(current, reviewed), reviewed.confirmed_by ?? [])
          : s;
      });

      const previous = context.before;
      if (vars.restore || !previous) {
        setNotice(null);
        return;
      }
      setNotice({
        kind: 'done',
        text: doneText(vars.action, vars.nodeName),
        undo: () =>
          mutateRef.current({
            nodeName: vars.nodeName,
            claimId: vars.claimId,
            action: inverseOf(previous),
            restore: previous,
          }),
      });
    },
    onError: (error, vars, context) => {
      const before = context?.before;
      if (before) patch((s) => patchClaim(s, before));
      const status = error instanceof WorldApiError ? error.status : undefined;
      if (status === 403) {
        setNotice({ kind: 'error', text: "Your role doesn't allow reviewing these details." });
      } else if (status === 404) {
        setNotice({ kind: 'error', text: `${vars.nodeName} is no longer available.` });
        void queryClient.invalidateQueries({ queryKey: key });
      } else {
        setNotice({
          kind: 'error',
          text: `We couldn't save that for ${vars.nodeName}.`,
          retry: () => mutateRef.current({ ...vars }),
        });
      }
    },
    onSettled: (_data, _error, vars) => {
      // Overview's "waiting" answer for this legacy is out of date now.
      void queryClient.invalidateQueries({ queryKey: waitingKeys.legacy(legacyId) });
      // If a sync held this claim back, the store may differ from the server
      // (rollback, or the ETag describing the server's view): load it afresh.
      if (endSave(queryClient, vars.claimId)) {
        void queryClient
          .fetchQuery({ ...worldQuery(queryClient, legacyId, true), staleTime: 0 })
          .catch(() => undefined);
      }
    },
  });

  mutateRef.current = mutation.mutate;

  const review = useCallback(
    (detail: Detail, action: ReviewAction) => {
      setNotice(null);
      mutation.mutate({ nodeName: detail.name, claimId: detail.claimId, action });
    },
    [mutation],
  );

  const dismiss = useCallback(() => setNotice(null), []);

  return { review, notice, dismiss };
}
