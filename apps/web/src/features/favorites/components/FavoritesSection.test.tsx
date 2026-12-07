import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import FavoritesSection from './FavoritesSection';

const mocks = vi.hoisted(() => ({
  navigate: vi.fn(),
  items: [] as unknown[],
}));

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return { ...actual, useNavigate: () => mocks.navigate };
});

vi.mock('../hooks/useFavorites', () => ({
  useMyFavorites: () => ({
    data: { items: mocks.items, total: mocks.items.length },
    isLoading: false,
  }),
}));

function story(entity: Record<string, unknown>) {
  return {
    id: 'fav-1',
    entity_type: 'story',
    entity_id: 'story-1',
    created_at: '2026-03-09T10:00:00Z',
    entity: { title: 'Sunday Supper', ...entity },
  };
}

describe('FavoritesSection', () => {
  beforeEach(() => mocks.navigate.mockReset());

  it('opens a story favorite through its legacy', async () => {
    mocks.items = [story({ legacy_id: 'legacy-1' })];
    render(<MemoryRouter><FavoritesSection /></MemoryRouter>);

    await userEvent.click(screen.getByRole('button', { name: /sunday supper/i }));
    expect(mocks.navigate).toHaveBeenCalledWith('/legacy/legacy-1/story/story-1');
  });

  it('renders a story favorite with no legacy as non-interactive with a note', async () => {
    mocks.items = [story({ legacy_id: null })];
    render(<MemoryRouter><FavoritesSection /></MemoryRouter>);

    expect(screen.queryByRole('button', { name: /sunday supper/i })).not.toBeInTheDocument();
    expect(screen.getByText('Open from a legacy you belong to')).toBeInTheDocument();
    const card = screen.getByText('Sunday Supper').closest('[aria-disabled]');
    expect(card).toHaveAttribute('aria-disabled', 'true');
    expect(card?.className).not.toMatch(/cursor-pointer/);
    await userEvent.click(screen.getByText('Sunday Supper'));
    expect(mocks.navigate).not.toHaveBeenCalled();
  });

  it('still opens a legacy favorite', async () => {
    mocks.items = [
      { id: 'fav-2', entity_type: 'legacy', entity_id: 'legacy-3', created_at: '2026-03-09T10:00:00Z', entity: { name: 'Margaret Chen' } },
    ];
    render(<MemoryRouter><FavoritesSection /></MemoryRouter>);

    await userEvent.click(screen.getByRole('button', { name: /margaret chen/i }));
    expect(mocks.navigate).toHaveBeenCalledWith('/legacy/legacy-3');
  });
});
