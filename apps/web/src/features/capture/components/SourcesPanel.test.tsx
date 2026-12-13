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
import { SourcesPanel } from './SourcesPanel';

const DERIVED = mswPath(worldPaths.derivedTexts);

const pageOne = worldAttachmentWithMediaFixture({
  position: 0,
  role: 'source',
  media: worldMediaFixture({ id: 'm-1' }),
});
const pageTwo = worldAttachmentWithMediaFixture({
  position: 1,
  role: 'source',
  media: worldMediaFixture({ id: 'm-2' }),
});

function derived(text: string, kind = 'transcription') {
  return {
    id: 'd-1',
    kind,
    language: 'en',
    text,
    segments: null,
    model: 'm',
    requested_by_user_id: null,
    created_at: '2026-01-01T00:00:00Z',
  };
}

function renderPanel(sources = [pageOne, pageTwo]) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <SourcesPanel legacyId="l1" sources={sources} />
    </QueryClientProvider>,
  );
}

describe('SourcesPanel', () => {
  it('renders nothing without sources', () => {
    const { container } = renderPanel([]);
    expect(container).toBeEmptyDOMElement();
  });

  it('shows each page as a source item with a media area and a transcription area', () => {
    renderPanel();
    const items = screen.getAllByTestId('source-item');
    expect(items).toHaveLength(2);
    items.forEach((item) => {
      expect(item.querySelector('[data-slot="source-media"]')).not.toBeNull();
      expect(item.querySelector('[data-slot="source-transcription"]')).not.toBeNull();
    });
    expect(screen.getByRole('img', { name: 'Page 1' })).toHaveAttribute(
      'src',
      pageOne.media.content_path,
    );
  });

  it('asks for nothing until a toggle is opened, then shows the text exactly as read', async () => {
    const user = userEvent.setup();
    let calls = 0;
    server.use(
      http.get(DERIVED, () => {
        calls += 1;
        return HttpResponse.json([derived('Line one\nLine two <i>x</i>')]);
      }),
    );
    renderPanel([pageOne]);

    const toggle = screen.getByRole('button', { name: 'Read the transcription' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(calls).toBe(0);

    await user.click(toggle);
    const text = await screen.findByTestId('transcription-text');
    expect(text).toHaveTextContent('Line one Line two <i>x</i>');
    expect(text.className).toMatch(/\bwhitespace-pre-wrap\b/);
    expect(text.querySelector('i')).toBeNull();
    expect(calls).toBe(1);

    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('transcription-text')).not.toBeInTheDocument();
  });

  it('says so quietly while loading', async () => {
    const user = userEvent.setup();
    server.use(http.get(DERIVED, () => new Promise(() => {})));
    renderPanel([pageOne]);
    await user.click(screen.getByRole('button', { name: 'Read the transcription' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Loading the transcription…');
  });

  it('has an empty state when the page has no transcription', async () => {
    const user = userEvent.setup();
    server.use(http.get(DERIVED, () => HttpResponse.json([derived('A photo of a porch', 'description')])));
    renderPanel([pageOne]);
    await user.click(screen.getByRole('button', { name: 'Read the transcription' }));
    expect(await screen.findByText("There's no transcription for this page.")).toBeInTheDocument();
  });

  it('has a friendly error state with a way to try again', async () => {
    const user = userEvent.setup();
    let fail = true;
    server.use(
      http.get(DERIVED, () =>
        fail ? HttpResponse.json({ detail: 'boom' }, { status: 500 }) : HttpResponse.json([derived('Back again')]),
      ),
    );
    renderPanel([pageOne]);
    await user.click(screen.getByRole('button', { name: 'Read the transcription' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent("We couldn't load the transcription just now.");
    expect(alert).not.toHaveTextContent('boom');

    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByTestId('transcription-text')).toHaveTextContent('Back again');
  });
});
