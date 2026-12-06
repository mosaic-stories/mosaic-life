import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { Globe } from 'lucide-react';
import StoryViewHeader from './StoryViewHeader';

function renderHeader(props: Partial<React.ComponentProps<typeof StoryViewHeader>> = {}) {
  return render(
    <MemoryRouter>
      <StoryViewHeader
        visibilityIcon={Globe}
        visibilityLabel="Public"
        authorName="Joe Hewitt"
        authorUsername="joe-x1y2"
        authorId="user-1"
        createdAt="2025-01-01T12:00:00Z"
        associatedLegaciesLabel={null}
        title="Sunday Supper"
        {...props}
      />
    </MemoryRouter>,
  );
}

describe('StoryViewHeader', () => {
  it('names only the author when nobody else told the story', () => {
    renderHeader({ teller: null });

    expect(screen.getByTestId('story-byline')).toHaveTextContent('Joe Hewitt');
    expect(screen.queryByText(/told by/i)).not.toBeInTheDocument();
  });

  it('reads "Told by {teller} · added by {author}" when a teller is named', () => {
    renderHeader({ teller: { person_id: 'p1', kind: 'person', name: 'Rose Walsh' } });

    expect(screen.getByTestId('story-byline')).toHaveTextContent(
      'Told by Rose Walsh · added by Joe Hewitt',
    );
    expect(screen.getAllByText('Joe Hewitt')).toHaveLength(1);
  });
});
