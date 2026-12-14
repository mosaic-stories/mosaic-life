// The panel's World API parts: preparation and suggestions (uploader only), and
// the automatic description (everyone who can read the photo).
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import { MemoryRouter } from 'react-router-dom';
import { server } from '@/test/mocks/server';
import { mswPath, worldMediaDetailFixture, worldPaths } from '@/sdk/world/testing';
import type { WorldMediaDetail } from '@/sdk/world';
import type { MediaItem } from '@/features/media/api/media';

vi.mock('@/features/media/hooks/useMedia', async () => {
  const actual = await vi.importActual<typeof import('@/features/media/hooks/useMedia')>(
    '@/features/media/hooks/useMedia',
  );
  return {
    ...actual,
    useLegacyTags: () => ({ data: [] }),
    useSearchPersons: () => ({ data: undefined }),
  };
});

vi.mock('@/features/favorites/hooks/useFavorites', () => ({
  useFavoriteCheck: () => ({ data: { favorites: {} } }),
}));

vi.mock('@/features/favorites/components/FavoriteButton', () => ({
  default: () => <div data-testid="favorite-button" />,
}));

vi.mock('@/lib/url', () => ({
  rewriteBackendUrlForDev: (value: string) => value,
}));

import MediaDetailPanel from './MediaDetailPanel';

const LEGACY = 'legacy-1';
const MEDIA = 'media-1';

const mediaItem: MediaItem = {
  id: MEDIA,
  filename: 'family-photo.jpg',
  content_type: 'image/jpeg',
  size_bytes: 1024,
  download_url: '/download/media-1',
  uploaded_by: 'user-1',
  uploader_name: 'Pat Doe',
  uploader_username: 'pat-doe',
  uploader_avatar_url: null,
  legacies: [],
  created_at: '2026-03-11T00:00:00Z',
  favorite_count: 0,
  caption: 'Family photo',
  date_taken: null,
  location: null,
  era: null,
  tags: [],
  people: [],
};

function serveDetail(detail: Partial<WorldMediaDetail>, texts: unknown[] = []) {
  server.use(
    http.get(mswPath(worldPaths.media), () =>
      HttpResponse.json(worldMediaDetailFixture({ id: MEDIA, ...detail })),
    ),
    http.get(mswPath(worldPaths.derivedTexts), () => HttpResponse.json(texts)),
  );
}

function descriptionText(text: string) {
  return {
    id: '55555555-5555-4555-8555-555555555555',
    kind: 'description',
    text,
    model: 'claude-haiku-5-5',
    created_at: '2026-03-12T00:00:00Z',
    requested_by_user_id: null,
  };
}

function renderPanel(props: Partial<React.ComponentProps<typeof MediaDetailPanel>> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onRequestDelete = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <MediaDetailPanel
          media={mediaItem}
          allMedia={[mediaItem]}
          legacyId={LEGACY}
          onClose={vi.fn()}
          onNavigate={vi.fn()}
          isAuthenticated
          onRequestDelete={onRequestDelete}
          {...props}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { onRequestDelete };
}

describe('MediaDetailPanel: the uploader', () => {
  it('offers the date and place suggestions and uses the date in one call', async () => {
    const user = userEvent.setup();
    let body: unknown;
    serveDetail({ suggestions: { taken_on: '2018-07-14', place: 'near Dayton, Ohio, United States' } });
    server.use(
      http.patch(mswPath(worldPaths.mediaDetails), async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(
          worldMediaDetailFixture({ id: MEDIA, date_taken: '14 July 2018', suggestions: null }),
        );
      }),
    );

    renderPanel();

    expect(await screen.findByRole('button', { name: 'Use 14 July 2018' })).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Use near Dayton, Ohio, United States' }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Use 14 July 2018' }));

    await waitFor(() =>
      expect(body).toEqual({ date_taken: '14 July 2018', dismiss: ['taken_on'] }),
    );
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Use 14 July 2018' })).not.toBeInTheDocument(),
    );
  });

  it('uses the place and dismisses it in one call, and dismisses the date alone', async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    serveDetail({ suggestions: { taken_on: '2018-07-14', place: 'near Dayton, Ohio, United States' } });
    server.use(
      http.patch(mswPath(worldPaths.mediaDetails), async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json(
          worldMediaDetailFixture({
            id: MEDIA,
            suggestions: { taken_on: '2018-07-14', place: 'near Dayton, Ohio, United States' },
          }),
        );
      }),
    );

    renderPanel();

    await user.click(
      await screen.findByRole('button', { name: 'Use near Dayton, Ohio, United States' }),
    );
    await waitFor(() => expect(bodies).toHaveLength(1));
    await user.click(screen.getByRole('button', { name: 'Dismiss date suggestion' }));
    await waitFor(() => expect(bodies).toHaveLength(2));

    expect(bodies[0]).toEqual({
      location: 'near Dayton, Ohio, United States',
      dismiss: ['place'],
    });
    expect(bodies[1]).toEqual({ dismiss: ['taken_on'] });
  });

  it('says Preparing while the photo is being prepared', async () => {
    serveDetail({ preparing: true });

    renderPanel();

    expect(await screen.findByText('Preparing')).toBeInTheDocument();
  });

  it('says it could not prepare the photo, and tries again', async () => {
    const user = userEvent.setup();
    let retried = false;
    serveDetail({ preparing: true, preparation_failed: true });
    server.use(
      http.post(mswPath(worldPaths.mediaPreparation), () => {
        retried = true;
        return HttpResponse.json(
          worldMediaDetailFixture({ id: MEDIA, preparing: true, preparation_failed: false }),
        );
      }),
    );

    renderPanel();

    expect(await screen.findByText(/We couldn.t prepare this photo/)).toBeInTheDocument();
    expect(screen.queryByText('Preparing')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Try again' }));

    await waitFor(() => expect(retried).toBe(true));
    expect(await screen.findByText('Preparing')).toBeInTheDocument();
    expect(screen.queryByText(/We couldn.t prepare this photo/)).not.toBeInTheDocument();
  });

  it('removes a photo that could not be prepared through the existing delete', async () => {
    const user = userEvent.setup();
    serveDetail({ preparing: true, preparation_failed: true });

    const { onRequestDelete } = renderPanel();

    await screen.findByText(/We couldn.t prepare this photo/);
    await user.click(screen.getByRole('button', { name: 'Remove' }));

    expect(onRequestDelete).toHaveBeenCalledWith(MEDIA);
  });
});

