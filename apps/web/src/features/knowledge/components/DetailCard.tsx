import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Card } from '@/components/ui/card';
import type { Detail, DetailStory } from '@/features/knowledge/selectors';

export interface DetailCardProps {
  node: Detail;
  legacyId: string;
  /** Slot for review controls (added by the review work). */
  actions?: ReactNode;
  /** Gathered since the member last opened the section: a small "New" tag, no count. */
  isNew?: boolean;
}

function StoryLinks({
  legacyId,
  stories,
}: {
  legacyId: string;
  stories: DetailStory[];
}) {
  return (
    <>
      {stories.map((story, index) => (
        <span key={story.id}>
          {index > 0 && ', '}
          <Link
            to={`/legacy/${legacyId}/story/${story.id}`}
            className="text-theme-primary hover:underline"
          >
            {story.title}
          </Link>
        </span>
      ))}
    </>
  );
}

export default function DetailCard({ node, legacyId, actions, isNew = false }: DetailCardProps) {
  const { notes, stories } = node;

  return (
    <Card
      id={`detail-card-${node.id}`}
      tabIndex={-1}
      className="p-4 focus:outline-none"
      data-testid="detail-card"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2">
            <h4 className="font-serif text-base font-semibold text-neutral-900">{node.name}</h4>
            {isNew && (
              <span className="rounded-md bg-stone-100 px-1.5 py-px text-[11px] font-medium text-stone-600">
                New
              </span>
            )}
          </div>
          {notes.length > 0 && (
            <ul className="text-[13px] text-neutral-600">
              {notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          )}
          <p className="text-xs text-neutral-500">
            {node.status === 'confirmed' ? (
              <>
                Confirmed by {node.confirmedBy.join(', ') || 'a member'}
                {stories.length > 0 && (
                  <>
                    {' · From '}
                    <StoryLinks legacyId={legacyId} stories={stories} />
                  </>
                )}
              </>
            ) : (
              <>
                Suggested from <StoryLinks legacyId={legacyId} stories={stories} />
              </>
            )}
          </p>
        </div>
        {actions && <div className="shrink-0">{actions}</div>}
      </div>
    </Card>
  );
}
