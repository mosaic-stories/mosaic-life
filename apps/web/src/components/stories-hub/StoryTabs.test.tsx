import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import AllStoriesTabContent from './AllStoriesTabContent';
import DraftsTabContent from './DraftsTabContent';

const mocks = vi.hoisted(() => ({
  navigate: vi.fn(),
  legacies: [] as { legacy_id: string; legacy_name: string; role: string; position: number }[],
}));

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return { ...actual, useNavigate: () => mocks.navigate };
});

vi.mock('@/features/story/hooks/useStories', () => ({
  useScopedStories: () => ({
    data: {
      items: [{ id: 'story-1', title: 'Sunday Supper', legacies: mocks.legacies }],
      counts: { all: 1, mine: 1, shared: 0 },
    },
    isLoading: false,
  }),
}));

vi.mock('@/features/favorites/hooks/useFavorites', () => ({
  useFavoriteCheck: () => ({ data: { favorites: {} } }),
}));

vi.mock('@/features/legacy/components/StoryCard', () => ({
  default: ({
    story,
    onClick,
    unavailableNote,
  }: {
    story: { title: string };
    onClick?: () => void;
    unavailableNote?: string;
  }) => (
    <div data-testid="story-card" data-interactive={String(Boolean(onClick))} onClick={onClick}>
      {story.title}
      {unavailableNote && <span>{unavailableNote}</span>}
    </div>
  ),
}));

const NOTE = 'Open from a legacy you belong to';

describe.each([
  ['AllStoriesTabContent', () => <AllStoriesTabContent activeFilter="all" onFilterChange={vi.fn()} />],
  ['DraftsTabContent', () => <DraftsTabContent />],
])('%s', (_name, ui) => {
  beforeEach(() => {
    mocks.navigate.mockReset();
    mocks.legacies = [];
  });

  it('renders a story with no listed legacy as non-interactive with a note', async () => {
    render(<MemoryRouter>{ui()}</MemoryRouter>);

    const card = screen.getByTestId('story-card');
    expect(card).toHaveAttribute('data-interactive', 'false');
    expect(screen.getByText(NOTE)).toBeInTheDocument();
    await userEvent.click(card);
    expect(mocks.navigate).not.toHaveBeenCalled();
  });

  it('opens a story through its first listed legacy', async () => {
    mocks.legacies = [{ legacy_id: 'legacy-1', legacy_name: 'L', role: 'primary', position: 0 }];
    render(<MemoryRouter>{ui()}</MemoryRouter>);

    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId('story-card'));
    expect(mocks.navigate).toHaveBeenCalledWith('/legacy/legacy-1/story/story-1');
  });
});
