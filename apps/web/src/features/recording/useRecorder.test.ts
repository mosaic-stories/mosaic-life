import { act, renderHook } from '@testing-library/react';
import { chooseFormat, useRecorder } from './useRecorder';

const data = new Map<string, unknown>();
vi.mock('./storage', () => ({
  stored: async (key: string, value?: unknown) => {
    if (value === undefined) return data.get(key);
    if (value === null) data.delete(key);
    else data.set(key, value);
  },
}));

const trackStop = vi.fn();
const release = vi.fn();
const started = vi.fn<(recorder: Recorder) => void>();
class Recorder {
  static isTypeSupported = vi.fn(() => true);
  state = 'inactive';
  ondataavailable?: (event: { data: Blob }) => void;
  onstop?: () => void;
  onpause?: () => void;
  onresume?: () => void;
  start(interval: number) {
    expect(interval).toBe(5000);
    started(this);
    this.state = 'recording';
  }
  pause() {
    this.state = 'paused';
    this.onpause?.();
  }
  resume() {
    this.state = 'recording';
    this.onresume?.();
  }
  stop() {
    this.state = 'inactive';
    this.ondataavailable?.({ data: new Blob(['chunk']) });
    this.onstop?.();
  }
}
const consent = { version: 1, basis: 'knows' as const };
beforeEach(() => {
  vi.useFakeTimers();
  data.clear();
  vi.stubGlobal('MediaRecorder', Recorder);
  vi.stubGlobal('navigator', {
    mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop: trackStop }] }) },
    wakeLock: { request: async () => ({ release }) },
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it('selects WebM then Ogg then MP4 in order of support', () => {
  expect(chooseFormat()).toBe('audio/webm;codecs=opus');
  Recorder.isTypeSupported.mockReturnValueOnce(false);
  expect(chooseFormat()).toBe('audio/ogg;codecs=opus');
  Recorder.isTypeSupported.mockReturnValueOnce(false).mockReturnValueOnce(false);
  expect(chooseFormat()).toBe('audio/mp4');
});

it('saves chunks with the original question, pauses and stops at the limit', async () => {
  const hook = renderHook(() => useRecorder('key', 2));
  const question = { id: 'q', text: 'Where?' };
  await act(async () => hook.result.current.start({ consent, question }));
  await act(async () => started.mock.calls[0][0].ondataavailable?.({ data: new Blob(['first']) }));
  expect(data.get('key')).toMatchObject({ count: 1, question });
  act(() => hook.result.current.pause());
  await act(async () => {
    await vi.advanceTimersByTimeAsync(3500);
  });
  expect(hook.result.current.status).toBe('paused');
  act(() => hook.result.current.resume());
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2200);
  });
  expect(hook.result.current.file?.size).toBe(10);
  expect(release).toHaveBeenCalledOnce();
  expect(trackStop).toHaveBeenCalledOnce();
  hook.unmount();
  const later = renderHook(() => useRecorder('key', 2));
  await act(async () => {});
  await act(async () => later.result.current.recover());
  expect(later.result.current.file?.size).toBe(10);
  await act(async () => later.result.current.discard());
  expect(data.size).toBe(0);
});

it('offers upload if there is no microphone', async () => {
  vi.stubGlobal('navigator', {});
  const hook = renderHook(() => useRecorder('key', 2));
  await act(async () => hook.result.current.start({ consent }));
  expect(hook.result.current.note).toContain('upload a recording');
});
