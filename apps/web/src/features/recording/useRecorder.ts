import { useEffect, useRef, useState } from 'react';
import type { components } from '@/sdk/world';
import { stored } from './storage';

export type Question = { id: string; text: string };
type Meta = {
  question?: Question;
  /** The photo a photo question asks about; kept so a recovered recording still carries it. */
  photoId?: string;
  consent: components['schemas']['Consent'];
};
export type Saved = Meta & { type: string; started: number; count: number };
export const recordingKey = (user: string, legacy: string) =>
  JSON.stringify(['audio', user, legacy]);
const chunkKey = (key: string, started: number, n: number) => key + '/' + started + '/' + n;
const formats = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/mp4'];
export const chooseFormat = () => formats.find((type) => MediaRecorder.isTypeSupported(type));

function makeFile(meta: Saved, chunks: Blob[]) {
  const extension = meta.type.split('/')[1].split(';')[0];
  return new File(chunks, `recording-${meta.started}.${extension}`, {
    type: meta.type,
    lastModified: meta.started,
  });
}

async function clear(key: string, meta: Saved) {
  await Promise.all(
    Array.from({ length: meta.count }, (_, i) => stored(chunkKey(key, meta.started, i), null)),
  );
  await stored(key, null);
}

export function useRecorder(key: string, maxSeconds: number) {
  const [status, setStatus] = useState<'idle' | 'asking' | 'recording' | 'paused' | 'saving'>(
    'idle',
  );
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState(0);
  const [note, setNote] = useState('');
  const [file, setFile] = useState<File>();
  const [saved, setSaved] = useState<Saved>();
  const recorder = useRef<MediaRecorder | null>(null);
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    let active = true;
    void stored<Saved>(key)
      .then((meta) => {
        if (active && meta) setSaved(meta);
      })
      .catch(() => setNote('This browser cannot save a backup on this device.'));
    return () => {
      active = false;
      mounted.current = false;
      const current = recorder.current;
      if (current && current.state !== 'inactive') current.stop();
    };
  }, [key]);

  async function recover() {
    if (!saved) return;
    const chunks = await Promise.all(
      Array.from({ length: saved.count }, (_, i) =>
        stored<Blob>(chunkKey(key, saved.started, i)).catch(() => undefined),
      ),
    );
    if (chunks.some((chunk) => !chunk)) {
      setNote('Part of this recording is missing from this device.');
      return;
    }
    setFile(makeFile(saved, chunks as Blob[]));
  }

  async function discard() {
    if (saved) {
      try {
        await clear(key, saved);
      } catch {
        setNote('We couldn’t remove the backup on this device. Please try again.');
        return;
      }
    }
    setSaved(undefined);
    setFile(undefined);
    setNote('');
  }

  async function start(meta: Meta) {
    setStatus('asking');
    let stream: MediaStream | undefined;
    try {
      const type = chooseFormat();
      if (!type) throw new Error();
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
      const tracks = stream.getTracks();
      if (!mounted.current) {
        tracks.forEach((t) => t.stop());
        return;
      }
      const current = new MediaRecorder(stream, { mimeType: type, audioBitsPerSecond: 64000 });
      recorder.current = current;
      const chunks: Blob[] = [];
      const info: Saved = { ...meta, type, started: Date.now(), count: 0 };
      let persisted = Promise.resolve();
      let lock: WakeLockSentinel | undefined;
      let context: AudioContext | undefined;
      let meter: AnalyserNode | undefined;
      const samples = new Uint8Array(256);
      let elapsedMs = 0;
      let since = performance.now();
      current.onpause = () => {
        elapsedMs += performance.now() - since;
        setStatus('paused');
      };
      current.onresume = () => {
        since = performance.now();
        setStatus('recording');
      };
      current.ondataavailable = ({ data }) => {
        if (!data.size) return;
        const index = chunks.push(data) - 1;
        persisted = persisted
          .then(async () => {
            await stored(chunkKey(key, info.started, index), data);
            info.count = index + 1;
            await stored(key, { ...info });
          })
          .catch(() => setNote('Please keep this page open. This device could not save a backup.'));
      };
      current.onstop = async () => {
        clearInterval(clock);
        tracks.forEach((track) => track.stop());
        void lock?.release();
        void context?.close();
        setStatus('saving');
        await persisted;
        if (mounted.current && chunks.length) {
          setSaved(info);
          setFile(makeFile(info, chunks));
        }
        setStatus('idle');
      };
      current.start(5000);
      setElapsed(0);
      setStatus('recording');
      const clock = setInterval(() => {
        if (current.state !== 'recording') return;
        const seconds = Math.floor((elapsedMs + performance.now() - since) / 1000);
        setElapsed(seconds);
        if (meter) {
          meter.getByteTimeDomainData(samples);
          setLevel(Math.max(...samples.map((x) => Math.abs(x - 128))));
        }
        if (seconds >= maxSeconds) {
          setNote(
            `Recordings can be up to ${maxSeconds / 60} minutes long. You can keep what you recorded.`,
          );
          current.stop();
        }
      }, 200);
      void navigator.wakeLock
        ?.request('screen')
        .then((value) => {
          if (current.state === 'inactive') void value.release();
          else lock = value;
        })
        .catch(() => undefined);
      try {
        context = new AudioContext();
        meter = context.createAnalyser();
        meter.fftSize = 256;
        context.createMediaStreamSource(stream).connect(meter);
      } catch {
        /* The level meter is optional on older phones. */
      }
    } catch {
      stream?.getTracks().forEach((track) => track.stop());
      setStatus('idle');
      setNote('We couldn’t use your microphone. You can upload a recording instead.');
    }
  }

  return {
    status,
    elapsed,
    level,
    note,
    file,
    saved,
    recover,
    discard,
    start,
    pause: () => recorder.current?.pause(),
    resume: () => recorder.current?.resume(),
    stop: () => recorder.current?.stop(),
  };
}
