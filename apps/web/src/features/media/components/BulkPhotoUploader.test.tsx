import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { FakeXhr } from '@/test/fakeXhr';
import {
  mswPath,
  worldMediaFixture,
  worldMediaUploadFixture,
  worldPaths,
} from '@/sdk/world/testing';
import BulkPhotoUploader from './BulkPhotoUploader';

const LEGACY = 'l1';

function photo(name: string, type = 'image/jpeg', size = 8): File {
  return new File([new Uint8Array(size)], name, { type });
}

function mockWorld() {
  const names = new Map<string, string>();
  let n = 0;
  server.use(
    http.post(mswPath(worldPaths.mediaUploads), async ({ request }) => {
      const body = (await request.json()) as { filename: string };
      const id = `m${(n += 1)}`;
      names.set(`https://uploads.example.test/${id}`, body.filename);
      return HttpResponse.json(
        worldMediaUploadFixture({ media_id: id, upload_url: `https://uploads.example.test/${id}` }),
        { status: 201 },
      );
    }),
    http.post(mswPath(worldPaths.mediaConfirm), ({ params }) =>
      HttpResponse.json(worldMediaFixture({ id: String(params.media_id) })),
    ),
  );
  return names;
}

function renderUploader(onSuccess?: () => void) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <BulkPhotoUploader legacyId={LEGACY} onSuccess={onSuccess} />
    </QueryClientProvider>,
  );
}

const input = () => screen.getByLabelText('Photo files') as HTMLInputElement;

beforeEach(() => FakeXhr.install());
afterEach(() => FakeXhr.uninstall());

describe('BulkPhotoUploader', () => {
  it('takes a multiple selection, shows each file, and says calmly when all are added', async () => {
    mockWorld();
    const onSuccess = vi.fn();
    renderUploader(onSuccess);
    expect(input().multiple).toBe(true);

    const files = Array.from({ length: 12 }, (_, i) => photo(`p${i + 1}.jpg`));
    await userEvent.upload(input(), files);

    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('All of your photos are added.'),
    );
    const list = screen.getByRole('list', { name: 'Photos being added' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(12);
    expect(within(list).getAllByText('Added')).toHaveLength(12);
    expect(onSuccess).toHaveBeenCalledTimes(12);
  });

  it('accepts files dropped onto it', async () => {
    mockWorld();
    renderUploader();

    fireEvent.drop(screen.getByTestId('photo-dropzone'), {
      dataTransfer: { files: [photo('dropped.jpg')] },
    });

    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('Your photo is added.'),
    );
    expect(screen.getByText('dropped.jpg')).toBeInTheDocument();
  });

  it('shows progress while a file transfers, then preparing, with no toast', async () => {
    mockWorld();
    FakeXhr.onSend = () => undefined;
    renderUploader();

    await userEvent.upload(input(), photo('a.jpg'));
    await waitFor(() => expect(FakeXhr.inFlight).toHaveLength(1));
    act(() => FakeXhr.inFlight[0]!.progress(2, 5));

    expect(await screen.findByText('Uploading 40%')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'Progress for a.jpg' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Adding photos.');

    await act(async () => FakeXhr.inFlight[0]!.succeed());
    await waitFor(() => expect(screen.getByText('Added')).toBeInTheDocument());
  });

  it('takes the first 50 of 60 and says so without alarm', async () => {
    mockWorld();
    renderUploader();

    await userEvent.upload(
      input(),
      Array.from({ length: 60 }, (_, i) => photo(`p${i}.jpg`)),
    );

    expect(screen.getByRole('status')).toHaveTextContent(
      'The first 50 photos are on their way. You can choose the rest again once these are in.',
    );
    expect(screen.getAllByRole('listitem')).toHaveLength(50);
    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('All of your photos are added.'),
    );
  });

  it('lists a HEIC photo with a request for a JPEG, never uploads it, and offers only Remove', async () => {
    const names = mockWorld();
    renderUploader();

    // The picker's accept list leaves HEIC out, but a drop can still bring one.
    fireEvent.drop(screen.getByTestId('photo-dropzone'), {
      dataTransfer: { files: [photo('IMG_0001.heic', 'image/heic'), photo('ok.jpg')] },
    });

    expect(
      await screen.findByText(/HEIC photo, which we cannot use yet. Please choose a JPEG version/),
    ).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('Added')).toBeInTheDocument());
    expect([...names.values()]).toEqual(['ok.jpg']);
    expect(screen.queryByRole('button', { name: 'Try IMG_0001.heic again' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Remove IMG_0001.heic' }));
    expect(screen.queryByText('IMG_0001.heic')).toBeNull();
  });

  it('refuses a file over 10 MB with a reason', async () => {
    mockWorld();
    renderUploader();

    await userEvent.upload(input(), photo('huge.jpg', 'image/jpeg', 10 * 1024 * 1024 + 1));

    expect(await screen.findByText(/larger than 10 MB/)).toBeInTheDocument();
    expect(FakeXhr.instances).toHaveLength(0);
  });

  it('keeps one failure apart, offers Try again, and finishes it without touching the rest', async () => {
    const names = mockWorld();
    let refuse = true;
    FakeXhr.onSend = (xhr) => {
      if (names.get(xhr.url) === 'b.jpg' && refuse) xhr.respond(500);
      else xhr.succeed();
    };
    renderUploader();

    await userEvent.upload(input(), [photo('a.jpg'), photo('b.jpg'), photo('c.jpg')]);

    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent(
        'Your photos are in. Some were not added, and you can see why below.',
      ),
    );
    expect(screen.getAllByText('Added')).toHaveLength(2);
    expect(screen.getByText('The upload did not finish.')).toBeInTheDocument();

    refuse = false;
    await userEvent.click(screen.getByRole('button', { name: 'Try b.jpg again' }));

    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('All of your photos are added.'),
    );
    expect(screen.getAllByText('Added')).toHaveLength(3);
    expect(FakeXhr.instances.filter((x) => names.get(x.url) === 'a.jpg')).toHaveLength(1);
  });

  it('shows a dropped connection as a gentle failure that can be tried again', async () => {
    mockWorld();
    FakeXhr.onSend = (xhr) => {
      xhr.progress(1, 4);
      xhr.fail();
    };
    renderUploader();

    await userEvent.upload(input(), photo('a.jpg'));

    expect(await screen.findByText('The upload did not finish.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try a.jpg again' })).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).toBeNull();
  });

  it('asks before the page is left while photos are going, not after', async () => {
    mockWorld();
    FakeXhr.onSend = () => undefined;
    renderUploader();
    const leave = () => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };

    expect(leave()).toBe(false);
    await userEvent.upload(input(), photo('a.jpg'));
    await waitFor(() => expect(FakeXhr.inFlight).toHaveLength(1));
    expect(leave()).toBe(true);

    await act(async () => FakeXhr.inFlight[0]!.succeed());
    await waitFor(() => expect(screen.getByText('Added')).toBeInTheDocument());
    expect(leave()).toBe(false);
  });

  it('removes a photo that is still going and stops its transfer', async () => {
    mockWorld();
    FakeXhr.onSend = () => undefined;
    renderUploader();

    await userEvent.upload(input(), photo('a.jpg'));
    await waitFor(() => expect(FakeXhr.inFlight).toHaveLength(1));
    await userEvent.click(screen.getByRole('button', { name: 'Remove a.jpg' }));

    expect(FakeXhr.instances[0]!.aborted).toBe(true);
    expect(screen.queryByText('a.jpg')).toBeNull();
  });
});
