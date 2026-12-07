import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import StoryCard from './StoryCard';
import type { StorySummary } from '@/features/story/api/stories';

vi.mock('@/features/favorites/components/FavoriteButton', () => ({
  default: () => <button type="button">Favorite</button>,
}));

const story: StorySummary = {
  id: 'story-1',
  title: 'A very long story title that should never force its parent hub card wider than the available grid track',
  content_preview: 'Long content preview that should remain inside the card body.',
  status: 'published',
  visibility: 'public',
  created_at: '2025-01-01T00:00:00Z',
  updated_at: '2025-01-01T00:00:00Z',
  author_id: 'user-1',
  author_name: 'Jordan Example',
  author_username: 'jordan-example-x1y2',
  author_avatar_url: null,
  legacies: [
    { legacy_id: 'legacy-1', legacy_name: 'Test Legacy', role: 'primary', position: 0 },
  ],
  favorite_count: 0,
  response_count: 0,
  reaction_heart_count: 0,
  reaction_candle_count: 0,
  reaction_smile_count: 0,
  shared_from: null,
};

describe('StoryCard', () => {
  it('renders title and content preview', () => {
    render(<MemoryRouter><StoryCard story={story} /></MemoryRouter>);

    expect(screen.getByRole('heading', { level: 3 })).toHaveTextContent(/a very long story title/i);
    expect(screen.getByText(/Long content preview/)).toBeInTheDocument();
  });

  it('uses truncation classes for long titles', () => {
    render(<MemoryRouter><StoryCard story={story} /></MemoryRouter>);

    const title = screen.getByRole('heading', { level: 3 });
    expect(title.className).toMatch(/line-clamp/);
  });

  it('shows visibility label and author name', () => {
    render(<MemoryRouter><StoryCard story={story} /></MemoryRouter>);

    expect(screen.getByText('Public')).toBeInTheDocument();
    expect(screen.getByText('Jordan Example')).toBeInTheDocument();
  });

  it('shows Members only for private visibility', () => {
    const privateStory = { ...story, visibility: 'private' as const };
    render(<MemoryRouter><StoryCard story={privateStory} /></MemoryRouter>);

    expect(screen.getByText('Members only')).toBeInTheDocument();
  });

  it('does not render engagement stats when all counts are zero', () => {
    render(<MemoryRouter><StoryCard story={story} /></MemoryRouter>);

    expect(screen.queryByLabelText(/responses$/)).not.toBeInTheDocument();
  });

  it('shows response and reaction counts alongside existing metadata', () => {
    const engagedStory = {
      ...story,
      response_count: 3,
      reaction_heart_count: 5,
      reaction_candle_count: 0,
      reaction_smile_count: 2,
    };
    render(<MemoryRouter><StoryCard story={engagedStory} /></MemoryRouter>);

    expect(screen.getByLabelText('3 responses')).toBeInTheDocument();
    expect(screen.getByLabelText('5 heart reactions')).toBeInTheDocument();
    expect(screen.getByLabelText('2 smile reactions')).toBeInTheDocument();
    expect(screen.queryByLabelText(/candle reactions/)).not.toBeInTheDocument();
  });

  it('puts the author once inside the byline when there is no teller', () => {
    render(<MemoryRouter><StoryCard story={{ ...story, teller: null }} /></MemoryRouter>);

    expect(screen.getAllByText('Jordan Example')).toHaveLength(1);
    expect(screen.getByTestId('story-byline')).toHaveTextContent('Jordan Example');
    expect(screen.queryByText(/told by/i)).not.toBeInTheDocument();
  });

  it('reads "Told by {teller} · added by {author}" and names the author once', () => {
    render(
      <MemoryRouter>
        <StoryCard
          story={{
            ...story,
            teller: { person_id: 'p1', kind: 'subject', name: 'Margaret Chen' },
          }}
        />
      </MemoryRouter>,
    );

    // The avatar fallback adds the author's initials ("JE") before the name.
    expect(screen.getByTestId('story-byline')).toHaveTextContent(
      /^Told by Margaret Chen · added by (JE)?Jordan Example$/,
    );
    expect(screen.getAllByText('Jordan Example')).toHaveLength(1);
  });

  it('drops the teller when it is the author', () => {
    render(
      <MemoryRouter>
        <StoryCard
          story={{
            ...story,
            teller: { person_id: 'p9', kind: 'member', name: 'Jordan', user_id: 'user-1' },
          }}
        />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('story-byline')).toHaveTextContent('Jordan Example');
    expect(screen.queryByText(/told by/i)).not.toBeInTheDocument();
  });

  it('is interactive by default', async () => {
    const onClick = vi.fn();
    const { container } = render(<MemoryRouter><StoryCard story={story} onClick={onClick} /></MemoryRouter>);

    const card = container.firstElementChild as HTMLElement;
    expect(card.className).toMatch(/cursor-pointer/);
    expect(card).not.toHaveAttribute('aria-disabled');
    card.click();
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('is non-interactive with a note when it cannot be opened', () => {
    const onClick = vi.fn();
    const { container } = render(
      <MemoryRouter>
        <StoryCard
          story={{ ...story, legacies: [] }}
          onClick={onClick}
          unavailableNote="Open from a legacy you belong to"
        />
      </MemoryRouter>,
    );

    const card = container.firstElementChild as HTMLElement;
    expect(card).toHaveAttribute('aria-disabled', 'true');
    expect(card.className).not.toMatch(/cursor-pointer|hover:/);
    expect(screen.getByText('Open from a legacy you belong to')).toBeInTheDocument();
    card.click();
    expect(onClick).not.toHaveBeenCalled();
  });
});
