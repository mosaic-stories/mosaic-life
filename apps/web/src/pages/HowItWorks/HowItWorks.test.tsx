import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: null, login: vi.fn(), logout: vi.fn() }),
}));

vi.mock('@/lib/hooks/useAuthModal', () => ({
  useAuthModal: (selector: (s: { open: () => void }) => unknown) =>
    selector({ open: vi.fn() }),
}));

vi.mock('@/components/seo', () => ({
  SEOHead: () => null,
}));

vi.mock('@/components/Footer', () => ({
  default: () => <footer data-testid="footer" />,
}));

import HowItWorks from './index';

function renderPage() {
  return render(
    <MemoryRouter>
      <HowItWorks />
    </MemoryRouter>
  );
}

describe('HowItWorks', () => {
  it('has no Community section, example communities or member counts', () => {
    const { container } = renderPage();

    expect(
      screen.queryByRole('heading', { name: /Community: Connect Without AI/i })
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/Example Communities/i)).not.toBeInTheDocument();
    expect(container.textContent).not.toMatch(/\d+ members/);
  });

  it('does not describe or recommend a Digital Twin persona', () => {
    const { container } = renderPage();

    expect(container.textContent).not.toMatch(/Digital Twin/i);
  });

  it('still describes the remaining personas', () => {
    renderPage();

    expect(screen.getByRole('heading', { name: 'The Reporter' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'The Biographer' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'The Friend' })).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: 'Three Unique Conversation Styles' })
    ).toBeInTheDocument();
  });
});
