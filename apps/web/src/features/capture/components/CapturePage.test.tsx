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
import type { WorldVisiblePerson } from '@/sdk/world';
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

/** Serve the legacy's people; none by default, so the page starts on "Me". */
function servePeople(people: WorldVisiblePerson[] = []) {
  server.use(http.get(mswPath(worldPaths.people), () => HttpResponse.json({ people })));
}

/** Press "Read these pages" once the people have loaded and the button is usable. */
async function pressRead(user: ReturnType<typeof userEvent.setup>) {
  const button = screen.getByRole('button', { name: /^(Read these pages|Try again)$/ });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
}

interface Calls {
  /** Every request, in order, as `kind:name`. */
  order: string[];
  uploadBodies: unknown[];
  created: unknown[];
}

/** Mock the whole path; `failPut` names a file whose PUT is refused once. */
function mockServer(options: { failPutOnce?: string; gate?: Promise<void>; keepPeople?: boolean } = {}): Calls {
  const calls: Calls = { order: [], uploadBodies: [], created: [] };
  if (!options.keepPeople) servePeople();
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

    await pressRead(user);
    await screen.findByText('progress page');

    expect(calls.order).toEqual([
      'create:c.webp', 'put:c.webp', 'confirm:c.webp',
      'create:a.jpg', 'put:a.jpg', 'confirm:a.jpg',
      'create:b.png', 'put:b.png', 'confirm:b.png',
      'capture',
    ]);
    // Every upload is asked for as private: not a gallery item.
    expect(calls.uploadBodies.every((b) => (b as { gallery: boolean }).gallery === false)).toBe(true);
    expect(calls.created).toEqual([{ kind: 'page', media_ids: ['m1', 'm2', 'm3'], teller: null }]);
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
    await pressRead(user);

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
    await pressRead(user);

    expect(await screen.findByRole('alert')).toHaveTextContent(/went wrong/i);
    expect(calls.order).toEqual([
      'create:a.jpg', 'put:a.jpg', 'confirm:a.jpg',
      'create:b.jpg', 'put:b.jpg',
    ]);

    await pressRead(user);
    await screen.findByText('progress page');

    // a.jpg is not uploaded a second time; b and c are.
    expect(calls.order.filter((s) => s === 'create:a.jpg')).toHaveLength(1);
    expect(calls.order.slice(5)).toEqual([
      'create:b.jpg', 'put:b.jpg', 'confirm:b.jpg',
      'create:c.jpg', 'put:c.jpg', 'confirm:c.jpg',
      'capture',
    ]);
    // The first upload's id (m1) is reused, in page order.
    expect(calls.created).toEqual([{ kind: 'page', media_ids: ['m1', 'm3', 'm4'], teller: null }]);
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
    await pressRead(user);
    expect(await screen.findByRole('alert')).toHaveTextContent(/lot of pages/i);

    await pressRead(user);
    await screen.findByText('progress page');
    expect(calls.order.filter((s) => s.startsWith('create:'))).toHaveLength(2);
    expect(calls.created).toEqual([
      { kind: 'page', media_ids: ['m1', 'm2'], teller: null },
      { kind: 'page', media_ids: ['m1', 'm2'], teller: null },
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

  describe('who wrote this', () => {
    const KAREN: WorldVisiblePerson = { kind: 'subject', name: 'Karen Hewitt', person_id: 'p-karen' };
    const KAREN_WITH_ACCOUNT: WorldVisiblePerson = { ...KAREN, user_id: 'u-karen' };
    const JOE: WorldVisiblePerson = { kind: 'member', name: 'Joe Hewitt', user_id: 'u-joe' };
    const ROSE: WorldVisiblePerson = { kind: 'person', name: 'Rose Walsh', person_id: 'p-rose' };

    async function setUp(people: WorldVisiblePerson[]) {
      const calls = mockServer();
      servePeople(people);
      const user = userEvent.setup();
      renderPage();
      await user.upload(screen.getByTestId('capture-file-input'), [picture('a.jpg')]);
      return { calls, user };
    }

    const sentTeller = (calls: Calls) => (calls.created[0] as { teller?: unknown }).teller;

    it('defaults to the legacy subject, shown by name, and sends them', async () => {
      const { calls, user } = await setUp([KAREN_WITH_ACCOUNT, JOE]);
      expect(await screen.findByRole('radio', { name: 'Karen Hewitt' })).toBeChecked();
      expect(screen.getByRole('radio', { name: 'Me' })).not.toBeChecked();

      await pressRead(user);
      await screen.findByText('progress page');
      expect(sentTeller(calls)).toEqual({ kind: 'subject', legacy_id: LEGACY });
    });

    it('holds a subject without an account until it is confirmed, then sends the confirmation', async () => {
      const { calls, user } = await setUp([KAREN]);
      expect(await screen.findByRole('radio', { name: 'Karen Hewitt' })).toBeChecked();
      expect(screen.getByText('Before you name them')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Read these pages' })).toBeDisabled();

      await user.click(screen.getByRole('radio', { name: /karen hewitt has died/i }));
      await pressRead(user);
      await screen.findByText('progress page');
      expect(sentTeller(calls)).toEqual({
        kind: 'subject',
        legacy_id: LEGACY,
        confirmation: 'deceased',
      });
    });

    it('"Me" sends null, and leaving the subject drops the confirmation need', async () => {
      const { calls, user } = await setUp([KAREN]);
      await user.click(await screen.findByRole('radio', { name: 'Me' }));
      expect(screen.queryByText('Before you name them')).not.toBeInTheDocument();

      await pressRead(user);
      await screen.findByText('progress page');
      expect(calls.created).toEqual([{ kind: 'page', media_ids: ['m1'], teller: null }]);
    });

    it('defaults to "Me" when the legacy has no subject', async () => {
      const { calls, user } = await setUp([JOE]);
      expect(await screen.findByRole('radio', { name: 'Me' })).toBeChecked();
      expect(screen.queryByRole('radio', { name: 'Karen Hewitt' })).not.toBeInTheDocument();

      await pressRead(user);
      await screen.findByText('progress page');
      expect(sentTeller(calls)).toBeNull();
    });

    it('"Someone else" -> a member sends the member choice', async () => {
      const { calls, user } = await setUp([KAREN_WITH_ACCOUNT, JOE, ROSE]);
      await user.click(await screen.findByRole('radio', { name: 'Someone else' }));
      expect(screen.getByRole('button', { name: 'Read these pages' })).toBeDisabled();

      await user.click(screen.getByRole('button', { name: 'Choose someone' }));
      await user.click(await screen.findByRole('menuitem', { name: 'Joe Hewitt' }));
      expect(screen.getByRole('button', { name: 'Joe Hewitt' })).toBeInTheDocument();

      await pressRead(user);
      await screen.findByText('progress page');
      expect(sentTeller(calls)).toEqual({ kind: 'member', user_id: 'u-joe' });
    });

    it('"Someone else" -> a person without an account is confirmed first', async () => {
      const { calls, user } = await setUp([KAREN_WITH_ACCOUNT, ROSE]);
      await user.click(await screen.findByRole('radio', { name: 'Someone else' }));
      await user.click(screen.getByRole('button', { name: 'Choose someone' }));
      await user.click(await screen.findByRole('menuitem', { name: 'Rose Walsh' }));

      const dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByRole('button', { name: 'Name them' })).toBeDisabled();
      await user.click(within(dialog).getByRole('radio', { name: /rose walsh knows/i }));
      await user.click(within(dialog).getByRole('button', { name: 'Name them' }));

      await pressRead(user);
      await screen.findByText('progress page');
      expect(sentTeller(calls)).toEqual({
        kind: 'person',
        person_id: 'p-rose',
        confirmation: 'knows',
      });
    });

    it('"Someone else" -> a new name with confirmation', async () => {
      const { calls, user } = await setUp([KAREN_WITH_ACCOUNT]);
      await user.click(await screen.findByRole('radio', { name: 'Someone else' }));
      await user.click(screen.getByRole('button', { name: 'Choose someone' }));
      await user.click(await screen.findByRole('menuitem', { name: 'Someone not listed…' }));

      const dialog = await screen.findByRole('dialog');
      await user.type(within(dialog).getByLabelText('Name'), 'Uncle Ray');
      await user.click(within(dialog).getByRole('radio', { name: /uncle ray has died/i }));
      await user.click(within(dialog).getByRole('button', { name: 'Name them' }));
      expect(screen.getByRole('button', { name: 'Uncle Ray' })).toBeInTheDocument();

      await pressRead(user);
      await screen.findByText('progress page');
      expect(sentTeller(calls)).toEqual({ kind: 'new', name: 'Uncle Ray', confirmation: 'deceased' });
    });

    it('cancelling the confirmation names no one', async () => {
      const { user } = await setUp([KAREN_WITH_ACCOUNT, ROSE]);
      await user.click(await screen.findByRole('radio', { name: 'Someone else' }));
      await user.click(screen.getByRole('button', { name: 'Choose someone' }));
      await user.click(await screen.findByRole('menuitem', { name: 'Rose Walsh' }));
      await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }));

      expect(screen.getByRole('button', { name: 'Choose someone' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Read these pages' })).toBeDisabled();
    });

    it('sends nothing before "Read these pages", whatever is chosen', async () => {
      const { calls, user } = await setUp([KAREN_WITH_ACCOUNT, JOE]);
      await user.click(await screen.findByRole('radio', { name: 'Someone else' }));
      await user.click(screen.getByRole('button', { name: 'Choose someone' }));
      await user.click(await screen.findByRole('menuitem', { name: 'Joe Hewitt' }));
      await new Promise((r) => setTimeout(r, 30));
      expect(calls.order).toEqual([]);
    });
  });
});
