import { fireEvent, render, screen } from '@testing-library/react';
import { AudioWithTranscript } from './AudioWithTranscript';

const lines = [
  {
    kind: 'transcript',
    segments: [
      { start_ms: 0, end_ms: 6000, speaker: 'speaker_1', text: 'Our kitchen' },
      { start_ms: 6000, end_ms: 8500, text: 'Sunday mornings' },
    ],
  },
];

const derived = vi.hoisted(() => ({
  state: { data: [] as unknown[], isPending: false, isError: false },
}));

vi.mock('@/features/capture/hooks/useDerivedTexts', () => ({
  useDerivedTexts: () => ({ ...derived.state, refetch: vi.fn() }),
}));

beforeEach(() => {
  derived.state = { data: lines, isPending: false, isError: false };
});

afterEach(() => vi.restoreAllMocks());

it('plays from a line, highlights the current line and renders speaker labels only when present', () => {
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  render(<AudioWithTranscript legacyId="one" mediaId="two" />);
  const audio = screen.getByLabelText('Listen to the recording') as HTMLAudioElement;
  expect(screen.getByText('Speaker 1')).toBeVisible();
  const second = screen.getByRole('button', { name: 'Sunday mornings' });
  fireEvent.click(second);
  expect(play).toHaveBeenCalledOnce();
  expect(audio.currentTime).toBe(6);
  fireEvent.timeUpdate(audio);
  expect(second).toHaveAttribute('aria-current', 'true');
});

it('refreshes the link and restores playback position only once', () => {
  const load = vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
  render(<AudioWithTranscript legacyId="one" mediaId="two" />);
  const audio = screen.getByLabelText('Listen to the recording') as HTMLAudioElement;
  audio.currentTime = 7;
  fireEvent.error(audio);
  audio.currentTime = 0;
  fireEvent.loadedMetadata(audio);
  expect(audio.currentTime).toBe(7);
  fireEvent.error(audio);
  expect(load).toHaveBeenCalledOnce();
  expect(screen.getByRole('alert')).toBeVisible();
});

describe('emptyAction', () => {
  const action = <button type="button">Transcribe again</button>;

  it('is shown when there is no transcript', () => {
    derived.state = { data: [], isPending: false, isError: false };
    render(<AudioWithTranscript legacyId="one" mediaId="two" emptyAction={action} />);
    expect(screen.getByRole('button', { name: 'Transcribe again' })).toBeVisible();
  });

  it('is hidden when the transcript has lines', () => {
    render(<AudioWithTranscript legacyId="one" mediaId="two" emptyAction={action} />);
    expect(screen.getByRole('button', { name: 'Sunday mornings' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument();
  });

  it('is hidden when the transcript is plain text', () => {
    derived.state = {
      data: [{ kind: 'transcript', text: 'Our kitchen on Sundays', segments: null }],
      isPending: false,
      isError: false,
    };
    render(<AudioWithTranscript legacyId="one" mediaId="two" emptyAction={action} />);
    expect(screen.getByText('Our kitchen on Sundays')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument();
  });

  it('is hidden while the transcript is loading', () => {
    derived.state = { data: [], isPending: true, isError: false };
    render(<AudioWithTranscript legacyId="one" mediaId="two" emptyAction={action} />);
    expect(screen.queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument();
  });

  it('is hidden when the transcript could not be loaded, which keeps its own retry', () => {
    derived.state = { data: [], isPending: false, isError: true };
    render(<AudioWithTranscript legacyId="one" mediaId="two" emptyAction={action} />);
    expect(screen.queryByRole('button', { name: 'Transcribe again' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try loading the transcript again' })).toBeVisible();
  });

  it('shows nothing extra when none is given', () => {
    derived.state = { data: [], isPending: false, isError: false };
    render(<AudioWithTranscript legacyId="one" mediaId="two" />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
