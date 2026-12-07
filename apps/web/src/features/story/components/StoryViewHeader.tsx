import type { ComponentType } from 'react';
import StoryByline from '@/components/StoryByline';
import type { StoryTeller } from '@/features/story/api/stories';

interface StoryViewHeaderProps {
  visibilityIcon: ComponentType<{ className?: string }>;
  visibilityLabel: string;
  authorName?: string;
  authorUsername?: string | null;
  authorId?: string | null;
  teller?: StoryTeller | null;
  createdAt?: string;
  associatedLegaciesLabel: string | null;
  title: string;
  hasActiveEvolution?: boolean;
  onResumeDraft?: () => void;
}

export default function StoryViewHeader({
  visibilityIcon: VisibilityIcon,
  visibilityLabel,
  authorName,
  authorUsername,
  authorId,
  teller,
  createdAt,
  associatedLegaciesLabel,
  title,
  hasActiveEvolution = false,
  onResumeDraft,
}: StoryViewHeaderProps) {
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2 text-sm text-neutral-500">
        <VisibilityIcon className="size-4" />
        <span>{visibilityLabel}</span>
        <span className="mx-2">|</span>
        {authorName && (
          <StoryByline
            teller={teller}
            authorName={authorName}
            authorUsername={authorUsername}
            authorId={authorId}
            linkClassName="text-neutral-500"
          />
        )}
        {createdAt && (
          <>
            <span className="mx-2">|</span>
            <span>
              {new Date(createdAt).toLocaleDateString('en-US', {
                month: 'long',
                day: 'numeric',
                year: 'numeric',
              })}
            </span>
          </>
        )}
      </div>
      {associatedLegaciesLabel && (
        <p className="text-sm text-neutral-600">
          About: {associatedLegaciesLabel}
        </p>
      )}
      <h1 className="font-serif text-3xl font-semibold text-neutral-900">{title}</h1>
      {hasActiveEvolution && onResumeDraft && (
        <button
          type="button"
          onClick={onResumeDraft}
          className="text-sm text-theme-primary hover:underline"
        >
          You have an unfinished draft — continue editing
        </button>
      )}
    </div>
  );
}
