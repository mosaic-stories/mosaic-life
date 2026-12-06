import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import StoriesSection from './StoriesSection';
import type { StorySummary, StoryTeller } from '@/features/story/api/stories';
import { TELLER_FILTER_COPY } from '@/features/story/components/tellerNameCopy';

vi.mock('./StoryCard', () => ({
  default: ({ story }: { story: StorySummary }) => <div data-testid="story-card">{story.title}</div>,
}));

vi.mock('@/features/favorites/hooks/useFavorites', () => ({
  useFavoriteCheck: () => ({ data: undefined }),
}));

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'author-1' } }),
}));

function makeStory(overrides: Partial<StorySummary> & { id: string; title: string }): StorySummary {
  return {
    legacies: [],
    content_preview: '',
    author_id: 'author-1',
    author_name: 'Alice Author',
    author_username: 'alice',
    author_avatar_url: null,
    teller: null,
    visibility: 'private',
    status: 'published',
    shared_from: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    favorite_count: 0,
    response_count: 0,
    reaction_heart_count: 0,
    reaction_candle_count: 0,
    reaction_smile_count: 0,
    ...overrides,
  };
}

const memberTeller: StoryTeller = {
  person_id: 'person-bob',
  kind: 'member',
  name: 'Bob Member',
  user_id: 'bob-1',
  username: 'bob',
};

const personTeller: StoryTeller = {
  person_id: 'person-cara',
  kind: 'person',
  name: 'Cara Cousin',
  user_id: null,
  username: null,
};

const stories: StorySummary[] = [
  makeStory({ id: 's1', title: 'Told by the author' }),
  makeStory({ id: 's2', title: 'Told by Bob', teller: memberTeller }),
  makeStory({ id: 's3', title: 'Told by Cara', teller: personTeller }),
  // Bob wrote this one himself, with no teller named.
  makeStory({
    id: 's4',
    title: 'Written by Bob',
    author_id: 'bob-1',
    author_name: 'Bob Member',
    author_username: 'bob',
  }),
];

function renderSection(items: StorySummary[] = stories) {
  render(
    <StoriesSection
      stories={items}
      storiesLoading={false}
      storiesError={null}
      onStoryClick={vi.fn()}
      onAddStory={vi.fn()}
    />,
  );
}

function shownTitles(): string[] {
  return screen.getAllByTestId('story-card').map((el) => el.textContent ?? '');
}

describe('StoriesSection told-by filter', () => {
  it('lists each teller present in the loaded stories once, plus Everyone', () => {
    renderSection();

    const select = screen.getByLabelText(TELLER_FILTER_COPY.label);
    const labels = Array.from(select.querySelectorAll('option')).map((o) => o.textContent);
    expect(labels).toEqual([
      TELLER_FILTER_COPY.everyone,
      'Alice Author',
      'Bob Member',
      'Cara Cousin',
    ]);
    expect(shownTitles()).toHaveLength(4);
  });

  it('filtering by a member matches their teller stories and the ones they wrote with no teller', async () => {
    const user = userEvent.setup();
    renderSection();

    await user.selectOptions(screen.getByLabelText(TELLER_FILTER_COPY.label), 'Bob Member');

    expect(shownTitles().sort()).toEqual(['Told by Bob', 'Written by Bob']);
  });

  it('does not match a story the member authored when someone else is named teller', async () => {
    const user = userEvent.setup();
    renderSection([
      ...stories,
      makeStory({
        id: 's5',
        title: 'Bob added, Cara told',
        author_id: 'bob-1',
        author_name: 'Bob Member',
        teller: personTeller,
      }),
    ]);

    await user.selectOptions(screen.getByLabelText(TELLER_FILTER_COPY.label), 'Bob Member');

    expect(shownTitles()).not.toContain('Bob added, Cara told');
  });

  it('filtering by a person without an account matches their person id', async () => {
    const user = userEvent.setup();
    renderSection();

    await user.selectOptions(screen.getByLabelText(TELLER_FILTER_COPY.label), 'Cara Cousin');

    expect(shownTitles()).toEqual(['Told by Cara']);
  });

  it('shows every story again when Everyone is chosen', async () => {
    const user = userEvent.setup();
    renderSection();
    const select = screen.getByLabelText(TELLER_FILTER_COPY.label);

    await user.selectOptions(select, 'Cara Cousin');
    expect(shownTitles()).toHaveLength(1);

    await user.selectOptions(select, TELLER_FILTER_COPY.everyone);
    expect(shownTitles()).toHaveLength(4);
  });

  it('hides the filter when only one teller is present', () => {
    renderSection([stories[0]]);

    expect(screen.queryByLabelText(TELLER_FILTER_COPY.label)).not.toBeInTheDocument();
  });
});
