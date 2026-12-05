// Overview: where gathered details are waiting for the member to look at.
// Renders nothing while loading, on failure and when nothing is waiting, so
// the rest of Overview never waits on it. Names only, never a number.
import { useEffect, useId, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Users } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { legacyDetailsPath } from '@/lib/navigation';
import { rewriteBackendUrlForDev } from '@/lib/url';
import { useAuth } from '@/contexts/AuthContext';
import type { Legacy } from '@/features/legacy/api/legacies';
import { useWaiting, type WaitingItem, type WaitingLegacy } from '../hooks/useWaiting';
import { isPutAway, putAway, type WaitingSeen } from '../hooks/putAway';

const FIRST_LEGACIES = 3;

/** "A", "A and B", "A, B and C"; the last part may be "others". */
function joinNames(parts: string[]): string {
  if (parts.length <= 1) return parts.join('');
  return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
}

interface ItemView {
  text: string;
  href: string;
}

/** One line and one destination per kind of waiting item; a second kind adds a case here. */
function viewItem(legacyId: string, item: WaitingItem): ItemView | null {
  switch (item.kind) {
    case 'details': {
      const names = item.sample.map((d) => d.name).slice(0, 3);
      if (names.length === 0) return null;
      const parts = item.count > names.length ? [...names, 'others'] : names;
      return {
        text: joinNames(parts),
        href: legacyDetailsPath(legacyId, item.sample.map((detail) => detail.id)),
      };
    }
  }
}

/** What the member is looking at for a legacy, as remembered by "Not now". */
function seenOf(legacy: WaitingLegacy): WaitingSeen {
  return {
    newestAt: legacy.newestAt,
    count: legacy.items.reduce((total, item) => total + item.count, 0),
  };
}

/** One legacy: its picture, then one line per kind of waiting item. */
function Entry({ legacy, onNotNow }: { legacy: WaitingLegacy; onNotNow: () => void }) {
  const views = legacy.items.flatMap((item) => {
    const view = viewItem(legacy.legacyId, item);
    return view ? [{ kind: item.kind, ...view }] : [];
  });
  if (views.length === 0) return null;
  return (
    <li className="flex items-start gap-3">
      {/* Decorative: the legacy's name is written beside it. */}
      <div
        aria-hidden="true"
        className="size-9 shrink-0 overflow-hidden rounded-full border border-neutral-200 bg-stone-100"
      >
        {legacy.profileImageUrl ? (
          <img
            src={rewriteBackendUrlForDev(legacy.profileImageUrl)}
            alt=""
            className="size-full object-cover"
          />
        ) : (
          <div className="flex size-full items-center justify-center">
            <Users className="size-4 text-neutral-300" />
          </div>
        )}
      </div>
      <div className="min-w-0 flex-1 space-y-1">
        {views.map((view) => (
          <div key={view.kind} className="flex items-start gap-3">
            <p className="min-w-0 flex-1 break-words text-sm text-neutral-700">
              <span className="font-medium text-neutral-900">{legacy.name}</span>: {view.text}
            </p>
            <div className="flex shrink-0 items-center gap-3">
              <Link
                to={view.href}
                aria-label={`Take a look at ${legacy.name}`}
                className="text-sm font-medium text-theme-primary hover:underline"
              >
                Take a look
              </Link>
              {/* Hides this entry on this device; nothing changes on the server. */}
              <button
                type="button"
                onClick={onNotNow}
                aria-label={`Not now for ${legacy.name}`}
                className="text-sm text-neutral-500 hover:text-neutral-700 hover:underline"
              >
                Not now
              </button>
            </div>
          </div>
        ))}
      </div>
    </li>
  );
}

export default function WaitingCard({
  legacies,
  fallbackFocusId = 'dashboard-my-legacies-heading',
}: {
  legacies: Legacy[] | undefined;
  fallbackFocusId?: string;
}) {
  const headingId = useId();
  const [showAll, setShowAll] = useState(false);
  const { user } = useAuth();
  const userId = user?.id ?? '';
  // Putting an entry away is remembered by putAway; this counter only redraws.
  const [putAwayCount, redraw] = useState(0);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const { legacies: allWaiting, isLoading } = useWaiting(legacies);

  // The "Not now" button just chosen is gone, so keep keyboard focus in the
  // card (or in a stable nearby heading if this was the final entry).
  const waiting = allWaiting.filter((legacy) => !isPutAway(userId, legacy.legacyId, seenOf(legacy)));

  useEffect(() => {
    if (putAwayCount > 0) {
      if (waiting.length > 0) headingRef.current?.focus();
      else document.getElementById(fallbackFocusId)?.focus();
    }
  }, [putAwayCount, waiting.length, fallbackFocusId]);

  if (isLoading) return null;
  if (waiting.length === 0) return null;

  const notNow = (legacy: WaitingLegacy) => {
    putAway(userId, legacy.legacyId, seenOf(legacy));
    redraw((n) => n + 1);
  };

  const shown = showAll ? waiting : waiting.slice(0, FIRST_LEGACIES);

  return (
    <section aria-labelledby={headingId}>
      <Card className="gap-4 border-neutral-200 p-6">
        <div>
          <h2
            id={headingId}
            ref={headingRef}
            tabIndex={-1}
            className="font-serif text-lg font-medium tracking-tight focus:outline-none"
          >
            Gathered from stories
          </h2>
          <p className="mt-1 text-sm text-neutral-600">
            These came up in stories. If they&apos;re familiar, you can say whether they look right.
          </p>
        </div>
        <ul className="space-y-4">
          {shown.map((legacy) => (
            <Entry key={legacy.legacyId} legacy={legacy} onNotNow={() => notNow(legacy)} />
          ))}
        </ul>
        {waiting.length > FIRST_LEGACIES && (
          <button
            type="button"
            aria-expanded={showAll}
            onClick={() => setShowAll((expanded) => !expanded)}
            className="self-start text-sm font-medium text-theme-primary hover:underline"
          >
            {showAll ? 'Show fewer' : 'Show more'}
          </button>
        )}
      </Card>
    </section>
  );
}
