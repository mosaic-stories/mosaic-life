import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import StoryCardList from './StoryCardList';
import type { StorySummary } from '@/features/story/api/stories';

vi.mock('@/features/favorites/components/FavoriteButton', () => ({
  default: () => <button type="button">Favorite</button>,
}));

const story: StorySummary = {
  id: 'story-1',
  title: 'Sunday Supper',
  content_preview: 'A story about family meals.',
  status: 'published',
  visibility: 'public',
  created_at: '2025-01-01T00:00:00Z',
  updated_at: '2025-01-01T00:00:00Z',
  author_id: 'user-1',
  author_name: 'Jordan Example',
  author_username: 'jordan-example-x1y2',
  author_avatar_url: null,
  legacies: [{ legacy_id: 'legacy-1', legacy_name: 'Test Legacy', role: 'primary', position: 0 }],
  favorite_count: 0,
  response_count: 0,
  reaction_heart_count: 0,
  reaction_candle_count: 0,
  reaction_smile_count: 0,
  shared_from: null,
};

describe('StoryCardList', () => {
  it('names the author once when there is no teller', () => {
    render(<MemoryRouter><StoryCardList story={story} /></MemoryRouter>);

    expect(screen.getAllByText('Jordan Example')).toHaveLength(1);
    expect(screen.queryByText(/told by/i)).not.toBeInTheDocument();
  });

  it('shows the teller and the author once, inside the byline', () => {
    render(
      <MemoryRouter>
        <StoryCardList
          story={{ ...story, teller: { person_id: 'p1', kind: 'person', name: 'Uncle Ray' } }}
        />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('story-byline')).toHaveTextContent(
      'Told by Uncle Ray · added by Jordan Example',
    );
    expect(screen.getAllByText('Jordan Example')).toHaveLength(1);
  });
});
