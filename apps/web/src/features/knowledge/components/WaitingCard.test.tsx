import { describe, it, expect, vi, beforeEach } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { WaitingLegacy } from '../hooks/useWaiting';

// A new user per test: what was put away is remembered for the page session.
const auth = { user: { id: 'user-0', email: 'me@test.com' } };
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => auth }));
let users = 0;

const state: { legacies: WaitingLegacy[]; isLoading: boolean } = { legacies: [], isLoading: false };
vi.mock('../hooks/useWaiting', () => ({ useWaiting: () => state }));

import WaitingCard from './WaitingCard';

function entry(
  id: string,
  names: string[],
  { count = names.length, image = `https://img.test/${id}.png`, newestAt = '2026-11-20T00:00:00Z' } = {},
): WaitingLegacy {
  return {
    legacyId: id,
    name: `Legacy ${id}`,
    profileImageId: image ? `img-${id}` : null,
    profileImageUrl: image || null,
    newestAt,
    items: [
      {
        kind: 'details',
        count,
        newestAt,
        sample: names.map((name, i) => ({ id: `${id}-${i}`, type: 'person', name })),
      },
    ],
  };
}

function renderCard() {
  return render(
    <MemoryRouter>
      <WaitingCard legacies={[]} />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  auth.user = { id: `user-${++users}`, email: 'me@test.com' };
  localStorage.clear();
  state.legacies = [];
  state.isLoading = false;
});

