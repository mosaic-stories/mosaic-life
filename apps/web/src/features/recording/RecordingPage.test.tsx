import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import RecordingPage from './RecordingPage';

const mocks = vi.hoisted(() => ({
  start: vi.fn(),
  upload: vi.fn(),
  create: vi.fn(),
  discard: vi.fn(),
  recover: vi.fn(),
  getMedia: vi.fn(),
  state: {} as Record<string, unknown>,
  ApiError: class extends Error {
    constructor(public status: number) {
      super(`World API error: ${status}`);
    }
  },
}));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'me' } }) }));
vi.mock('@/features/knowledge/worldClient', () => ({ worldClient: {} }));
vi.mock('@/features/story/hooks/usePeople', () => ({ usePeople: () => ({ data: [] }) }));
vi.mock('@/features/story/components/TellerControl', () => ({ choiceFor: vi.fn() }));
vi.mock('@/features/capture/hooks/useCaptures', () => ({
  useCreateCapture: () => ({ mutateAsync: mocks.create }),
}));
vi.mock('@/sdk/world', () => ({
  WorldApiError: mocks.ApiError,
  getMedia: mocks.getMedia,
  getRecordingConsent: async () => ({
    version: 1,
    knows: 'Everyone knows',
    deceased: 'They have died',
    allowed_audio_types: ['audio/webm'],
    max_audio_seconds: 7200,
    max_audio_upload_bytes: 10,
  }),
}));
vi.mock('./upload', () => ({ uploadRecording: mocks.upload }));
vi.mock('./useRecorder', () => ({
  recordingKey: () => 'key',
  useRecorder: () => ({
    status: 'idle',
    start: mocks.start,
    discard: mocks.discard,
    recover: mocks.recover,
    ...mocks.state,
  }),
}));

function show(state?: unknown) {
  render(
    <MemoryRouter initialEntries={[{ pathname: '/', state }]}>
      <QueryClientProvider client={new QueryClient()}>
        <RecordingPage legacyId="family" />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}
beforeEach(() => {
  vi.clearAllMocks();
  mocks.state = {};
  mocks.discard.mockResolvedValue(undefined);
  mocks.create.mockResolvedValue({ id: 'draft' });
  mocks.upload.mockResolvedValue({ id: 'media' });
  URL.createObjectURL = vi.fn(() => 'blob:test');
  URL.revokeObjectURL = vi.fn();
});

it('requires server consent before microphone access or upload', async () => {
  show();
  const start = await screen.findByText('Start recording');
  expect(start).toBeDisabled();
  expect(screen.getByLabelText('Upload a recording')).toBeDisabled();
  fireEvent.click(screen.getByLabelText('Everyone knows'));
  fireEvent.click(start);
  expect(mocks.start).toHaveBeenCalledWith(
    expect.objectContaining({ consent: { version: 1, basis: 'knows' } }),
  );
  expect(mocks.upload).not.toHaveBeenCalled();
});

it('checks size and format, previews locally and lets the teller discard', async () => {
  show();
  fireEvent.click(await screen.findByLabelText('They have died'));
  const choose = (type: string, data: string) =>
    fireEvent.change(screen.getByLabelText('Upload a recording'), {
      target: { files: [new File([data], 'story', { type })] },
    });
  choose('text/plain', 'abc');
  expect(screen.getByRole('alert')).toHaveTextContent('120 minutes');
  choose('audio/webm', '12345678901');
  expect(screen.queryByText('Keep')).toBeNull();
  choose('audio/webm', '123');
  expect(screen.getByLabelText('Listen back')).toBeInTheDocument();
  fireEvent.click(screen.getByText('Discard'));
  expect(mocks.upload).not.toHaveBeenCalled();
  expect(URL.revokeObjectURL).toHaveBeenCalled();
});

it('reuses a completed upload after a capture error and names the teller', async () => {
  mocks.state = { file: new File(['abc'], 'story') };
  mocks.create.mockRejectedValueOnce(new Error());
  show();
  fireEvent.click(await screen.findByLabelText('Everyone knows'));
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'new' } });
  expect(screen.getByText('Keep')).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Teller’s name'), { target: { value: ' Pat ' } });
  fireEvent.click(screen.getByText('Keep'));
  await screen.findByRole('alert');
  fireEvent.click(screen.getByText('Keep'));
  await waitFor(() => expect(mocks.discard).toHaveBeenCalledOnce());
  expect(mocks.upload).toHaveBeenCalledOnce();
  expect(mocks.create).toHaveBeenLastCalledWith({
    kind: 'recording',
    media_id: 'media',
    teller: { kind: 'new', name: 'Pat' },
  });
});

