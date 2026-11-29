import type { ReactNode } from 'react';
import { AlertCircle, Loader2, PenLine, Users } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { useKnowledgeNodes } from '@/features/knowledge/hooks/useKnowledge';
import { useKnowledgeReview } from '@/features/knowledge/hooks/useKnowledgeReview';
import type { KnowledgeNode } from '@/features/knowledge/api/knowledge';
import DetailCard from './DetailCard';
import { DETAIL_GROUPS, identityClaim } from './describe';
import { ReviewControls, WithdrawControl } from './ReviewControls';

export interface KnowledgeSectionProps {
  legacyId: string;
  canAddStory?: boolean;
  onAddStory?: () => void;
  /** Replaces the built-in review controls for a detail. */
  renderActions?: (node: KnowledgeNode, canReview: boolean) => ReactNode;
}

/** One entry per detail, in name order (a detail can arrive on two pages). */
function uniqueByName(nodes: KnowledgeNode[]): KnowledgeNode[] {
  const seen = new Set<string>();
  return nodes
    .filter((node) => !seen.has(node.id) && seen.add(node.id))
    .sort((a, b) => a.name.localeCompare(b.name));
}

export default function KnowledgeSection({
  legacyId,
  canAddStory = false,
  onAddStory,
  renderActions,
}: KnowledgeSectionProps) {
  const query = useKnowledgeNodes(legacyId);
  const nodes = uniqueByName(query.data?.pages.flatMap((page) => page.items) ?? []);
  // The API says whether this member may review; roles are never inspected here.
  const canReview = query.data?.pages[0]?.can_review ?? false;
  const { review, notice, dismiss } = useKnowledgeReview(legacyId);
  // Details marked not right stay recoverable for reviewers only.
  const notRight = useKnowledgeNodes(legacyId, { status: 'disputed' }, canReview);
  const notRightNodes = uniqueByName(
    notRight.data?.pages.flatMap((page) => page.items) ?? [],
  ).filter((node) => identityClaim(node)?.status === 'disputed');

  const actionsFor = (node: KnowledgeNode) => {
    if (renderActions) return renderActions(node, canReview);
    if (!canReview || !node.can_review) return undefined;
    return <ReviewControls node={node} onReview={review} />;
  };

  return (
    <div className="space-y-6">
      <h2 className="font-serif text-xl sm:text-[22px] font-semibold text-neutral-900">
        People &amp; Places
      </h2>

      {query.isLoading && (
        <div
          role="status"
          className="flex items-center justify-center gap-2 py-12 text-sm text-neutral-500"
        >
          <Loader2 className="size-5 animate-spin text-theme-primary" aria-hidden="true" />
          Loading details
        </div>
      )}

      {query.isError && (
        <Card className="p-6 border-red-200 bg-red-50" role="alert">
          <div className="flex items-center justify-between gap-3 text-red-800">
            <div className="flex items-center gap-3">
              <AlertCircle className="size-5" aria-hidden="true" />
              <p>We couldn&apos;t load these details just now.</p>
            </div>
            <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
              Try again
            </Button>
          </div>
        </Card>
      )}

      {query.isSuccess && nodes.length === 0 && (
        <Card className="p-8 text-center text-neutral-500">
          <Users className="size-12 mx-auto text-neutral-300 mb-4" aria-hidden="true" />
          <p>Nothing here yet.</p>
          <p className="text-sm mt-1">
            The people, places and keepsakes mentioned in stories will appear here as stories are
            shared.
          </p>
          {canAddStory && onAddStory && (
            <Button className="mt-4" onClick={onAddStory}>
              <PenLine aria-hidden="true" />
              Write a story
            </Button>
          )}
        </Card>
      )}

      {query.isSuccess &&
        DETAIL_GROUPS.map((group) => {
          const groupNodes = nodes.filter((node) => node.type === group.type);
          if (groupNodes.length === 0) return null;
          const headingId = `details-group-${group.type}`;
          return (
            <section key={group.type} aria-labelledby={headingId} className="space-y-3">
              <h3
                id={headingId}
                className="text-sm font-semibold uppercase tracking-wide text-neutral-500"
              >
                {group.label}
              </h3>
              <div className="space-y-3">
                {groupNodes.map((node) => (
                  <DetailCard
                    key={node.id}
                    node={node}
                    legacyId={legacyId}
                    actions={actionsFor(node)}
                  />
                ))}
              </div>
            </section>
          );
        })}

      {query.isSuccess && canReview && (notRightNodes.length > 0 || notRight.hasNextPage) && (
        <details className="group rounded-lg border border-neutral-200 p-4">
          <summary className="cursor-pointer text-sm font-semibold text-neutral-600">
            Marked as not right
          </summary>
          <div className="mt-3 space-y-3">
            {notRightNodes.map((node) => (
              <DetailCard
                key={node.id}
                node={node}
                legacyId={legacyId}
                actions={
                  node.can_review ? <WithdrawControl node={node} onReview={review} /> : undefined
                }
              />
            ))}
            {notRight.hasNextPage && (
              <Button
                variant="outline"
                onClick={() => void notRight.fetchNextPage()}
                disabled={notRight.isFetchingNextPage}
              >
                {notRight.isFetchingNextPage ? 'Loading…' : 'Show more marked details'}
              </Button>
            )}
          </div>
        </details>
      )}

      <div aria-live="polite" aria-atomic="true" className="sticky bottom-4 z-10">
        {notice && (
          <div className="flex items-center justify-between gap-3 rounded-md border border-neutral-200 bg-white px-4 py-2 text-sm text-neutral-800 shadow-md">
            <span>{notice.text}</span>
            <span className="flex shrink-0 items-center gap-2">
              {notice.kind === 'done' && (
                <Button type="button" variant="outline" size="sm" onClick={notice.undo}>
                  Undo
                </Button>
              )}
              {notice.kind === 'error' && notice.retry && (
                <Button type="button" variant="outline" size="sm" onClick={notice.retry}>
                  Try again
                </Button>
              )}
              <Button type="button" variant="ghost" size="sm" onClick={dismiss}>
                Dismiss
              </Button>
            </span>
          </div>
        )}
      </div>

      {query.hasNextPage && (
        <div className="text-center">
          <Button
            variant="outline"
            onClick={() => void query.fetchNextPage()}
            disabled={query.isFetchingNextPage}
          >
            {query.isFetchingNextPage ? 'Loading…' : 'Show more'}
          </Button>
        </div>
      )}
    </div>
  );
}
