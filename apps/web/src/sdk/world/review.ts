// Review operations: mark a gathered detail's claim as right or not right, or
// take the caller's mark back. One function so the three paths stay in the SDK.
import { unwrap, type WorldClient } from './client';
import type { components } from './schema';

export type ReviewAction = 'confirm' | 'dispute' | 'withdraw';
/** The claim as the reviewer now sees it. */
export type ReviewedClaim = components['schemas']['ClaimResponse'];

/**
 * Store (or take back) the caller's mark on a claim. Idempotent. Throws
 * `WorldApiError`: 403 when the caller's role cannot review, 404 when the
 * claim is not visible to them.
 */
export async function reviewClaim(
  client: WorldClient,
  legacyId: string,
  claimId: string,
  action: ReviewAction,
): Promise<ReviewedClaim> {
  const params = { params: { path: { legacy_id: legacyId, claim_id: claimId } } };
  const res =
    action === 'confirm'
      ? unwrap(await client.POST('/api/world/v1/legacies/{legacy_id}/claims/{claim_id}/confirm', params))
      : action === 'dispute'
        ? unwrap(await client.POST('/api/world/v1/legacies/{legacy_id}/claims/{claim_id}/dispute', params))
        : unwrap(await client.POST('/api/world/v1/legacies/{legacy_id}/claims/{claim_id}/withdraw', params));
  if (res.notModified || !res.data) throw new Error('World API answered without a body');
  return res.data;
}
