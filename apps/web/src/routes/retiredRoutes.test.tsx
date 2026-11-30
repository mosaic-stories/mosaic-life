import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { RouterProvider, createMemoryRouter, Outlet } from 'react-router-dom';

let mockUser: { id: string; name: string; email: string } | null = null;
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: mockUser, isLoading: false, login: vi.fn(), logout: vi.fn() }),
}));

// Heavy shell and pages are replaced with markers; the routing table is real.
vi.mock('./RootLayout', () => ({ default: () => <Outlet /> }));
vi.mock('./MyMosaicLayout', () => ({ default: () => <Outlet /> }));
vi.mock('@/pages/DashboardPage', () => ({
  default: () => <div data-testid="overview-page" />,
}));
vi.mock('@/pages/PublicHomePage', () => ({
  default: () => <div data-testid="public-home-page" />,
}));

import { routes } from './index';

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(<RouterProvider router={router} />);
  return router;
}

describe('retired routes', () => {
  beforeEach(() => {
    mockUser = null;
  });

  const retiredPaths = ['/community', '/explore', '/explore/people', '/my/personal'];

  it.each(retiredPaths)('sends %s to Overview for a signed-in member', async (path) => {
    mockUser = { id: 'u1', name: 'Member', email: 'member@example.com' };
    const router = renderAt(path);

    expect(await screen.findByTestId('overview-page')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/my/overview');
  });

  it.each(retiredPaths)('sends %s to the public home page for a visitor', async (path) => {
    const router = renderAt(path);

    expect(await screen.findByTestId('public-home-page')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/');
  });
});