describe('WaitingCard', () => {
  it('renders nothing while loading, on failure, or when nothing is waiting', () => {
    state.isLoading = true;
    state.legacies = [entry('a', ['Aunt Rose'])];
    expect(renderCard().container).toBeEmptyDOMElement();

    // Every request failed: the hook returns no legacies.
    state.isLoading = false;
    state.legacies = [];
    expect(renderCard().container).toBeEmptyDOMElement();
  });

  it('is a labelled section with the approved heading and line', () => {
    state.legacies = [entry('a', ['Aunt Rose'])];
    renderCard();
    const section = screen.getByRole('region', { name: 'Gathered from stories' });
    expect(within(section).getByRole('heading', { name: 'Gathered from stories' })).toBeInTheDocument();
    expect(
      within(section).getByText("These came up in stories. If they're familiar, you can say whether they look right."),
    ).toBeInTheDocument();
  });

  it('shows the legacy picture and name with its detail names', () => {
    state.legacies = [entry('a', ['Aunt Rose', 'the lake house'], { count: 2 })];
    renderCard();
    // Decorative: the name is written beside it, so it has no accessible name of its own.
    const img = document.querySelector('img');
    expect(img).toHaveAttribute('src', 'https://img.test/a.png');
    expect(img).toHaveAttribute('alt', '');
    expect(screen.getByText('Legacy a')).toBeInTheDocument();
    expect(screen.getByText(/Aunt Rose and the lake house$/)).toBeInTheDocument();
  });

  it('shows no picture element when the legacy has none', () => {
    state.legacies = [entry('a', ['Aunt Rose'], { image: '' })];
    renderCard();
    expect(document.querySelector('img')).not.toBeInTheDocument();
  });

  it.each([
    [['Aunt Rose'], 1, 'Aunt Rose'],
    [['Aunt Rose', 'Uncle Bo'], 2, 'Aunt Rose and Uncle Bo'],
    [['Aunt Rose', 'Uncle Bo', 'the lake house'], 3, 'Aunt Rose, Uncle Bo and the lake house'],
    [['Aunt Rose'], 5, 'Aunt Rose and others'],
    [['Aunt Rose', 'Uncle Bo'], 5, 'Aunt Rose, Uncle Bo and others'],
    [['Aunt Rose', 'Uncle Bo', 'the lake house'], 7, 'Aunt Rose, Uncle Bo, the lake house and others'],
  ])('joins %j with count %i as "%s"', (names, count, expected) => {
    state.legacies = [entry('a', names, { count })];
    renderCard();
    expect(screen.getByText(`Legacy a`).parentElement?.textContent).toBe(`Legacy a: ${expected}`);
  });

  it('shows names as they come, without changing their case', () => {
    state.legacies = [entry('a', ['the lake house', 'AUNT rose'])];
    renderCard();
    expect(screen.getByText(/the lake house and AUNT rose/)).toBeInTheDocument();
  });

  it('links "Take a look" to the legacy People & Places, named for its legacy', () => {
    state.legacies = [entry('a', ['Aunt Rose']), entry('b', ['Uncle Bo'])];
    renderCard();
    const link = screen.getByRole('link', { name: 'Take a look at Legacy a' });
    expect(link).toHaveAttribute('href', '/legacy/a?tab=details&waiting=a-0');
    expect(link).toHaveTextContent('Take a look');
    expect(screen.getByRole('link', { name: 'Take a look at Legacy b' })).toHaveAttribute(
      'href',
      '/legacy/b?tab=details&waiting=b-0',
    );
  });

  it('lists three legacies at first and reveals the rest with "Show more"', async () => {
    state.legacies = ['a', 'b', 'c', 'd', 'e'].map((id) => entry(id, ['Aunt Rose']));
    renderCard();
    expect(screen.getAllByRole('listitem')).toHaveLength(3);
    expect(screen.queryByText('Legacy d')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Show more' }));

    expect(screen.getAllByRole('listitem')).toHaveLength(5);
    expect(screen.getByText('Legacy e')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Show fewer' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it('offers no "Show more" for three legacies or fewer', () => {
    state.legacies = ['a', 'b', 'c'].map((id) => entry(id, ['Aunt Rose']));
    renderCard();
    expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument();
  });

  it('shows no number, and none of the words claim, dispute or entity', async () => {
    state.legacies = ['a', 'b', 'c', 'd'].map((id, i) => entry(id, ['Aunt Rose', 'Uncle Bo'], { count: 7 + i }));
    const { container } = renderCard();
    await userEvent.click(screen.getByRole('button', { name: 'Show more' }));
    // Legacy ids and names here carry no digits, so any digit would come from a count.
    expect(container.textContent).not.toMatch(/\d/);
    expect(container.textContent).not.toMatch(/claim|dispute|entity/i);
    for (const el of container.querySelectorAll('[aria-label]')) {
      expect(el.getAttribute('aria-label')).not.toMatch(/\d|claim|dispute|entity/i);
    }
  });

  describe('"Not now"', () => {
    it('hides an entry at once and keeps it hidden when Overview is opened again', async () => {
      state.legacies = [entry('a', ['Aunt Rose']), entry('b', ['Uncle Bo'])];
      const first = renderCard();
      await userEvent.click(screen.getByRole('button', { name: 'Not now for Legacy a' }));
      expect(screen.queryByText('Legacy a')).not.toBeInTheDocument();
      expect(screen.getByText('Legacy b')).toBeInTheDocument();

      first.unmount();
      renderCard();
      expect(screen.queryByText('Legacy a')).not.toBeInTheDocument();
      expect(screen.getByText('Legacy b')).toBeInTheDocument();
    });

    it('shows the entry again when newer details are gathered, or more of them', async () => {
      state.legacies = [entry('a', ['Aunt Rose'])];
      renderCard();
      await userEvent.click(screen.getByRole('button', { name: 'Not now for Legacy a' }));
      cleanup();

      state.legacies = [entry('a', ['Uncle Bo', 'Aunt Rose'], { newestAt: '2026-11-25T00:00:00Z' })];
      renderCard();
      expect(screen.getByText('Legacy a')).toBeInTheDocument();
      // Put away again at that time with two waiting, then a third arrives.
      await userEvent.click(screen.getByRole('button', { name: 'Not now for Legacy a' }));
      cleanup();

      state.legacies = [entry('a', ['Aunt Rose'], { newestAt: '2026-11-25T00:00:00Z', count: 3 })];
      renderCard();
      expect(screen.getByText('Legacy a')).toBeInTheDocument();
    });

    it('hides the card when the only entry is put away', async () => {
      state.legacies = [entry('a', ['Aunt Rose'])];
      const { container } = renderCard();
      await userEvent.click(screen.getByRole('button', { name: 'Not now for Legacy a' }));
      expect(container).toBeEmptyDOMElement();
    });

    it('counts only the entries still showing when deciding on "Show more"', async () => {
      state.legacies = ['a', 'b', 'c', 'd'].map((id) => entry(id, ['Aunt Rose']));
      renderCard();
      expect(screen.getByRole('button', { name: 'Show more' })).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Not now for Legacy a' }));
      // Three left: the fourth has moved up and nothing more is offered.
      expect(screen.getAllByRole('listitem')).toHaveLength(3);
      expect(screen.getByText('Legacy d')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument();
    });

    it('keeps keyboard focus in the card when an entry is put away', async () => {
      state.legacies = [entry('a', ['Aunt Rose']), entry('b', ['Uncle Bo'])];
      renderCard();
      await userEvent.click(screen.getByRole('button', { name: 'Not now for Legacy a' }));
      expect(screen.getByRole('heading', { name: 'Gathered from stories' })).toHaveFocus();
    });

    it('moves focus to a stable fallback when the final entry is put away', async () => {
      state.legacies = [entry('a', ['Aunt Rose'])];
      const fallback = document.createElement('h2');
      fallback.id = 'dashboard-my-legacies-heading';
      fallback.tabIndex = -1;
      fallback.textContent = 'My Legacies';
      document.body.appendChild(fallback);

      renderCard();
      await userEvent.click(screen.getByRole('button', { name: 'Not now for Legacy a' }));

      expect(fallback).toHaveFocus();
      fallback.remove();
    });

    it('asks nothing of the server and leaves the details alone', async () => {
      const fetchSpy = vi.spyOn(globalThis, 'fetch');
      state.legacies = [entry('a', ['Aunt Rose']), entry('b', ['Uncle Bo'])];
      renderCard();
      await userEvent.click(screen.getByRole('button', { name: 'Not now for Legacy a' }));
      expect(fetchSpy).not.toHaveBeenCalled();
      // The other entry, and the card's own words, are as they were.
      expect(screen.getByRole('link', { name: 'Take a look at Legacy b' })).toBeInTheDocument();
      expect(screen.getByText(/Uncle Bo/)).toBeInTheDocument();
      fetchSpy.mockRestore();
    });

    it('labels each control with its legacy and adds no number', () => {
      state.legacies = [entry('a', ['Aunt Rose'], { count: 9 })];
      const { container } = renderCard();
      expect(screen.getByRole('button', { name: 'Not now for Legacy a' })).toHaveTextContent('Not now');
      expect(container.textContent).not.toMatch(/\d/);
    });
  });
});