describe('MediaDetailPanel: another member', () => {
  it('sees no suggestions and no preparation state, and no AI placeholder', async () => {
    serveDetail({ can_describe: true });

    renderPanel();

    await screen.findByRole('button', { name: 'Describe this photo' });
    expect(screen.queryByText(/Use /)).not.toBeInTheDocument();
    expect(screen.queryByText('Preparing')).not.toBeInTheDocument();
    expect(screen.queryByText(/Coming soon/i)).not.toBeInTheDocument();
    expect(screen.queryByText('AI Insights')).not.toBeInTheDocument();
  });

  it('asks for a description and shows that one is on its way', async () => {
    const user = userEvent.setup();
    let asked = false;
    serveDetail({ can_describe: true });
    server.use(
      http.post(mswPath(worldPaths.mediaDescription), () => {
        asked = true;
        server.use(
          http.get(mswPath(worldPaths.media), () =>
            HttpResponse.json(
              worldMediaDetailFixture({
                id: MEDIA,
                can_describe: false,
                description_status: 'queued',
              }),
            ),
          ),
        );
        return HttpResponse.json({ description_status: 'queued' }, { status: 202 });
      }),
    );

    renderPanel();

    await user.click(await screen.findByRole('button', { name: 'Describe this photo' }));

    await waitFor(() => expect(asked).toBe(true));
    expect(await screen.findByText('A description is on its way.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Describe this photo' })).not.toBeInTheDocument();
  });

  it('shows a calm wait when no provider is available', async () => {
    serveDetail({ description_status: 'waiting' });

    renderPanel();

    expect(
      await screen.findByText('A description will be written when this is available.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Describe this photo' })).not.toBeInTheDocument();
  });

  it('shows a failed description with the option to try again', async () => {
    const user = userEvent.setup();
    let asked = false;
    serveDetail({ description_status: 'failed', can_describe: true });
    server.use(
      http.post(mswPath(worldPaths.mediaDescription), () => {
        asked = true;
        return HttpResponse.json({ description_status: 'queued' }, { status: 202 });
      }),
    );

    renderPanel();

    expect(await screen.findByText(/couldn.t write a description/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Try again' }));

    await waitFor(() => expect(asked).toBe(true));
  });

  it('words a 429 calmly', async () => {
    const user = userEvent.setup();
    serveDetail({ can_describe: true });
    server.use(
      http.post(mswPath(worldPaths.mediaDescription), () => new HttpResponse(null, { status: 429 })),
    );

    renderPanel();

    await user.click(await screen.findByRole('button', { name: 'Describe this photo' }));

    expect(await screen.findByText(/lot of descriptions for now/)).toBeInTheDocument();
  });

  it('shows the description under "Described automatically" and uses it as alt text', async () => {
    serveDetail({ description_status: 'ready' }, [descriptionText('Three people at a picnic table.')]);

    renderPanel();

    expect(await screen.findByText('Described automatically')).toBeInTheDocument();
    expect(await screen.findByText('Three people at a picnic table.')).toBeInTheDocument();
    expect(screen.getByRole('img')).toHaveAttribute('alt', 'Three people at a picnic table.');
    // Nobody who cannot ask or remove sees those buttons.
    expect(screen.queryByRole('button', { name: 'Describe this photo' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument();
  });

  it('removes a description when allowed to', async () => {
    const user = userEvent.setup();
    let removed = false;
    serveDetail({ description_status: 'ready', can_remove_description: true }, [
      descriptionText('A porch with two chairs.'),
    ]);
    server.use(
      http.delete(mswPath(worldPaths.mediaDescription), () => {
        removed = true;
        server.use(
          http.get(mswPath(worldPaths.media), () =>
            HttpResponse.json(
              worldMediaDetailFixture({ id: MEDIA, can_describe: true, description_status: 'none' }),
            ),
          ),
        );
        return new HttpResponse(null, { status: 204 });
      }),
    );

    renderPanel();

    await screen.findByText('A porch with two chairs.');
    await user.click(screen.getByRole('button', { name: 'Remove' }));

    await waitFor(() => expect(removed).toBe(true));
    expect(await screen.findByRole('button', { name: 'Describe this photo' })).toBeInTheDocument();
    expect(screen.queryByText('A porch with two chairs.')).not.toBeInTheDocument();
  });
});

describe('MediaDetailPanel: an admirer', () => {
  it('is not offered a description, and the photo falls back to its caption for alt text', async () => {
    serveDetail({ description_status: 'none', can_describe: false });

    renderPanel();

    await waitFor(() => expect(screen.getByRole('img')).toBeInTheDocument());
    expect(screen.queryByText('Described automatically')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Describe this photo' })).not.toBeInTheDocument();
    expect(screen.getByRole('img')).toHaveAttribute('alt', 'Family photo');
  });

  it('falls back to "Photo" when there is no description or caption', () => {
    serveDetail({});

    renderPanel({ media: { ...mediaItem, caption: null } });

    expect(screen.getByRole('img')).toHaveAttribute('alt', 'Photo');
  });
});
