import { describe, it, expect } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import BottomTabBar from './BottomTabBar';

function renderAt(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <BottomTabBar />
    </MemoryRouter>,
  );
  return within(screen.getByRole('navigation', { name: 'My Mosaic' }));
}

describe('BottomTabBar', () => {
  it('lists the five My Mosaic destinations in order', () => {
    const nav = renderAt('/my/overview');
    const links = nav.getAllByRole('link');
    expect(links.map((l) => [l.textContent, l.getAttribute('href')])).toEqual([
      ['Overview', '/my/overview'],
      ['Legacies', '/my/legacies'],
      ['Stories', '/my/stories'],
      ['Media', '/my/media'],
      ['Conversations', '/my/conversations'],
    ]);
  });

  it('offers no Explore, Community or Personal destination', () => {
    const nav = renderAt('/my/overview');
    expect(nav.queryByRole('link', { name: /explore|community|personal/i })).not.toBeInTheDocument();
    expect(nav.queryByRole('button')).not.toBeInTheDocument();
  });

  it('marks the current destination', () => {
    const nav = renderAt('/my/stories');
    const current = nav.getByRole('link', { name: 'Stories' });
    expect(current).toHaveAttribute('aria-current', 'page');
    expect(current.className).toContain('text-theme-primary');
    expect(nav.getByRole('link', { name: 'Media' })).not.toHaveAttribute('aria-current');
  });

  it('marks no destination outside My Mosaic', () => {
    const nav = renderAt('/legacy/abc');
    for (const link of nav.getAllByRole('link')) {
      expect(link).not.toHaveAttribute('aria-current');
    }
  });
});
