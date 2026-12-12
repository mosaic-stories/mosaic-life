import { describe, it, expect } from 'vitest';
import { render, screen, within } from '@testing-library/react';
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

  describe('source pages', () => {
    const DERIVED = mswPath(worldPaths.derivedTexts);
    const pageTwo = worldAttachmentWithMediaFixture({
      position: 1,
      role: 'source',
      media: worldMediaFixture({ id: 'm-page-2' }),
    });
    const pageOne = worldAttachmentWithMediaFixture({
      position: 0,
      role: 'source',
      media: worldMediaFixture({ id: 'm-page-1' }),
    });

    function derived(mediaId: string, text: string) {
      return {
        id: `d-${mediaId}`,
        kind: 'transcription',
        language: 'en',
        text,
        segments: null,
        model: 'm',
        requested_by_user_id: null,
        created_at: '2026-01-01T00:00:00Z',
      };
    }

    it('shows each source page in order with a closed transcription toggle, apart from the photos', async () => {
      respondWith([porch, pageTwo, pageOne]);
      renderRow();

      const pages = await screen.findAllByTestId('source-item');
      expect(pages).toHaveLength(2);
      expect(within(pages[0]!).getByRole('img', { name: 'Page 1' })).toHaveAttribute(
        'src',
        pageOne.media.content_path,
      );
      expect(within(pages[1]!).getByRole('img', { name: 'Page 2' })).toHaveAttribute(
        'src',
        pageTwo.media.content_path,
      );
      const toggles = screen.getAllByRole('button', { name: 'Read the transcription' });
      expect(toggles).toHaveLength(2);
      toggles.forEach((toggle) => expect(toggle).toHaveAttribute('aria-expanded', 'false'));
      // The illustration is still a thumbnail; the pages are not.
      expect(screen.getAllByRole('button', { name: /view photo/i })).toHaveLength(1);
    });

    it('reads one page transcription as plain text when its toggle is opened', async () => {
      const user = userEvent.setup();
      let asked: string[] = [];
      server.use(
        http.get(DERIVED, ({ params }) => {
          asked = [...asked, String(params.media_id)];
          return HttpResponse.json([derived(String(params.media_id), 'Dear Anna,\n<b>not bold</b>')]);
        }),
      );
      respondWith([pageOne, pageTwo]);
      renderRow();

      const [first] = await screen.findAllByRole('button', { name: 'Read the transcription' });
      expect(asked).toEqual([]);
      await user.click(first!);

      const text = await screen.findByTestId('transcription-text');
      expect(text).toHaveTextContent('Dear Anna, <b>not bold</b>');
      expect(text.querySelector('b')).toBeNull();
      expect(first).toHaveAttribute('aria-expanded', 'true');
      expect(asked).toEqual(['m-page-1']);
    });

    it('does not make a list of pages when a story has only photos', async () => {
      respondWith([porch]);
      renderRow();
      await screen.findByRole('button', { name: /view photo/i });
      expect(screen.queryByTestId('source-item')).not.toBeInTheDocument();
    });
  });

  it('never offers to transcribe a recording again on the reading page', async () => {
    let capturesAsked = 0;
    server.use(
      http.get(mswPath(worldPaths.derivedTexts), () => HttpResponse.json([])),
      http.get(mswPath(worldPaths.captures), () => {
        capturesAsked += 1;
        return HttpResponse.json({ captures: [] });
      }),
    );
    respondWith([
      worldAttachmentWithMediaFixture({
        position: 0,
        role: 'source',
        media: worldMediaFixture({ id: 'm-audio', content_type: 'audio/webm' }),
      }),
    ]);
    renderRow();
    await screen.findByLabelText('Listen to the recording');
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument();
    expect(capturesAsked).toBe(0);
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
