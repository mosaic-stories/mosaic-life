// Review mutations for gathered details: confirm ("Looks right"), dispute
// ("Not right") and withdraw, with optimistic cache updates, rollback on
// failure (with a retry message) and an undo affordance.
//
// Review acts on a detail's identity claim. Undo restores the detail exactly
// as it was before the action and sends the inverse request (withdraw, or the
// previous mark), so the server ends where the member started.
import { useCallback, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ApiError } from '@/lib/api/client';
import {
  reviewClaim,
  type Claim,
  type KnowledgeNode,
  type ReviewAction,
} from '@/features/knowledge/api/knowledge';
import { identityClaim } from '@/features/knowledge/components/describe';
import {
  applyActionToClaim,
  findCachedNode,
  isDisputed,
  placeNode,
  replaceClaim,
} from './knowledgeCache';
import { knowledgeKeys } from './useKnowledge';

export type ReviewNotice =
  | { kind: 'done'; text: string; undo: () => void }
  | { kind: 'error'; text: string; retry?: () => void };

interface ReviewVariables {
  nodeId: string;
  nodeName: string;
  claimId: string;
  action: ReviewAction;
  /** Set for an undo: the detail exactly as it was before the action. */
  restore?: KnowledgeNode;
}

interface ReviewContext {
  /** The detail as cached before this change; the rollback target. */
  before: KnowledgeNode | undefined;
}

function doneText(action: ReviewAction, name: string): string {
  if (action === 'confirm') return `Marked ${name} as right.`;
  if (action === 'dispute') return `Marked ${name} as not right.`;
  return `Took back your mark on ${name}.`;
}

function inverseOf(previous: Claim): ReviewAction {
  return previous.my_mark ?? 'withdraw';
}

export function useKnowledgeReview(legacyId: string) {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<ReviewNotice | null>(null);
  // Undo and retry re-enter the mutation from inside its own callbacks.
  const mutateRef = useRef<(vars: ReviewVariables) => void>(() => {});

  const mutation = useMutation<Claim, Error, ReviewVariables, ReviewContext>({
    mutationFn: (vars) => reviewClaim(legacyId, vars.claimId, vars.action),
    onMutate: async (vars) => {
      // Stop in-flight reads from overwriting the optimistic state.
      await queryClient.cancelQueries({
        queryKey: knowledgeKeys.legacy(legacyId),
        predicate: (query) => query.state.data !== undefined,
      });
      const before = findCachedNode(queryClient, legacyId, vars.nodeId);
      if (before) {
        const next =
          vars.restore ??
          {
            ...before,
            claims: before.claims.map((claim) =>
              claim.id === vars.claimId ? applyActionToClaim(claim, vars.action) : claim,
            ),
          };
        placeNode(queryClient, legacyId, next);
      }
      return { before };
    },
    onSuccess: (claim, vars, context) => {
      // The server's answer is the truth (status and who confirmed).
      const current = findCachedNode(queryClient, legacyId, vars.nodeId);
      if (current) {
        const updated = replaceClaim(current, claim);
        placeNode(queryClient, legacyId, updated);
        // A detail returning from the "not right" group arrives there with
        // only its disputed claims; refetch the lists for the full picture.
        if (context.before && isDisputed(context.before) && !isDisputed(updated)) {
          void queryClient.invalidateQueries({ queryKey: knowledgeKeys.legacy(legacyId) });
        }
      }

      const previous = context.before?.claims.find((c) => c.id === vars.claimId);
      if (vars.restore || !context.before || !previous) {
        setNotice(null);
        return;
      }
      const before = context.before;
      setNotice({
        kind: 'done',
        text: doneText(vars.action, vars.nodeName),
        undo: () =>
          mutateRef.current({
            nodeId: vars.nodeId,
            nodeName: vars.nodeName,
            claimId: vars.claimId,
            action: inverseOf(previous),
            restore: before,
          }),
      });
    },
    onError: (error, vars, context) => {
      if (context?.before) placeNode(queryClient, legacyId, context.before);
      const status = error instanceof ApiError ? error.status : undefined;
      if (status === 403) {
        setNotice({ kind: 'error', text: "Your role doesn't allow reviewing these details." });
      } else if (status === 404) {
        setNotice({ kind: 'error', text: `${vars.nodeName} is no longer available.` });
        void queryClient.invalidateQueries({ queryKey: knowledgeKeys.legacy(legacyId) });
      } else {
        setNotice({
          kind: 'error',
          text: `We couldn't save that for ${vars.nodeName}.`,
          retry: () => mutateRef.current({ ...vars }),
        });
      }
    },
  });

  mutateRef.current = mutation.mutate;

  const review = useCallback(
    (node: KnowledgeNode, action: ReviewAction) => {
      const identity = identityClaim(node);
      if (!identity) return;
      setNotice(null);
      mutation.mutate({
        nodeId: node.id,
        nodeName: node.name,
        claimId: identity.id,
        action,
      });
    },
    [mutation],
  );

  const dismiss = useCallback(() => setNotice(null), []);

  return { review, notice, dismiss };
}
