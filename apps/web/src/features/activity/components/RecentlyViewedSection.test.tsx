import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import RecentlyViewedSection from './RecentlyViewedSection';
import type { EnrichedRecentItemsResponse } from '../api/activity';

const mocks = vi.hoisted(() => ({ data: undefined as unknown }));

vi.mock('../hooks/useActivity', () => ({
  useRecentlyViewed: () => ({ data: mocks.data, isLoading: false, isError: false }),
}));

function renderSection(entity: Record<string, unknown>) {
  mocks.data = {
    items: [
      {
        entity_type: 'story',
        entity_id: 'story-1',
        last_action: 'viewed',
        last_activity_at: '2026-03-09T10:00:00Z',
        metadata: null,
        entity: {
          title: 'Sunday Supper',
          legacy_id: 'legacy-1',
          legacy_name: 'Margaret Chen',
          author_name: 'Joe',
          author_username: 'joe-x1y2',
          ...entity,
        },
      },
    ],
    tracking_enabled: true,
  } as EnrichedRecentItemsResponse;
  return render(
    <MemoryRouter>
      <RecentlyViewedSection entityType="story" title="Recent" description="d" />
    </MemoryRouter>,
  );
}

describe('RecentlyViewedSection story byline', () => {
  it('names only the author without a teller', () => {
    renderSection({ teller: null });

    expect(screen.getByTestId('story-byline')).toHaveTextContent('by Joe');
    expect(screen.getAllByText('Joe')).toHaveLength(1);
  });

  it('shows "Told by {teller} · added by {author}" with the author once', () => {
    renderSection({ teller: { person_id: 'p1', kind: 'subject', name: 'Margaret Chen' } });

    expect(screen.getByTestId('story-byline')).toHaveTextContent(
      'Told by Margaret Chen · added by Joe',
    );
    expect(screen.getAllByText('Joe')).toHaveLength(1);
  });

  it('drops the teller when it is the author', () => {
    renderSection({
      author_id: 'user-1',
      teller: { person_id: 'p9', kind: 'member', name: 'Joe H.', user_id: 'user-1', username: 'other-handle' },
    });

    expect(screen.getByTestId('story-byline')).toHaveTextContent('by Joe');
    expect(screen.getByTestId('story-byline')).not.toHaveTextContent(/told by/i);
  });
});

describe('RecentlyViewedSection story without a legacy', () => {
  it('renders non-interactive with a note instead of a no-op button', () => {
    renderSection({ legacy_id: null });

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('Open from a legacy you belong to')).toBeInTheDocument();
    expect(screen.getByText('Sunday Supper').closest('[aria-disabled]')).toHaveAttribute(
      'aria-disabled',
      'true',
    );
  });

  it('stays a button when a legacy is known', () => {
    renderSection({});

    expect(screen.getByRole('button')).toBeInTheDocument();
    expect(screen.queryByText('Open from a legacy you belong to')).not.toBeInTheDocument();
  });
});
