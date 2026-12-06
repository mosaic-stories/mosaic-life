import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import {
  mswPath,
  worldAttachmentWithMediaFixture,
  worldMediaFixture,
  worldPaths,
} from '@/sdk/world/testing';
import AttachedPhotos from './AttachedPhotos';

const ATTACHMENTS = mswPath(worldPaths.storyAttachments);

function renderRow() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <AttachedPhotos legacyId="l1" storyId="s1" />
    </QueryClientProvider>,
  );
}

function respondWith(attachments: ReturnType<typeof worldAttachmentWithMediaFixture>[]) {
  server.use(http.get(ATTACHMENTS, () => HttpResponse.json({ attachments })));
}

const porch = worldAttachmentWithMediaFixture({
  position: 1,
  media: worldMediaFixture({ id: 'm-porch', caption: 'Grandpa on the porch' }),
});
const garden = worldAttachmentWithMediaFixture({
  position: 0,
  role: 'source',
  media: worldMediaFixture({ id: 'm-garden', caption: null, filename: 'IMG_0042.jpg' }),
});

describe('AttachedPhotos', () => {
  it('shows a thumbnail button per photo, in position order', async () => {
    respondWith([porch, garden]);
    renderRow();

    const buttons = await screen.findAllByRole('button');
    expect(buttons).toHaveLength(2);
    expect(buttons[0]).toHaveAccessibleName('View photo');
    expect(buttons[1]).toHaveAccessibleName('View photo: Grandpa on the porch');
    const imgs = document.querySelectorAll('img');
    expect(imgs[0]).toHaveAttribute('src', garden.media.content_path);
    expect(imgs[1]).toHaveAttribute('src', porch.media.content_path);
  });

  it('opens the image larger with its caption, and closes again', async () => {
    const user = userEvent.setup();
    respondWith([porch, garden]);
    renderRow();

    await user.click(await screen.findByRole('button', { name: /grandpa on the porch/i }));

    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Grandpa on the porch');
    expect(screen.getByRole('img', { name: 'Grandpa on the porch' })).toHaveAttribute(
      'src',
      porch.media.content_path,
    );

    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('uses a filename-free fallback when a photo has no caption', async () => {
    const user = userEvent.setup();
    respondWith([garden]);
    renderRow();

    await user.click(await screen.findByRole('button', { name: 'View photo' }));

    const img = await screen.findByRole('img', { name: 'Photo attached to this story' });
    expect(img).toBeInTheDocument();
    expect(screen.getByRole('dialog')).not.toHaveTextContent('IMG_0042');
  });

  it('ignores attachments that are not images', async () => {
    respondWith([
      worldAttachmentWithMediaFixture({
        media: worldMediaFixture({ id: 'm-pdf', content_type: 'application/pdf' }),
      }),
    ]);
    const { container } = renderRow();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing for an empty list', async () => {
    respondWith([]);
    const { container } = renderRow();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing on error', async () => {
    server.use(http.get(ATTACHMENTS, () => HttpResponse.json({ detail: 'nope' }, { status: 500 })));
    const { container } = renderRow();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(container).toBeEmptyDOMElement();
  });
});
