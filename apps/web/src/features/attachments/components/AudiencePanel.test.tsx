import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  worldAudienceFileFixture,
  worldStoryAudienceFixture,
} from '@/sdk/world/testing';
import { AudiencePanel, type AudiencePanelProps } from './AudiencePanel';

const KAREN = '66666666-6666-4666-8666-666666666666';
const PAT = '77777777-7777-4777-8777-777777777777';

function renderPanel(props: Partial<AudiencePanelProps> = {}) {
  const onConfirm = vi.fn();
  render(
    <AudiencePanel
      audience={worldStoryAudienceFixture()}
      isLoading={false}
      isError={false}
      visibility="personal"
      conflict={null}
      onConfirm={onConfirm}
      {...props}
    />,
  );
  return { onConfirm };
}

describe('AudiencePanel', () => {
  it('says only the author can see a private draft', () => {
    renderPanel();
    expect(screen.getByText('Only you can see this')).toBeInTheDocument();
    expect(screen.queryByTestId('audience-summary')).not.toBeInTheDocument();
  });

  it('names the gallery a photo is already in, even on a personal story', () => {
    renderPanel({
      audience: worldStoryAudienceFixture({
        files: [
          worldAudienceFileFixture({
            filename: 'porch.jpg',
            in_gallery: true,
            gallery_audiences: [{ legacy_id: KAREN, legacy_name: 'Karen Ellis' }],
          }),
          worldAudienceFileFixture({ media_id: 'other', filename: 'lake.jpg' }),
        ],
      }),
    });
    const list = screen.getByTestId('gallery-audiences');
    expect(within(list).getAllByRole('listitem')).toHaveLength(1);
    expect(list).toHaveTextContent('porch.jpg');
    expect(list).toHaveTextContent(
      'This photo is already in Karen Ellis’s gallery, so its members can see it.',
    );
    expect(screen.getByText('Only you can see this')).toBeInTheDocument();
  });

  it('says only the gallery members can see another member’s photo', () => {
    renderPanel({
      audience: worldStoryAudienceFixture({
        files: [
          worldAudienceFileFixture({
            filename: 'porch.jpg',
            in_gallery: true,
            owned_by_other: true,
            gallery_audiences: [{ legacy_id: KAREN, legacy_name: 'Karen Ellis' }],
          }),
        ],
      }),
    });
    const list = screen.getByTestId('gallery-audiences');
    expect(list).toHaveTextContent('porch.jpg');
    expect(list).toHaveTextContent('Only members of Karen Ellis can see this photo.');
    expect(list).not.toHaveTextContent('is already in');
  });

  it('joins the galleries of another member’s photo held in two legacies', () => {
    renderPanel({
      audience: worldStoryAudienceFixture({
        files: [
          worldAudienceFileFixture({
            in_gallery: true,
            owned_by_other: true,
            gallery_audiences: [
              { legacy_id: KAREN, legacy_name: 'Karen Ellis' },
              { legacy_id: PAT, legacy_name: 'Pat Doyle' },
            ],
          }),
        ],
      }),
    });
    expect(screen.getByTestId('gallery-audiences')).toHaveTextContent(
      'Only members of Karen Ellis and Pat Doyle can see this photo.',
    );
  });

  it('keeps the usual wording when the photo is the author’s own', () => {
    renderPanel({
      audience: worldStoryAudienceFixture({
        files: [
          worldAudienceFileFixture({
            in_gallery: true,
            owned_by_other: false,
            gallery_audiences: [{ legacy_id: KAREN, legacy_name: 'Karen Ellis' }],
          }),
        ],
      }),
    });
    const list = screen.getByTestId('gallery-audiences');
    expect(list).toHaveTextContent('This photo is already in Karen Ellis’s gallery');
    expect(list).not.toHaveTextContent('Only members of');
  });

  it('lists each legacy, how it is reached, and the whole files before sharing', () => {
    renderPanel({
      visibility: 'private',
      audience: worldStoryAudienceFixture({
        visibility: 'private',
        only_you: false,
        draft: false,
        audiences: [
          { legacy_id: KAREN, legacy_name: 'Karen Ellis', via: 'story_legacy', member_count: 4 },
          {
            legacy_id: PAT,
            legacy_name: 'Pat Doyle',
            via: 'link',
            via_legacy_id: KAREN,
            member_count: 1,
          },
        ],
        files: [worldAudienceFileFixture({ filename: 'porch.jpg', role: 'source' })],
        derived_text: [{ kind: 'transcript', media_id: null }],
      }),
    });
    expect(screen.queryByText('Only you can see this')).not.toBeInTheDocument();
    const who = screen.getByRole('list', { name: 'Who can see this story' });
    expect(who).toHaveTextContent('Karen Ellis · 4 members');
    expect(who).toHaveTextContent('Pat Doyle · 1 member (through a link from Karen Ellis)');
    const files = screen.getByRole('list', { name: 'Files they could open' });
    expect(files).toHaveTextContent('porch.jpg (source)');
    expect(screen.getByRole('list', { name: 'Text made from the files' })).toHaveTextContent(
      'transcript',
    );
  });

  it('does not list audiences while the chosen visibility is personal', () => {
    renderPanel({
      visibility: 'personal',
      audience: worldStoryAudienceFixture({
        audiences: [
          { legacy_id: KAREN, legacy_name: 'Karen Ellis', via: 'story_legacy', member_count: 4 },
        ],
      }),
    });
    expect(screen.queryByTestId('audience-summary')).not.toBeInTheDocument();
  });

  it('shows the refreshed audience with a notice and a Confirm button after a conflict', async () => {
    const user = userEvent.setup();
    const { onConfirm } = renderPanel({
      visibility: 'private',
      audience: worldStoryAudienceFixture({ visibility: 'private' }),
      conflict: worldStoryAudienceFixture({
        visibility: 'private',
        only_you: false,
        draft: false,
        captured: true,
        audiences: [
          { legacy_id: PAT, legacy_name: 'Pat Doyle', via: 'link', via_legacy_id: KAREN, member_count: 2 },
        ],
        audience_version: 'v2',
      }),
    });
    expect(screen.getByRole('alert')).toHaveTextContent(
      'The audience changed. Please look again before sharing.',
    );
    expect(screen.getByRole('list', { name: 'Who can see this story' })).toHaveTextContent('Pat Doyle');
    await user.click(screen.getByRole('button', { name: /confirm/i }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('says it is checking while the preview loads, and quietly when it cannot', () => {
    const { rerender } = render(
      <AudiencePanel
        audience={undefined}
        isLoading
        isError={false}
        visibility="private"
        conflict={null}
        onConfirm={() => undefined}
      />,
    );
    expect(screen.getByText('Checking who can see this…')).toBeInTheDocument();
    rerender(
      <AudiencePanel
        audience={undefined}
        isLoading={false}
        isError
        visibility="private"
        conflict={null}
        onConfirm={() => undefined}
      />,
    );
    expect(screen.getByText('We couldn’t check who can see this just now.')).toBeInTheDocument();
  });
});
