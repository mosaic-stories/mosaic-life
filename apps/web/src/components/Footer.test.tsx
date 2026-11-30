import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Footer from './Footer';

function renderFooter() {
  return render(
    <MemoryRouter>
      <Footer />
    </MemoryRouter>
  );
}

describe('Footer', () => {
  it('has no Community or Explore Legacies link', () => {
    renderFooter();

    expect(screen.queryByRole('button', { name: /community/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /community/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/explore legacies/i)).not.toBeInTheDocument();
  });

  it('keeps the remaining Platform links', () => {
    renderFooter();

    expect(screen.getByRole('button', { name: 'Create a Legacy' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'How It Works' })).toBeInTheDocument();
  });
});
