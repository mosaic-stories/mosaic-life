import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Card } from '@/components/ui/card';
import type { KnowledgeNode } from '@/features/knowledge/api/knowledge';
import { identityClaim, relationshipNotes, sourceStories } from './describe';

export interface DetailCardProps {
  node: KnowledgeNode;
  legacyId: string;
  /** Slot for review controls (added by the review work). */
  actions?: ReactNode;
}

function StoryLinks({
  legacyId,
  stories,
}: {
  legacyId: string;
  stories: ReturnType<typeof sourceStories>;
}) {
  return (
    <>
      {stories.map((story, index) => (
        <span key={story.story_id}>
          {index > 0 && ', '}
          <Link
            to={`/legacy/${legacyId}/story/${story.story_id}`}
            className="text-theme-primary hover:underline"
          >
            {story.title}
          </Link>
        </span>
      ))}
    </>
  );
}

export default function DetailCard({ node, legacyId, actions }: DetailCardProps) {
  const identity = identityClaim(node);
  const notes = relationshipNotes(node);
  const stories = sourceStories(node);
  const confirmedBy = identity?.status === 'confirmed' ? (identity.confirmed_by ?? []) : [];

  return (
    <Card className="p-4" data-testid="detail-card">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <h4 className="font-serif text-base font-semibold text-neutral-900">{node.name}</h4>
          {notes.length > 0 && (
            <ul className="text-[13px] text-neutral-600">
              {notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          )}
          <p className="text-xs text-neutral-500">
            {identity?.status === 'confirmed' ? (
              <>
                Confirmed by {confirmedBy.map((member) => member.name).join(', ') || 'a member'}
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
