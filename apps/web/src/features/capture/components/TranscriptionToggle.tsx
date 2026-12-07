// "Read the transcription" under one source page. Closed by default and makes no
// request until opened. The text is shown as plain text, never as HTML or
// markdown: whatever the page said stays exactly as it was read.
import { useId, useState } from 'react';
import { useDerivedTexts } from '../hooks/useDerivedTexts';

export interface TranscriptionToggleProps {
  legacyId: string;
  mediaId: string;
}

export function TranscriptionToggle({ legacyId, mediaId }: TranscriptionToggleProps) {
  const [open, setOpen] = useState(false);
  const regionId = useId();
  const query = useDerivedTexts(legacyId, mediaId, { enabled: open });

  const transcription = query.data?.find(
    (entry) => entry.kind === 'transcription' && entry.text.trim().length > 0,
  );

  return (
    <div className="min-w-0">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={regionId}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex min-h-11 items-center text-sm font-medium text-theme-primary underline underline-offset-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-theme-primary focus-visible:ring-offset-2"
      >
        Read the transcription
      </button>
      <div id={regionId} hidden={!open} className="min-w-0">
        {open && query.isPending && (
          <p role="status" className="text-sm text-neutral-500">
            Loading the transcription…
          </p>
        )}
        {open && query.isError && (
          <p role="alert" className="text-sm text-neutral-600">
            We couldn&apos;t load the transcription just now.{' '}
            <button
              type="button"
              onClick={() => void query.refetch()}
              className="inline-flex min-h-11 items-center font-medium text-theme-primary underline underline-offset-2"
            >
              Try again
            </button>
          </p>
        )}
        {open && query.isSuccess && !transcription && (
          <p className="text-sm text-neutral-500">There&apos;s no transcription for this page.</p>
        )}
        {open && transcription && (
          <p
            data-testid="transcription-text"
            className="whitespace-pre-wrap break-words font-serif text-base leading-relaxed text-neutral-800"
          >
            {transcription.text}
          </p>
        )}
      </div>
    </div>
  );
}
