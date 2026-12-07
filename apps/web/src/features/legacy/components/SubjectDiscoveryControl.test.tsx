import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SubjectDiscoveryControl from './SubjectDiscoveryControl';

describe('SubjectDiscoveryControl', () => {
  it('explains that it shares name and years and grants no access', () => {
    render(
      <SubjectDiscoveryControl
        legacyName="Ada Quill"
        visibility="private"
        checked={false}
        onCheckedChange={vi.fn()}
      />
    );

    expect(screen.getByText('Let other families find Ada Quill')).toBeInTheDocument();
    const help = screen.getByText(/name and\s+birth and death years as a possible match/);
    expect(help).toHaveTextContent('They cannot see any stories, photos or files');
    expect(help).toHaveTextContent('do not join this legacy');
    expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'false');
  });

  it('reports a change for a private legacy', async () => {
    const onChange = vi.fn();
    render(
      <SubjectDiscoveryControl
        legacyName="Ada Quill"
        visibility="private"
        checked={false}
        onCheckedChange={onChange}
      />
    );

    await userEvent.click(screen.getByRole('switch', { name: /let other families find/i }));
    expect(onChange).toHaveBeenCalledWith(true);
  });

  it('can be turned off again', async () => {
    const onChange = vi.fn();
    render(
      <SubjectDiscoveryControl
        legacyName="Ada Quill"
        visibility="private"
        checked
        onCheckedChange={onChange}
      />
    );

    const toggle = screen.getByRole('switch');
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    await userEvent.click(toggle);
    expect(onChange).toHaveBeenCalledWith(false);
  });

  it('is shown on and locked for a public legacy', async () => {
    const onChange = vi.fn();
    render(
      <SubjectDiscoveryControl
        legacyName="Ada Quill"
        visibility="public"
        checked={false}
        onCheckedChange={onChange}
      />
    );

    const toggle = screen.getByRole('switch');
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    expect(toggle).toBeDisabled();
    expect(screen.getByText('Public legacies can already be found this way.')).toBeInTheDocument();
    await userEvent.click(toggle);
    expect(onChange).not.toHaveBeenCalled();
  });
});
