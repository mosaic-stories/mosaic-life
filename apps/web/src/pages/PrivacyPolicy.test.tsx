import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { RouterProvider, createMemoryRouter, Outlet } from 'react-router-dom';
import { HelmetProvider } from 'react-helmet-async';

// A visitor with no session. The routing table is real, the shell is not.
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: null, isLoading: false, login: vi.fn(), logout: vi.fn() }),
}));
vi.mock('@/routes/RootLayout', () => ({ default: () => <Outlet /> }));

import { routes } from '@/routes';
import TellerPrivacyHelp from '@/features/story/components/TellerPrivacyHelp';

describe('public /privacy route for a signed-out visitor', () => {
  it('renders without a session, a story link or a redirect', async () => {
    const router = createMemoryRouter(routes, { initialEntries: ['/privacy'] });
    render(
      <HelmetProvider>
        <RouterProvider router={router} />
      </HelmetProvider>,
    );

    const heading = await screen.findByRole('heading', {
      name: /if your name or words are in someone's story/i,
    });
    expect(router.state.location.pathname).toBe('/privacy');
    expect(heading).toBeInTheDocument();

    const section = heading.closest('section') as HTMLElement;
    expect(section).toHaveAttribute('id', 'privacy-requests');

    // The three choices
    expect(within(section).getByText('Correct or remove a byline')).toBeInTheDocument();
    expect(within(section).getByText('Redact words')).toBeInTheDocument();
    expect(within(section).getByText('Withdraw a source')).toBeInTheDocument();

    // The promises
    expect(
      within(section).getByText(/checks privately who you are .* will not confirm or describe anything that is private/i),
    ).toBeInTheDocument();
    expect(within(section).getByText(/other people whose words or work/i)).toBeInTheDocument();
    expect(within(section).getByText(/reply to you privately with the outcome/i)).toBeInTheDocument();
    expect(
      within(section).getByText(/does not give you access to any story and does not change any content/i),
    ).toBeInTheDocument();

    // No account or story link needed
    expect(within(section).getByText(/do not need an account/i)).toBeInTheDocument();
    expect(within(section).getByText(/do not need a link to the story/i)).toBeInTheDocument();

    // The contact is a plain mailto link
    const mail = within(section).getByRole('link', { name: 'support@mosaiclife.me' });
    expect(mail).toHaveAttribute('href', 'mailto:support@mosaiclife.me');
  });
});

describe('TellerPrivacyHelp', () => {
  function renderHelp() {
    const router = createMemoryRouter(
      [{ path: '/', element: <TellerPrivacyHelp /> }],
      { initialEntries: ['/'] },
    );
    render(<RouterProvider router={router} />);
  }

  it('names the three remedies and the private process', () => {
    renderHelp();
    expect(screen.getByText('Correct or remove a byline')).toBeInTheDocument();
    expect(screen.getByText('Redact words')).toBeInTheDocument();
    expect(screen.getByText('Withdraw a source')).toBeInTheDocument();
    expect(screen.getByText(/checks privately who you are/i)).toBeInTheDocument();
    expect(screen.getByText(/does not change any content/i)).toBeInTheDocument();
    expect(screen.getByText(/do not need an account or a story link/i)).toBeInTheDocument();
  });

  it('links to the privacy page section and the support address', () => {
    renderHelp();
    expect(screen.getByRole('link', { name: 'How to ask' })).toHaveAttribute(
      'href',
      '/privacy#privacy-requests',
    );
    expect(screen.getByRole('link', { name: 'support@mosaiclife.me' })).toHaveAttribute(
      'href',
      'mailto:support@mosaiclife.me',
    );
  });
});
