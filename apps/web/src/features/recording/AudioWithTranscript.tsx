import { useRef, useState, type ReactNode } from 'react';
import { z } from 'zod';
import { useDerivedTexts } from '@/features/capture/hooks/useDerivedTexts';

const lines = z.array(
  z.object({
    start_ms: z.number(),
    end_ms: z.number(),
    text: z.string(),
    speaker: z.string().nullish(),
  }),
);

export interface AudioWithTranscriptProps {
  legacyId: string;
  mediaId: string;
  /** Shown only while there is no transcript to show (the edit screen offers "Transcribe again" here). */
  emptyAction?: ReactNode;
}

export function AudioWithTranscript({ legacyId, mediaId, emptyAction }: AudioWithTranscriptProps) {
  const audio = useRef<HTMLAudioElement>(null);
  const [position, setPosition] = useState(0);
  const [failed, setFailed] = useState(false);
  const retry = useRef<{ time: number; play: boolean } | null>(null);
  const retried = useRef(false);
  const playing = useRef(false);
  const query = useDerivedTexts(legacyId, mediaId);
  const transcript = query.data?.find((entry) => entry.kind === 'transcript');
  const parsed = lines.safeParse(transcript?.segments);
  const hasLines = parsed.success && parsed.data.length > 0;
  const showEmptyAction =
    Boolean(emptyAction) && !hasLines && !transcript?.text && !query.isPending && !query.isError;

  return (
    <section aria-label="Recording" className="space-y-3">
      <audio
        ref={audio}
        controls
        preload="metadata"
        className="w-full"
        aria-label="Listen to the recording"
        src={`/api/media/${mediaId}/content`}
        onPlay={() => {
          playing.current = true;
        }}
        onPause={() => {
          playing.current = false;
        }}
        onTimeUpdate={(e) => setPosition(e.currentTarget.currentTime * 1000)}
        onError={(e) => {
          if (retried.current) {
            setFailed(true);
            return;
          }
          retried.current = true;
          retry.current = {
            time: e.currentTarget.currentTime || position / 1000,
            play: playing.current,
          };
          e.currentTarget.load();
        }}
        onLoadedMetadata={(e) => {
          if (!retry.current) return;
          e.currentTarget.currentTime = retry.current.time;
          if (retry.current.play) void e.currentTarget.play().catch(() => undefined);
          retry.current = null;
        }}
      />
      {failed && <p role="alert">We couldn’t play this recording. Please reopen the story.</p>}
      {query.isError && (
        <button type="button" onClick={() => void query.refetch()}>
          Try loading the transcript again
        </button>
      )}
      {hasLines && parsed.success ? (
        <ol className="max-h-80 space-y-1 overflow-auto">
          {parsed.data.map((line, i) => (
            <li key={i}>
              <button
                type="button"
                className="w-full rounded-md px-3 py-2 text-left text-sm hover:bg-neutral-100 aria-[current=true]:bg-amber-100"
                aria-current={position >= line.start_ms && position < line.end_ms}
                onClick={() => {
                  if (!audio.current) return;
                  audio.current.currentTime = line.start_ms / 1000;
                  void audio.current.play().catch(() => undefined);
                }}
              >
                {line.speaker && (
                  <strong className="mr-2">{line.speaker.replace(/^speaker_/, 'Speaker ')}</strong>
                )}
                {line.text}
              </button>
            </li>
          ))}
        </ol>
      ) : (
        transcript && <p>{transcript.text}</p>
      )}
      {showEmptyAction && emptyAction}
    </section>
  );
}
