import { useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react';
import { AlertCircle, Loader2, PenLine, Users } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { useWorld } from '@/features/knowledge/hooks/useWorld';
import { useKnowledgeReview } from '@/features/knowledge/hooks/useKnowledgeReview';
import { useNewSince } from '@/features/knowledge/hooks/useNewSince';
import { useWorldLive } from '@/features/knowledge/hooks/useWorldLive';
import { selectDetails, splitDetails, type Detail } from '@/features/knowledge/selectors';
import DetailCard from './DetailCard';
import { DETAIL_GROUPS } from './describe';
import { ReviewControls, WithdrawControl } from './ReviewControls';

export interface KnowledgeSectionProps {
  legacyId: string;
  canAddStory?: boolean;
  onAddStory?: () => void;
  /** Replaces the built-in review controls for a detail. */
  renderActions?: (node: Detail, canReview: boolean) => ReactNode;
}

/** How many details show at first, and how many each "Show more" adds. */
const PAGE_SIZE = 50;

export default function KnowledgeSection({
  legacyId,
  canAddStory = false,
  onAddStory,
  renderActions,
}: KnowledgeSectionProps) {
  const [searchParams] = useSearchParams();
  const query = useWorld(legacyId);
  // Details and reviews from elsewhere appear without a reload while this is open.
  useWorldLive(legacyId, query.data !== undefined);
  const newSince = useNewSince(legacyId);
  const isNew = (detail: Detail) =>
    newSince !== null && Date.parse(detail.createdAt) > newSince;
  const details = useMemo(() => (query.data ? selectDetails(query.data) : undefined), [query.data]);
  // The snapshot says whether this member may review; roles are never inspected here.
  const canReview = details?.canReview ?? false;
  const { review, notice, dismiss } = useKnowledgeReview(legacyId);
  // The main list in two parts, each paging on its own so the second is
  // on the page however many details the first holds.
  const parts = useMemo(() => splitDetails(details?.main ?? []), [details]);
  const [shownConfirmed, setShownConfirmed] = useState(PAGE_SIZE);
  const [shownSuggested, setShownSuggested] = useState(PAGE_SIZE);
  const [shownNotRight, setShownNotRight] = useState(PAGE_SIZE);
  const suggestedHeading = useRef<HTMLHeadingElement>(null);
  const peopleHeading = useRef<HTMLHeadingElement>(null);
  const pendingReviewFocus = useRef(false);
  const pendingRevealId = useRef<string | null>(null);
  const appliedWaitingHighlight = useRef<string | null>(null);
  const showJumpLine = canReview && parts.confirmed.length > 0 && parts.suggested.length > 0;
  // Details marked not right stay recoverable for reviewers only.
  const notRightNodes = details?.notRight.slice(0, shownNotRight) ?? [];

  const actionsFor = (node: Detail) => {
    if (renderActions) return renderActions(node, canReview);
    if (!canReview) return undefined;
    return (
      <ReviewControls
        node={node}
        onReview={(detail, action) => {
          pendingReviewFocus.current = true;
          review(detail, action);
        }}
      />
    );
  };

  useEffect(() => {
    if (!pendingReviewFocus.current) return;
    pendingReviewFocus.current = false;
    const frame = requestAnimationFrame(() => {
      if (suggestedHeading.current) suggestedHeading.current.focus();
      else peopleHeading.current?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [details, parts.confirmed.length, parts.suggested.length, notice]);

  useEffect(() => {
    if (!pendingRevealId.current) return;
    const detailId = pendingRevealId.current;
    pendingRevealId.current = null;
    const frame = requestAnimationFrame(() => {
      document.getElementById(`detail-card-${detailId}`)?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [shownConfirmed, shownSuggested, shownNotRight]);

  useEffect(() => {
    if (!details) return;
    const waitingParam = searchParams.get('waiting');
    if (!waitingParam || appliedWaitingHighlight.current === waitingParam) return;
    appliedWaitingHighlight.current = waitingParam;
    const waitingIds = new Set(waitingParam.split(',').filter(Boolean));
    let needed = PAGE_SIZE;
    parts.suggested.forEach((detail, index) => {
      if (waitingIds.has(detail.id)) needed = Math.max(needed, index + 1);
    });
    setShownSuggested((shown) => Math.max(shown, needed));
    const firstId = parts.suggested.find((detail) => waitingIds.has(detail.id))?.id;
    if (firstId) {
      const frame = requestAnimationFrame(() => {
        const target = document.getElementById(`detail-card-${firstId}`);
        target?.focus();
        if (typeof target?.scrollIntoView === 'function') {
          target.scrollIntoView({ block: 'center' });
        }
      });
      return () => cancelAnimationFrame(frame);
    }
  }, [details, parts.suggested, searchParams]);

  /** One part of the main list: its heading, its kinds, and its own "Show more". */
  const renderPart = ({
    id,
    heading,
    all,
    shown,
    onMore,
    headingRef,
  }: {
    id: 'confirmed' | 'suggested';
    heading?: string;
    all: Detail[];
    shown: number;
    onMore: () => void;
    headingRef?: RefObject<HTMLHeadingElement>;
  }) => {
    if (all.length === 0) return null;
    const nodes = all.slice(0, shown);
    // Kinds sit one level below a part heading.
    const KindHeading = heading ? 'h4' : 'h3';
    return (
      <section
        key={id}
        aria-labelledby={heading ? `details-part-${id}` : undefined}
        className="space-y-6"
      >
        {heading && (
          <h3
            id={`details-part-${id}`}
            ref={headingRef}
            tabIndex={-1}
            className="font-serif text-lg font-semibold text-neutral-900"
          >
            {heading}
          </h3>
        )}
        {DETAIL_GROUPS.map((group) => {
          const groupNodes = nodes.filter((node) => node.type === group.type);
          if (groupNodes.length === 0) return null;
          const headingId = `details-${id}-group-${group.type}`;
          return (
            <section key={group.type} aria-labelledby={headingId} className="space-y-3">
              <KindHeading
                id={headingId}
                className="text-sm font-semibold uppercase tracking-wide text-neutral-500"
              >
                {group.label}
              </KindHeading>
              <div className="space-y-3">
                {groupNodes.map((node) => (
                  <DetailCard
                    key={node.id}
                    node={node}
                    legacyId={legacyId}
                    isNew={isNew(node)}
                    actions={actionsFor(node)}
                  />
                ))}
              </div>
            </section>
          );
        })}
        {all.length > shown && (
          <div className="text-center">
            <Button variant="outline" onClick={onMore}>
              Show more
            </Button>
          </div>
        )}
      </section>
    );
  };

  return (
    <div className="space-y-6">
      <h2
        ref={peopleHeading}
        tabIndex={-1}
        className="font-serif text-xl sm:text-[22px] font-semibold text-neutral-900 focus:outline-none"
      >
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

      {/* A failed background sync is not shown: what is held stays. */}
      {query.isError && query.data === undefined && (
        <Card className="p-6 border-red-200 bg-red-50" role="alert">
          <div className="flex items-center justify-between gap-3 text-red-800">
            <div className="flex items-center gap-3">
              <AlertCircle className="size-5" aria-hidden="true" />
              <p>We couldn&apos;t load these details just now.</p>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                pendingReviewFocus.current = true;
                void query.refetch();
              }}
            >
              Try again
            </Button>
          </div>
        </Card>
      )}

      {details && details.main.length === 0 && (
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

      {showJumpLine && (
        <p className="text-sm text-neutral-600">
          Some details further down haven&apos;t been looked at yet.{' '}
          <a
            href="#details-part-suggested"
            className="text-theme-primary hover:underline"
            onClick={(event) => {
              event.preventDefault();
              suggestedHeading.current?.focus();
            }}
          >
            Go to them
          </a>
        </p>
      )}

      {details &&
        renderPart({
          id: 'confirmed',
          // A member who cannot review receives confirmed details only: one list, no part heading.
          heading: canReview ? 'Confirmed' : undefined,
          all: parts.confirmed,
          shown: shownConfirmed,
          onMore: () => {
            pendingRevealId.current = parts.confirmed[shownConfirmed]?.id ?? null;
            setShownConfirmed((n) => n + PAGE_SIZE);
          },
        })}

      {details &&
        renderPart({
          id: 'suggested',
          heading: 'Suggested from stories',
          all: parts.suggested,
          shown: shownSuggested,
          onMore: () => {
            pendingRevealId.current = parts.suggested[shownSuggested]?.id ?? null;
            setShownSuggested((n) => n + PAGE_SIZE);
          },
          headingRef: suggestedHeading,
        })}

      {details && canReview && notRightNodes.length > 0 && (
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
                  <WithdrawControl
                    node={node}
                    onReview={(detail, action) => {
                      pendingReviewFocus.current = true;
                      review(detail, action);
                    }}
                  />
                }
              />
            ))}
            {details.notRight.length > shownNotRight && (
                <Button
                  variant="outline"
                  onClick={() => {
                    pendingRevealId.current = details.notRight[shownNotRight]?.id ?? null;
                    setShownNotRight((n) => n + PAGE_SIZE);
                  }}
                >
                Show more marked details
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
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    pendingReviewFocus.current = true;
                    notice.undo();
                  }}
                >
                  Undo
                </Button>
              )}
              {notice.kind === 'error' && notice.retry && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    pendingReviewFocus.current = true;
                    notice.retry?.();
                  }}
                >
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

    </div>
  );
}
