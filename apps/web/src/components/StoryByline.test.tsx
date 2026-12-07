import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import StoryByline from './StoryByline';
import type { StoryTeller } from '@/features/story/api/stories';

const base = {
  authorName: 'Joe Hewitt',
  authorUsername: 'joe-x1y2',
  authorId: 'user-1',
};

function renderByline(teller: StoryTeller | null | undefined, extra = {}) {
  return render(
    <MemoryRouter>
      <StoryByline {...base} teller={teller} {...extra} />
    </MemoryRouter>,
  );
}

describe('StoryByline', () => {
  it('names the author alone when there is no teller', () => {
    renderByline(null);

    const byline = screen.getByTestId('story-byline');
    expect(byline).toHaveTextContent('Joe Hewitt');
    expect(byline).not.toHaveTextContent(/told by/i);
    expect(screen.getByRole('link', { name: 'Joe Hewitt' })).toHaveAttribute('href', '/u/joe-x1y2');
  });

  it('puts a prefix before the author when there is no teller', () => {
    renderByline(undefined, { authorOnlyPrefix: 'by' });

    expect(screen.getByTestId('story-byline')).toHaveTextContent('by Joe Hewitt');
  });

  it('links a member teller and names the author after it', () => {
    renderByline({
      person_id: 'p1',
      kind: 'member',
      name: 'Rose Walsh',
      user_id: 'user-2',
      username: 'rose-a1b2',
    });

    expect(screen.getByTestId('story-byline')).toHaveTextContent(
      'Told by Rose Walsh · added by Joe Hewitt',
    );
    expect(screen.getByRole('link', { name: 'Rose Walsh' })).toHaveAttribute('href', '/u/rose-a1b2');
  });

  it('shows a member teller as plain text when no username is known', () => {
    renderByline({ person_id: 'p1', kind: 'member', name: 'Rose Walsh', user_id: 'user-2' });

    expect(screen.getByTestId('story-byline')).toHaveTextContent(
      'Told by Rose Walsh · added by Joe Hewitt',
    );
    expect(screen.queryByRole('link', { name: 'Rose Walsh' })).not.toBeInTheDocument();
  });

  it('links a subject teller who has a linked account', () => {
    renderByline({
      person_id: 'p2',
      kind: 'subject',
      name: 'Margaret Chen',
      user_id: 'user-3',
      username: 'margaret-c3d4',
    });

    expect(screen.getByTestId('story-byline')).toHaveTextContent(
      'Told by Margaret Chen · added by Joe Hewitt',
    );
    expect(screen.getByRole('link', { name: 'Margaret Chen' })).toHaveAttribute(
      'href',
      '/u/margaret-c3d4',
    );
  });

  it('links a person teller who has a linked account', () => {
    renderByline({
      person_id: 'p5',
      kind: 'person',
      name: 'Uncle Ray',
      user_id: 'user-5',
      username: 'ray-e5f6',
    });

    expect(screen.getByRole('link', { name: 'Uncle Ray' })).toHaveAttribute('href', '/u/ray-e5f6');
  });

  it('shows a subject teller without an account as plain text', () => {
    renderByline({ person_id: 'p2', kind: 'subject', name: 'Margaret Chen' });

    expect(screen.getByTestId('story-byline')).toHaveTextContent(
      'Told by Margaret Chen · added by Joe Hewitt',
    );
    expect(screen.queryByRole('link', { name: 'Margaret Chen' })).not.toBeInTheDocument();
  });

  it('shows a person without an account as plain text', () => {
    renderByline({ person_id: 'p3', kind: 'person', name: 'Uncle Ray', confirmation: 'knows' });

    expect(screen.getByTestId('story-byline')).toHaveTextContent(
      'Told by Uncle Ray · added by Joe Hewitt',
    );
    expect(screen.queryByRole('link', { name: 'Uncle Ray' })).not.toBeInTheDocument();
  });

  it('drops the teller when it is the author', () => {
    renderByline({
      person_id: 'p4',
      kind: 'member',
      name: 'Joe H.',
      user_id: 'user-1',
      username: 'joe-x1y2',
    });

    const byline = screen.getByTestId('story-byline');
    expect(byline).toHaveTextContent('Joe Hewitt');
    expect(byline).not.toHaveTextContent(/told by/i);
    expect(screen.queryByText('Joe H.')).not.toBeInTheDocument();
  });

  it('names the author exactly once, inside the byline', () => {
    renderByline({ person_id: 'p2', kind: 'subject', name: 'Margaret Chen' });

    expect(screen.getAllByText('Joe Hewitt')).toHaveLength(1);
    expect(screen.getByTestId('story-byline')).toContainElement(screen.getByText('Joe Hewitt'));
  });

  it('renders a plain author when no username is known', () => {
    renderByline(null, { authorUsername: null });

    expect(screen.getByText('Joe Hewitt')).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });
});
