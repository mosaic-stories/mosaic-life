import { fireEvent, render, screen } from '@testing-library/react';
import { AudioWithTranscript } from './AudioWithTranscript';

vi.mock('@/features/capture/hooks/useDerivedTexts', () => ({
  useDerivedTexts: () => ({
    data: [
      {
        kind: 'transcript',
        segments: [
          { start_ms: 0, end_ms: 6000, speaker: 'speaker_1', text: 'Our kitchen' },
          { start_ms: 6000, end_ms: 8500, text: 'Sunday mornings' },
        ],
      },
    ],
  }),
}));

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
