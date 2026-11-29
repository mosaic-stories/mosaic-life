import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';

import SectionNav from './SectionNav';

describe('SectionNav', () => {
  it('links the creator name to the public profile when a username is available', () => {
    render(
      <MemoryRouter>
        <SectionNav
          activeSection="stories"
          onSectionChange={vi.fn()}
          creatorName="Jordan Doe"
          creatorUsername="jordan-doe"
        />
      </MemoryRouter>
    );

    const creatorLink = screen.getByRole('link', { name: 'Jordan Doe' });
    expect(creatorLink).toHaveAttribute('href', '/u/jordan-doe');
  });

  it('renders "you" as the profile link text for the current user', () => {
    render(
      <MemoryRouter>
        <SectionNav
          activeSection="stories"
          onSectionChange={vi.fn()}
          creatorName="Jordan Doe"
          creatorUsername="jordan-doe"
          creatorIsCurrentUser={true}
        />
      </MemoryRouter>
    );

    expect(screen.getByText(/Created by/i)).toBeInTheDocument();
    const creatorLink = screen.getByRole('link', { name: 'you' });
    expect(creatorLink).toHaveAttribute('href', '/u/jordan-doe');
    expect(screen.queryByRole('link', { name: 'Jordan Doe' })).not.toBeInTheDocument();
  });

  it('renders plain text when the creator username is unavailable', () => {
    render(
      <MemoryRouter>
        <SectionNav
          activeSection="stories"
          onSectionChange={vi.fn()}
          creatorName="Jordan Doe"
        />
      </MemoryRouter>
    );

    expect(screen.getByText('Jordan Doe')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Jordan Doe' })).not.toBeInTheDocument();
  });

  it('hides the AI Chat tab when AI access is disabled', () => {
    render(
      <MemoryRouter>
        <SectionNav
          activeSection="stories"
          onSectionChange={vi.fn()}
          showAIChat={false}
        />
      </MemoryRouter>
    );

    expect(screen.queryByText('AI Chat')).not.toBeInTheDocument();
    expect(screen.getByText('Stories')).toBeInTheDocument();
  });

  it('hides the People & Places tab unless details are enabled', () => {
    const { rerender } = render(
      <MemoryRouter>
        <SectionNav activeSection="stories" onSectionChange={vi.fn()} />
      </MemoryRouter>
    );

    expect(screen.queryByText('People & Places')).not.toBeInTheDocument();

    rerender(
      <MemoryRouter>
        <SectionNav activeSection="stories" onSectionChange={vi.fn()} showDetails />
      </MemoryRouter>
    );

    expect(screen.getByText('People & Places')).toBeInTheDocument();
  });

  it('switches to the details section when its tab is clicked', async () => {
    const user = userEvent.setup();
    const onSectionChange = vi.fn();

    render(
      <MemoryRouter>
        <SectionNav activeSection="stories" onSectionChange={onSectionChange} showDetails />
      </MemoryRouter>
    );

    await user.click(screen.getByRole('button', { name: /People & Places/ }));

    expect(onSectionChange).toHaveBeenCalledWith('details');
  });

  it('keeps the members control clickable', async () => {
    const user = userEvent.setup();
    const onMembersClick = vi.fn();

    render(
      <MemoryRouter>
        <SectionNav
          activeSection="stories"
          onSectionChange={vi.fn()}
          memberCount={2}
          onMembersClick={onMembersClick}
        />
      </MemoryRouter>
    );

    await user.click(screen.getByRole('button', { name: /2 members/i }));

    expect(onMembersClick).toHaveBeenCalledTimes(1);
  });

  it('marks nothing on the People & Places tab: no count, badge or "New"', () => {
    render(
      <MemoryRouter>
        <SectionNav activeSection="stories" onSectionChange={vi.fn()} showDetails storyCount={3} />
      </MemoryRouter>
    );

    const tab = screen.getByRole('button', { name: /People & Places/ });
    expect(tab.textContent).toBe('People & Places');
    expect(tab.querySelector('[class*="rounded-md"]')).toBeNull();
    expect(tab.getAttribute('aria-label')).toBeNull();
  });
});
