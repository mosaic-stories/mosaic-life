import { ChevronRight, Globe, Lock } from 'lucide-react';
import StoryByline from '@/components/StoryByline';
import FavoriteButton from '@/features/favorites/components/FavoriteButton';
import StoryEngagementStats from '@/features/story-responses/components/StoryEngagementStats';
import type { StorySummary } from '@/features/story/api/stories';
import { getStoryDisplayTitle } from '@/features/story/utils/displayTitle';

export interface StoryCardListProps {
  story: StorySummary;
  onClick?: () => void;
  isFavorited?: boolean;
  /**
   * When set the row cannot be opened from here: it renders non-interactive
   * (no pointer or hover, `aria-disabled`, `onClick` ignored) with this note.
   */
  unavailableNote?: string;
}

export default function StoryCardList({
  story,
  onClick,
  isFavorited = false,
  unavailableNote,
}: StoryCardListProps) {
  const formattedDate = new Date(story.created_at).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
  });

  return (
    <div
      className={
        unavailableNote
          ? 'flex items-start gap-4 px-5 py-4 border-b border-stone-100'
          : 'flex items-start gap-4 px-5 py-4 border-b border-stone-100 hover:bg-stone-50 transition-colors cursor-pointer'
      }
      onClick={unavailableNote ? undefined : onClick}
      aria-disabled={unavailableNote ? true : undefined}
    >
      <div
        className={`w-[3px] min-h-[48px] rounded-full self-stretch ${isFavorited ? 'bg-red-400' : 'bg-stone-300'}`}
      />

      <div className="size-10 rounded-full bg-stone-100 flex items-center justify-center shrink-0">
        <span className="text-sm text-stone-400 font-medium">
          {story.legacies[0]?.legacy_name?.[0] ?? '?'}
        </span>
      </div>

      <div className="flex-1 min-w-0">
        <h3 className="font-serif text-base font-semibold text-neutral-900 truncate">{getStoryDisplayTitle(story.title, story.created_at)}</h3>
        <div className="text-xs text-neutral-400 mt-0.5">
          {story.legacies[0]?.legacy_name ?? 'Unknown'} ·{' '}
          <StoryByline
            teller={story.teller}
            authorName={story.author_name}
            authorUsername={story.author_username}
            authorId={story.author_id}
          />{' '}
          · {formattedDate}
        </div>
        {story.content_preview && (
          <p className="text-sm text-neutral-500 truncate mt-1">{story.content_preview}</p>
        )}
        {unavailableNote && (
          <p className="mt-1 text-xs italic text-neutral-400" data-testid="story-card-unavailable-note">
            {unavailableNote}
          </p>
        )}
        <StoryEngagementStats
          className="mt-1.5"
          responseCount={story.response_count}
          reactionHeartCount={story.reaction_heart_count}
          reactionCandleCount={story.reaction_candle_count}
          reactionSmileCount={story.reaction_smile_count}
        />
      </div>

      <div className="flex items-center gap-3 shrink-0 pt-1">
        <span className="text-xs text-neutral-400 flex items-center gap-1">
          {story.visibility === 'public' ? <Globe className="size-3" /> : <Lock className="size-3" />}
        </span>
        {!story.shared_from && (
          <FavoriteButton
            entityType="story"
            entityId={story.id}
            isFavorited={isFavorited}
            favoriteCount={story.favorite_count}
          />
        )}
        {!unavailableNote && <ChevronRight className="size-4 text-neutral-300" />}
      </div>
    </div>
  );
}
