import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';

import ProfileHeader from './ProfileHeader';

vi.mock('@/lib/url', () => ({
  rewriteBackendUrlForDev: (value: string) => value,
}));

const baseLegacy = {
  id: 'legacy-1',
  name: 'Test Legacy',
  biography: 'An amazing person',
  birth_date: null,
  death_date: null,
  created_by: 'user-1',
  created_at: '2026-03-09T00:00:00Z',
  updated_at: '2026-03-09T00:00:00Z',
  visibility: 'public' as const,
  story_count: 0,
  members: [],
  gender: 'female',
  profile_image_url: null,
};

describe('ProfileHeader', () => {
  it('renders the legacy name and biography in the hero', () => {
    render(
      <MemoryRouter>
        <ProfileHeader
          legacy={baseLegacy}
          dates="1957 – 2025"
          legacyId="legacy-1"
          isAuthenticated={true}
          onAddStory={() => {}}
          onShare={() => {}}
          onEdit={() => {}}
          onDelete={() => {}}
        />
      </MemoryRouter>
    );

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Test Legacy');
    expect(screen.getByText(/An amazing person/)).toBeInTheDocument();
    expect(screen.getByText('1957 – 2025')).toBeInTheDocument();
  });

  it('shows Public badge for public legacies', () => {
    render(
      <MemoryRouter>
        <ProfileHeader
          legacy={baseLegacy}
          dates=""
          legacyId="legacy-1"
          isAuthenticated={false}
          onAddStory={() => {}}
          onShare={() => {}}
          onEdit={() => {}}
          onDelete={() => {}}
        />
      </MemoryRouter>
    );

    expect(screen.getByText('Public')).toBeInTheDocument();
  });

  it('hides action buttons when not authenticated', () => {
    render(
      <MemoryRouter>
        <ProfileHeader
          legacy={baseLegacy}
          dates=""
          legacyId="legacy-1"
          isAuthenticated={false}
          onAddStory={() => {}}
          onShare={() => {}}
          onEdit={() => {}}
          onDelete={() => {}}
        />
      </MemoryRouter>
    );

    expect(screen.queryByText('Add Story')).not.toBeInTheDocument();
  });

  it('renders breadcrumb navigation', () => {
    render(
      <MemoryRouter>
        <ProfileHeader
          legacy={baseLegacy}
          dates=""
          legacyId="legacy-1"
          isAuthenticated={false}
          onAddStory={() => {}}
          onShare={() => {}}
          onEdit={() => {}}
          onDelete={() => {}}
        />
      </MemoryRouter>
    );

    expect(screen.getByText('Home')).toBeInTheDocument();
    expect(screen.getByText('Legacies')).toBeInTheDocument();
  });

  it('replaces Add Story with Request Access for authenticated non-members', () => {
    render(
      <MemoryRouter>
        <ProfileHeader
          legacy={baseLegacy}
          dates=""
          legacyId="legacy-1"
          isAuthenticated={true}
          canAddStory={false}
          canRequestAccess={true}
          onAddStory={() => {}}
          onRequestAccess={() => {}}
          onShare={() => {}}
          onEdit={() => {}}
          onDelete={() => {}}
        />
      </MemoryRouter>
    );

    expect(screen.getByText('Request Access')).toBeInTheDocument();
    expect(screen.queryByText('Add Story')).not.toBeInTheDocument();
  });

  it('hides the legacy management menu when the viewer cannot manage the legacy', () => {
    render(
      <MemoryRouter>
        <ProfileHeader
          legacy={baseLegacy}
          dates=""
          legacyId="legacy-1"
          isAuthenticated={true}
          canManageLegacy={false}
          onAddStory={() => {}}
          onShare={() => {}}
          onEdit={() => {}}
          onDelete={() => {}}
        />
      </MemoryRouter>
    );

    expect(screen.queryByRole('button', { name: /edit legacy/i })).not.toBeInTheDocument();
    expect(screen.queryByText('Edit Legacy')).not.toBeInTheDocument();
    expect(screen.queryByText('Delete Legacy')).not.toBeInTheDocument();
  });
  describe('Add Story menu', () => {
    function renderHeader(props: { canAddStory?: boolean; canCapture?: boolean }, onAddStory = vi.fn()) {
      render(
        <MemoryRouter>
          <ProfileHeader
            legacy={baseLegacy}
            dates=""
            legacyId="legacy-1"
            isAuthenticated={true}
            onAddStory={onAddStory}
            onShare={() => {}}
            onEdit={() => {}}
            onDelete={() => {}}
            {...props}
          />
        </MemoryRouter>
      );
      return onAddStory;
    }

    it('offers two items to an advocate and above', async () => {
      const user = userEvent.setup();
      const onAddStory = renderHeader({ canAddStory: true, canCapture: true });

      await user.click(screen.getByRole('button', { name: /add story/i }));
      expect(screen.getByRole('menuitem', { name: /add a letter or page/i })).toHaveAttribute(
        'href',
        '/legacy/legacy-1/capture/page'
      );
      await user.click(screen.getByRole('menuitem', { name: /write a story/i }));
      expect(onAddStory).toHaveBeenCalledTimes(1);
    });

    it('keeps the plain button, with no letter entry, for an admirer', async () => {
      const user = userEvent.setup();
      const onAddStory = renderHeader({ canAddStory: true, canCapture: false });

      await user.click(screen.getByRole('button', { name: /add story/i }));
      expect(onAddStory).toHaveBeenCalledTimes(1);
      expect(screen.queryByText('Add a letter or page')).not.toBeInTheDocument();
      expect(screen.queryByRole('menuitem')).not.toBeInTheDocument();
    });

    it('shows no entry at all when the viewer cannot add stories', () => {
      renderHeader({ canAddStory: false, canCapture: true });
      expect(screen.queryByRole('button', { name: /add story/i })).not.toBeInTheDocument();
    });
  });
});