it('offers recovery without sending anything', async () => {
  mocks.state = { saved: { count: 1 } };
  show();
  fireEvent.click(await screen.findByText('Listen back'));
  expect(mocks.recover).toHaveBeenCalledOnce();
  expect(mocks.upload).not.toHaveBeenCalled();
});

it.each([
  ['recording', 'Pause'],
  ['paused', 'Resume'],
])('shows the timer and controls when %s', async (status, label) => {
  mocks.state = { status, elapsed: 65, level: 10 };
  show();
  expect(await screen.findByText('1:05')).toBeVisible();
  expect(screen.getByText(label)).toBeVisible();
  expect(screen.getByText('Stop')).toBeVisible();
});

it('shows progress and lets a member cancel without creating a draft', async () => {
  mocks.state = { file: new File(['abc'], 'story') };
  mocks.upload.mockImplementationOnce(
    ({ signal, progress }) =>
      new Promise((_, reject) => {
        progress(0.42);
        signal.addEventListener('abort', () => reject(signal.reason));
      }),
  );
  show();
  fireEvent.click(await screen.findByLabelText('Everyone knows'));
  fireEvent.click(screen.getByText('Keep'));
  expect(await screen.findByText(/42%/)).toBeVisible();
  fireEvent.click(screen.getByText('Cancel'));
  expect(await screen.findByRole('alert')).toHaveTextContent('cancelled');
  expect(mocks.create).not.toHaveBeenCalled();
});

const photoState = { question: { id: 'q1', text: 'Who was there?' }, photo: { media_id: 'pic' } };

it('shows the question’s photo above it and sends it as an illustration only when kept', async () => {
  mocks.getMedia.mockResolvedValue({ content_path: '/api/media/pic/content', caption: 'Lake day' });
  mocks.state = { file: new File(['abc'], 'story') };
  show(photoState);
  const image = await screen.findByAltText('Lake day');
  expect(image).toHaveAttribute('src', '/api/media/pic/content');
  expect(mocks.getMedia).toHaveBeenCalledWith({}, 'family', 'pic');
  expect(image.compareDocumentPosition(screen.getByText('Who was there?'))).toBe(
    Node.DOCUMENT_POSITION_FOLLOWING,
  );
  expect(mocks.create).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByLabelText('Everyone knows'));
  fireEvent.click(screen.getByText('Keep'));
  await waitFor(() => expect(mocks.create).toHaveBeenCalledOnce());
  expect(mocks.create).toHaveBeenCalledWith(
    expect.objectContaining({
      kind: 'recording',
      question_id: 'q1',
      illustrations: ['pic'],
    }),
  );
});

it('falls back to "Photo" alt text and sends nothing when the photo is left without keeping', async () => {
  mocks.getMedia.mockResolvedValue({ content_path: '/api/media/pic/content', caption: null });
  show(photoState);
  expect(await screen.findByAltText('Photo')).toBeInTheDocument();
  await screen.findByText('Start recording');
  expect(mocks.create).not.toHaveBeenCalled();
  expect(mocks.upload).not.toHaveBeenCalled();
});

