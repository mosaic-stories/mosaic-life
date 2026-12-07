import { Globe, Lock } from 'lucide-react';
import type { StorySummary } from '@/features/story/api/stories';
import { getStoryDisplayTitle } from '@/features/story/utils/displayTitle';
import FavoriteButton from '@/features/favorites/components/FavoriteButton';
import StoryEngagementStats from '@/features/story-responses/components/StoryEngagementStats';
import StoryByline from '@/components/StoryByline';

export interface StoryCardProps {
  story: StorySummary;
  onClick?: () => void;
  isFavorited?: boolean;
  /**
   * When set the card cannot be opened from here: it renders non-interactive
   * (no pointer, `aria-disabled`, `onClick` ignored) with this quiet note.
   */
  unavailableNote?: string;
}

export default function StoryCard({
  story,
  onClick,
  isFavorited = false,
  unavailableNote,
}: StoryCardProps) {
  const formattedDate = new Date(story.created_at).toLocaleDateString('en-US', {
    month: 'long',
    day: 'numeric',
    year: 'numeric',
  });

  const visibilityLabel =
    story.visibility === 'public' ? 'Public' :
    story.visibility === 'personal' ? 'Personal' : 'Members only';

  return (
    <div
      className={
        unavailableNote
          ? 'rounded-xl border border-stone-200 bg-white overflow-hidden'
          : 'rounded-xl border border-stone-200 bg-white hover:-translate-y-0.5 hover:shadow-lg transition-all duration-300 cursor-pointer overflow-hidden'
      }
      onClick={unavailableNote ? undefined : onClick}
      aria-disabled={unavailableNote ? true : undefined}
    >
      <div className="p-5">
        {/* Title + favorite */}
        <div className="flex items-start justify-between gap-2 mb-2">
          <h3 className="font-serif text-[17px] font-semibold text-neutral-900 leading-snug line-clamp-2">
            {getStoryDisplayTitle(story.title, story.created_at)}
          </h3>
          {!story.shared_from && (
            <FavoriteButton
              entityType="story"
              entityId={story.id}
              isFavorited={isFavorited}
              favoriteCount={story.favorite_count}
            />
          )}
        </div>

        {/* Content preview */}
        {story.content_preview && (
          <p className="text-sm text-neutral-500 line-clamp-3 leading-relaxed">
            {story.content_preview}
          </p>
        )}

        {/* Status badges + engagement stats */}
        <div className="flex items-center justify-between gap-2 mt-3">
          <div className="flex gap-1.5">
            {story.status === 'draft' && (
              <span className="inline-flex items-center rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">
                Draft
              </span>
            )}
          </div>
          <StoryEngagementStats
            responseCount={story.response_count}
            reactionHeartCount={story.reaction_heart_count}
            reactionCandleCount={story.reaction_candle_count}
            reactionSmileCount={story.reaction_smile_count}
          />
        </div>
        {unavailableNote && (
          <p className="mt-2 text-xs italic text-neutral-400" data-testid="story-card-unavailable-note">
            {unavailableNote}
          </p>
        )}
      </div>

      {/* Footer */}
      <div className="border-t border-stone-100 px-5 py-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <StoryByline
            teller={story.teller}
            authorName={story.author_name}
            authorUsername={story.author_username}
            authorId={story.author_id}
            authorAvatarUrl={story.author_avatar_url}
            showAvatar
            className="text-xs text-neutral-500"
            linkClassName="text-xs text-neutral-500"
          />
        </div>
        <div className="flex items-center gap-3">
          <span className="text-[11px] text-neutral-400 flex items-center gap-1">
            {story.visibility === 'public' ? <Globe size={11} /> : <Lock size={11} />}
            {visibilityLabel}
          </span>
          <span className="text-[11px] text-neutral-400">{formattedDate}</span>
        </div>
      </div>
    </div>
  );
}
