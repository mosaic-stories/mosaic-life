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
  state: {} as Record<string, unknown>,
}));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'me' } }) }));
vi.mock('@/features/knowledge/worldClient', () => ({ worldClient: {} }));
vi.mock('@/features/story/hooks/usePeople', () => ({ usePeople: () => ({ data: [] }) }));
vi.mock('@/features/story/components/TellerControl', () => ({ choiceFor: vi.fn() }));
vi.mock('@/features/capture/hooks/useCaptures', () => ({
  useCreateCapture: () => ({ mutateAsync: mocks.create }),
}));
vi.mock('@/sdk/world', () => ({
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

function show() {
  render(
    <MemoryRouter>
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
