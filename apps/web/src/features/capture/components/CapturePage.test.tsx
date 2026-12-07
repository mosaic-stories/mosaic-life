import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import {
  mswPath,
  worldMediaFixture,
  worldMediaUploadFixture,
  worldPaths,
} from '@/sdk/world/testing';
import { captureFixture, CAPTURE_ID } from '../testing';
import CapturePage, { MAX_PAGES } from './CapturePage';

const LEGACY = 'l1';
const UPLOADS = mswPath(worldPaths.mediaUploads);
const CONFIRM = mswPath(worldPaths.mediaConfirm);
const CAPTURES = mswPath(worldPaths.captures);
const STORAGE = 'https://uploads.example.test/*';

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/legacy/${LEGACY}/capture/page`]}>
        <Routes>
          <Route path="/legacy/:legacyId/capture/page" element={<CapturePage legacyId={LEGACY} />} />
          <Route path="/legacy/:legacyId/capture/:captureId" element={<p>progress page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function picture(name: string, type = 'image/jpeg', size = 8): File {
  return new File([new Uint8Array(size)], name, { type });
}

interface Calls {
  /** Every request, in order, as `kind:name`. */
  order: string[];
  uploadBodies: unknown[];
  created: unknown[];
}

/** Mock the whole path; `failPut` names a file whose PUT is refused once. */
function mockServer(options: { failPutOnce?: string; gate?: Promise<void> } = {}): Calls {
  const calls: Calls = { order: [], uploadBodies: [], created: [] };
  const names = new Map<string, string>();
  let failed = false;
  let n = 0;
  server.use(
    http.post(UPLOADS, async ({ request }) => {
      const body = (await request.json()) as { filename: string };
      calls.uploadBodies.push(body);
      const id = `m${(n += 1)}`;
      names.set(id, body.filename);
      calls.order.push(`create:${body.filename}`);
      if (options.gate && body.filename === 'b.jpg') await options.gate;
      return HttpResponse.json(
        worldMediaUploadFixture({ media_id: id, upload_url: `https://uploads.example.test/${id}` }),
        { status: 201 },
      );
    }),
    http.put(STORAGE, ({ request }) => {
      const id = new URL(request.url).pathname.slice(1);
      const name = names.get(id);
      calls.order.push(`put:${name}`);
      if (options.failPutOnce === name && !failed) {
        failed = true;
        return new HttpResponse(null, { status: 500 });
      }
      return new HttpResponse(null, { status: 200 });
    }),
    http.post(CONFIRM, ({ params }) => {
      calls.order.push(`confirm:${names.get(String(params.media_id))}`);
      return HttpResponse.json(worldMediaFixture({ id: String(params.media_id) }));
    }),
    http.post(CAPTURES, async ({ request }) => {
      calls.order.push('capture');
      calls.created.push(await request.json());
      return HttpResponse.json(captureFixture(), { status: 202 });
    }),
  );
  return calls;
}

function pageNames(): string[] {
  const list = screen.getByRole('list', { name: /pages, in reading order/i });
  return within(list)
    .getAllByRole('listitem')
    .map((li) => (li.textContent ?? '').replace(/^Page \d+/, '').trim());
}

let created = 0;
beforeEach(() => {
  created = 0;
  vi.stubGlobal('URL', Object.assign(URL, {
    createObjectURL: vi.fn(() => `blob:page-${(created += 1)}`),
    revokeObjectURL: vi.fn(),
  }));
});