it('still records and sends the photo when it cannot be loaded', async () => {
  mocks.getMedia.mockRejectedValue(new Error('gone'));
  mocks.state = { file: new File(['abc'], 'story') };
  show(photoState);
  expect(await screen.findByText(/couldn’t show the photo/)).toBeInTheDocument();
  fireEvent.click(await screen.findByLabelText('Everyone knows'));
  fireEvent.click(screen.getByText('Keep'));
  await waitFor(() => expect(mocks.create).toHaveBeenCalledOnce());
  expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({ illustrations: ['pic'] }));
});

it('sends no illustrations for a recording with no photo', async () => {
  mocks.state = { file: new File(['abc'], 'story') };
  show();
  fireEvent.click(await screen.findByLabelText('Everyone knows'));
  fireEvent.click(screen.getByText('Keep'));
  await waitFor(() => expect(mocks.create).toHaveBeenCalledOnce());
  expect(mocks.create.mock.calls[0][0]).not.toHaveProperty('illustrations');
});

const savedMeta = {
  question: { id: 'q1', text: 'Who was there?' },
  photoId: 'pic',
  consent: { version: 1, basis: 'knows' },
  type: 'audio/webm',
  started: 1,
  count: 1,
};

it('brings the photo back with a recovered recording, with no router state', async () => {
  mocks.getMedia.mockResolvedValue({ content_path: '/api/media/pic/content', caption: 'Lake day' });
  mocks.state = { saved: savedMeta, file: new File(['abc'], 'story') };
  show();
  expect(await screen.findByAltText('Lake day')).toBeInTheDocument();
  fireEvent.click(await screen.findByLabelText('Everyone knows'));
  fireEvent.click(screen.getByText('Keep'));
  await waitFor(() => expect(mocks.create).toHaveBeenCalledOnce());
  expect(mocks.create).toHaveBeenCalledWith(
    expect.objectContaining({ question_id: 'q1', illustrations: ['pic'] }),
  );
});

it('saves the photo with the recording it starts', async () => {
  mocks.getMedia.mockResolvedValue({ content_path: '/api/media/pic/content', caption: null });
  show(photoState);
  fireEvent.click(await screen.findByLabelText('Everyone knows'));
  fireEvent.click(await screen.findByText('Start recording'));
  expect(mocks.start).toHaveBeenCalledWith(
    expect.objectContaining({ question: photoState.question, photoId: 'pic' }),
  );
});

it('keeps the recording without the photo when the photo is no longer eligible', async () => {
  mocks.getMedia.mockRejectedValue(new Error('gone'));
  mocks.create
    .mockRejectedValueOnce(new mocks.ApiError(422))
    .mockResolvedValueOnce({ id: 'draft' });
  mocks.state = { file: new File(['abc'], 'story') };
  show(photoState);
  fireEvent.click(await screen.findByLabelText('Everyone knows'));
  fireEvent.click(screen.getByText('Keep'));
  await waitFor(() => expect(mocks.create).toHaveBeenCalledTimes(2));
  expect(mocks.create.mock.calls[0][0]).toHaveProperty('illustrations', ['pic']);
  expect(mocks.create.mock.calls[1][0]).not.toHaveProperty('illustrations');
  expect(mocks.discard).toHaveBeenCalled();
});

it('does not drop the photo for other failures', async () => {
  mocks.getMedia.mockRejectedValue(new Error('gone'));
  mocks.create.mockRejectedValue(new mocks.ApiError(503));
  mocks.state = { file: new File(['abc'], 'story') };
  show(photoState);
  fireEvent.click(await screen.findByLabelText('Everyone knows'));
  fireEvent.click(screen.getByText('Keep'));
  expect(await screen.findByText(/couldn’t keep your recording/)).toBeInTheDocument();
  expect(mocks.create).toHaveBeenCalledOnce();
  expect(mocks.discard).not.toHaveBeenCalled();
});
