import { useState, useMemo } from 'react';
import { AlertCircle, Loader2, MessageSquare, PenLine } from 'lucide-react';
import { Card } from '@/components/ui/card';
import StoryCard from './StoryCard';
import type { StorySummary } from '@/features/story/api/stories';
import { useFavoriteCheck } from '@/features/favorites/hooks/useFavorites';
import { useAuth } from '@/contexts/AuthContext';
import { TELLER_FILTER_COPY } from '@/features/story/components/tellerNameCopy';

type SortOption = 'recent' | 'oldest';

interface TellerOption {
  /** `user:<id>` for a member, `person:<id>` for someone without an account. */
  key: string;
  label: string;
}

/** Who told the story, as a filter key: the named teller, else the author. */
function tellerKeyOf(story: StorySummary): string {
  const { teller } = story;
  if (!teller) return `user:${story.author_id}`;
  return teller.user_id ? `user:${teller.user_id}` : `person:${teller.person_id}`;
}

function tellerLabelOf(story: StorySummary): string {
  return story.teller ? story.teller.name : story.author_name;
}

/**
 * Filtering by member M matches `teller.user_id == M`, or no teller and
 * `author_id == M`; a person without an account matches `teller.person_id`
 * (story-told-by design D10). No server parameter is involved.
 */
function matchesTeller(story: StorySummary, key: string): boolean {
  return tellerKeyOf(story) === key;
}

export interface StoriesSectionProps {
  stories: StorySummary[] | undefined;
  storiesLoading: boolean;
  storiesError: Error | null;
  onStoryClick: (storyId: string) => void;
  onAddStory: () => void;
  canAddStory?: boolean;
}

export default function StoriesSection({
  stories,
  storiesLoading,
  storiesError,
  onStoryClick,
  onAddStory,
  canAddStory = true,
}: StoriesSectionProps) {
  const { user } = useAuth();
  const [sortBy, setSortBy] = useState<SortOption>('recent');
  const storyIds = stories?.map(s => s.id) ?? [];
  const { data: favoriteData } = useFavoriteCheck('story', user ? storyIds : []);

  const [tellerFilter, setTellerFilter] = useState('');

  const tellerOptions = useMemo<TellerOption[]>(() => {
    const byKey = new Map<string, string>();
    for (const story of stories ?? []) {
      const key = tellerKeyOf(story);
      if (!byKey.has(key)) byKey.set(key, tellerLabelOf(story));
    }
    return [...byKey.entries()]
      .map(([key, label]) => ({ key, label }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [stories]);

  // A selection whose teller is no longer in the loaded stories filters nothing.
  const activeTeller = tellerOptions.some((o) => o.key === tellerFilter) ? tellerFilter : '';

  const sortedStories = useMemo(() => {
    if (!stories) return [];
    const sorted = stories.filter((s) => !activeTeller || matchesTeller(s, activeTeller));
    if (sortBy === 'oldest') {
      sorted.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
    } else {
      sorted.sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
    }
    return sorted;
  }, [stories, sortBy, activeTeller]);

  return (
    <div className="space-y-5">
      {/* Header with sort */}
      <div className="flex items-center justify-between">
        <h2 className="font-serif text-xl sm:text-[22px] font-semibold text-neutral-900">
          Stories
        </h2>
        <div className="flex items-center gap-4">
          {tellerOptions.length > 1 && (
            <div className="flex items-center gap-2">
              <label htmlFor="teller-filter" className="text-xs text-neutral-400">
                {TELLER_FILTER_COPY.label}
              </label>
              <select
                id="teller-filter"
                value={activeTeller}
                onChange={(e) => setTellerFilter(e.target.value)}
                className="border border-stone-200 rounded-lg px-3 py-1.5 text-[13px] text-neutral-700 bg-white cursor-pointer focus:outline-none focus:ring-1 focus:ring-theme-primary"
              >
                <option value="">{TELLER_FILTER_COPY.everyone}</option>
                {tellerOptions.map((option) => (
                  <option key={option.key} value={option.key}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          )}
          <div className="flex items-center gap-2">
            <span className="text-xs text-neutral-400">Sort by:</span>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortOption)}
              className="border border-stone-200 rounded-lg px-3 py-1.5 text-[13px] text-neutral-700 bg-white cursor-pointer focus:outline-none focus:ring-1 focus:ring-theme-primary"
            >
              <option value="recent">Most Recent</option>
              <option value="oldest">Oldest First</option>
            </select>
          </div>
        </div>
      </div>

      {storiesLoading && (
        <div className="flex items-center justify-center py-12">
          <Loader2 className="size-6 animate-spin text-theme-primary" />
        </div>
      )}

      {storiesError && (
        <Card className="p-6 border-red-200 bg-red-50">
          <div className="flex items-center gap-3 text-red-800">
            <AlertCircle className="size-5" />
            <p>Failed to load stories</p>
          </div>
        </Card>
      )}

      {!storiesLoading && !storiesError && sortedStories.map((story) => (
        <StoryCard
          key={story.id}
          story={story}
          onClick={() => onStoryClick(story.id)}
          isFavorited={favoriteData?.favorites[story.id] ?? false}
        />
      ))}

      {!storiesLoading && !storiesError && stories?.length === 0 && (
        <Card className="p-8 text-center text-neutral-500">
          <MessageSquare className="size-12 mx-auto text-neutral-300 mb-4" />
          <p>No stories yet.</p>
          <p className="text-sm mt-1">Be the first to add a story to this legacy.</p>
        </Card>
      )}

      {/* Share a Memory CTA */}
      {canAddStory && (
        <div
          className="border-2 border-dashed border-stone-300 rounded-xl p-8 text-center cursor-pointer hover:border-theme-accent transition-colors"
          onClick={onAddStory}
        >
          <div className="size-11 rounded-full bg-stone-100 flex items-center justify-center mx-auto mb-3">
            <PenLine className="size-5 text-neutral-500" />
          </div>
          <p className="font-serif text-base font-semibold text-neutral-900">Share a Memory</p>
          <p className="text-[13px] text-neutral-400 mt-1">Write a story or start a conversation with AI</p>
        </div>
      )}
    </div>
  );
}