describe('CapturePage', () => {
  it('offers a picker for several pictures and a separate camera input', () => {
    mockServer();
    renderPage();
    const picker = screen.getByTestId('capture-file-input');
    expect(picker).toHaveAttribute('accept', 'image/jpeg,image/png,image/webp');
    expect(picker).toHaveAttribute('multiple');
    expect(picker).not.toHaveAttribute('capture');
    const camera = screen.getByTestId('capture-camera-input');
    expect(camera).toHaveAttribute('capture', 'environment');
    expect(screen.getByRole('button', { name: 'Take a photo' })).toBeInTheDocument();
  });

  it('makes no request until "Read these pages" is pressed', async () => {
    const calls = mockServer();
    const user = userEvent.setup();
    renderPage();
    expect(screen.getByRole('button', { name: 'Read these pages' })).toBeDisabled();

    await user.upload(screen.getByTestId('capture-file-input'), [picture('a.jpg'), picture('b.jpg')]);
    await user.click(screen.getByRole('button', { name: /move page 2 up/i }));
    await new Promise((r) => setTimeout(r, 30));

    expect(pageNames()).toEqual(['b.jpg', 'a.jpg']);
    expect(calls.order).toEqual([]);
  });

  it('puts pages in the order the member chose and uploads them in that order, privately', async () => {
    const calls = mockServer();
    const user = userEvent.setup();
    renderPage();
    await user.upload(screen.getByTestId('capture-file-input'), [
      picture('a.jpg'),
      picture('b.png', 'image/png'),
      picture('c.webp', 'image/webp'),
    ]);
    await user.click(screen.getByRole('button', { name: /move page 3 up/i }));
    await user.click(screen.getByRole('button', { name: /move page 1 down/i }));
    expect(pageNames()).toEqual(['c.webp', 'a.jpg', 'b.png']);

    await user.click(screen.getByRole('button', { name: 'Read these pages' }));
    await screen.findByText('progress page');

    expect(calls.order).toEqual([
      'create:c.webp', 'put:c.webp', 'confirm:c.webp',
      'create:a.jpg', 'put:a.jpg', 'confirm:a.jpg',
      'create:b.png', 'put:b.png', 'confirm:b.png',
      'capture',
    ]);
    // Every upload is asked for as private: not a gallery item.
    expect(calls.uploadBodies.every((b) => (b as { gallery: boolean }).gallery === false)).toBe(true);
    expect(calls.created).toEqual([{ kind: 'page', media_ids: ['m1', 'm2', 'm3'] }]);
  });

  it('shows "n of m uploaded" while pages go up one by one', async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((r) => (release = r));
    mockServer({ gate });
    const user = userEvent.setup();
    renderPage();
    await user.upload(screen.getByTestId('capture-file-input'), [
      picture('a.jpg'),
      picture('b.jpg'),
      picture('c.jpg'),
    ]);
    await user.click(screen.getByRole('button', { name: 'Read these pages' }));

    expect(await screen.findByText('1 of 3 uploaded')).toBeInTheDocument();
    release();
    await screen.findByText('progress page');
  });

  it('takes no more than ten pages and says so kindly', async () => {
    mockServer();
    const user = userEvent.setup();
    renderPage();
    const files = Array.from({ length: MAX_PAGES + 1 }, (_, i) => picture(`p${i}.jpg`));
    await user.upload(screen.getByTestId('capture-file-input'), files);

    expect(pageNames()).toHaveLength(MAX_PAGES);
    expect(screen.getByRole('status')).toHaveTextContent(/up to 10 pages/i);
    expect(screen.getByRole('button', { name: 'Choose pictures' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Take a photo' })).toBeDisabled();
  });

  it('leaves out files that are not accepted pictures', async () => {
    mockServer();
    const user = userEvent.setup({ applyAccept: false });
    renderPage();
    const input = screen.getByTestId('capture-file-input');
    await user.upload(input, [picture('a.gif', 'image/gif')]);
    expect(screen.queryByRole('list', { name: /pages/i })).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent("a.gif isn't a JPEG, PNG or WebP picture.");
  });

  it('keeps pages already uploaded when a later one fails, and does not send them again', async () => {
    const calls = mockServer({ failPutOnce: 'b.jpg' });
    const user = userEvent.setup();
    renderPage();
    await user.upload(screen.getByTestId('capture-file-input'), [
      picture('a.jpg'),
      picture('b.jpg'),
      picture('c.jpg'),
    ]);
    await user.click(screen.getByRole('button', { name: 'Read these pages' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/went wrong/i);
    expect(calls.order).toEqual([
      'create:a.jpg', 'put:a.jpg', 'confirm:a.jpg',
      'create:b.jpg', 'put:b.jpg',
    ]);

    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText('progress page');

    // a.jpg is not uploaded a second time; b and c are.
    expect(calls.order.filter((s) => s === 'create:a.jpg')).toHaveLength(1);
    expect(calls.order.slice(5)).toEqual([
      'create:b.jpg', 'put:b.jpg', 'confirm:b.jpg',
      'create:c.jpg', 'put:c.jpg', 'confirm:c.jpg',
      'capture',
    ]);
    // The first upload's id (m1) is reused, in page order.
    expect(calls.created).toEqual([{ kind: 'page', media_ids: ['m1', 'm3', 'm4'] }]);
  });

  it('keeps every uploaded id when creating the capture fails, and retries only that call', async () => {
    const calls = mockServer();
    let refuse = true;
    server.use(
      http.post(CAPTURES, async ({ request }) => {
        calls.order.push('capture');
        calls.created.push(await request.json());
        if (refuse) {
          refuse = false;
          return HttpResponse.json({ detail: 'slow down' }, { status: 429 });
        }
        return HttpResponse.json(captureFixture({ id: CAPTURE_ID }), { status: 202 });
      }),
    );
    const user = userEvent.setup();
    renderPage();
    await user.upload(screen.getByTestId('capture-file-input'), [picture('a.jpg'), picture('b.jpg')]);
    await user.click(screen.getByRole('button', { name: 'Read these pages' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/lot of pages/i);

    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText('progress page');
    expect(calls.order.filter((s) => s.startsWith('create:'))).toHaveLength(2);
    expect(calls.created).toEqual([
      { kind: 'page', media_ids: ['m1', 'm2'] },
      { kind: 'page', media_ids: ['m1', 'm2'] },
    ]);
  });

  it('revokes the thumbnail addresses when it goes away', async () => {
    mockServer();
    const user = userEvent.setup();
    const { unmount } = renderPage();
    await user.upload(screen.getByTestId('capture-file-input'), [picture('a.jpg'), picture('b.jpg')]);
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledTimes(2));
    unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2);
  });
});
