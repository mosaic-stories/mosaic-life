// The photos on a story, shown under the editor: thumbnails with a remove
// control, an "Add photos" button, one tile per file still going up, and a quiet
// line beside any file that did not make it. The upload state lives in the page
// (so it can hold the route change until files settle); this component only
// shows it and reads the attached photos.
import { useEffect, useRef } from 'react';
import { ImagePlus, Loader2, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { useAddPhotos } from '../hooks/useAddPhotos';
import { useDetach } from '../hooks/useDetach';
import { useStoryAttachments } from '../hooks/useStoryAttachments';

export type PhotoUploads = ReturnType<typeof useAddPhotos>;

interface AttachmentStripProps {
  legacyId: string;
  /** The story's id; undefined for a new story that has no draft yet. */
  storyId: string | undefined;
  uploads: PhotoUploads;
}

const TILE = 'relative size-24 shrink-0 overflow-hidden rounded-lg border border-neutral-200 bg-neutral-50';

export function AttachmentStrip({ legacyId, storyId, uploads }: AttachmentStripProps) {
  const { items, isUploading, addFiles, retry, dismiss, clearDone } = uploads;
  const { data, isFetching, isError, dataUpdatedAt } = useStoryAttachments(legacyId, storyId);
  const detach = useDetach(legacyId, storyId ?? '');
  const inputRef = useRef<HTMLInputElement>(null);

  const attachments = data?.attachments ?? [];
  const pending = items.filter((item) => item.status === 'uploading');
  const finishing = items.filter((item) => item.status === 'done');
  const failed = items.filter((item) => item.status === 'failed');

  // A finished file stays as a tile until the refreshed list can show the photo,
  // so there is no gap between "added" and "there". Cleared once a fetch lands.
  const seenAt = useRef<number | null>(null);
  useEffect(() => {
    if (finishing.length === 0) {
      seenAt.current = null;
      return;
    }
    if (seenAt.current === null) {
      seenAt.current = dataUpdatedAt;
      return;
    }
    if (isUploading || isFetching) return;
    if (dataUpdatedAt !== seenAt.current || isError) {
      seenAt.current = null;
      clearDone();
    }
  }, [finishing.length, isUploading, isFetching, isError, dataUpdatedAt, clearDone]);

  const handlePick = (event: React.ChangeEvent<HTMLInputElement>) => {
    const chosen = Array.from(event.target.files ?? []);
    // Let the same file be chosen again after a failure.
    event.target.value = '';
    if (chosen.length > 0) void addFiles(chosen);
  };

  return (
    <section aria-label="Story photos" className="min-w-0 space-y-3" data-testid="attachment-strip">
      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="button"
          variant="outline"
          className="min-h-11 min-w-11 gap-2"
          onClick={() => inputRef.current?.click()}
        >
          <ImagePlus className="size-4" aria-hidden="true" />
          Add photos
        </Button>
        {attachments.length === 0 && items.length === 0 && (
          <span className="text-sm text-neutral-500">Photos that go with this story.</span>
        )}
        <input
          ref={inputRef}
          type="file"
          accept="image/*"
          multiple
          hidden
          tabIndex={-1}
          aria-label="Choose photos to add"
          data-testid="attachment-file-input"
          onChange={handlePick}
        />
      </div>

      {(attachments.length > 0 || pending.length > 0 || finishing.length > 0) && (
        <ul className="flex flex-wrap gap-3" data-testid="attachment-list">
          {attachments.map((attachment) => {
            const name = attachment.media.filename;
            return (
              <li key={attachment.media.id} className={TILE}>
                <img
                  src={attachment.media.content_path}
                  alt={attachment.media.caption ?? name}
                  className="size-full object-cover"
                  loading="lazy"
                />
                <button
                  type="button"
                  aria-label={`Remove photo ${name}`}
                  onClick={() => detach.mutate(attachment.media.id)}
                  className="absolute right-0 top-0 inline-flex size-11 items-center justify-center"
                >
                  <span className="inline-flex size-7 items-center justify-center rounded-full bg-black/60 text-white">
                    <X className="size-4" aria-hidden="true" />
                  </span>
                </button>
              </li>
            );
          })}
          {[...pending, ...finishing].map((item) => (
            <li
              key={item.key}
              className={`${TILE} flex items-center justify-center`}
              data-testid="attachment-uploading"
            >
              <Loader2 className="size-6 animate-spin text-theme-primary" aria-hidden="true" />
              <span className="sr-only">Adding {item.file.name}</span>
            </li>
          ))}
        </ul>
      )}

      {failed.length > 0 && (
        <ul className="space-y-2">
          {failed.map((item) => (
            <li key={item.key} className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span role="status" className="min-w-0 text-sm text-neutral-600">
                <span className="break-all font-medium">{item.file.name}</span>
                {': '}
                Couldn&apos;t add this photo —{' '}
                <button
                  type="button"
                  onClick={() => void retry(item.key)}
                  className="inline-flex min-h-11 items-center font-medium text-theme-primary underline underline-offset-2"
                >
                  Try again
                </button>
                {item.error && <span className="block text-xs text-neutral-400">{item.error}</span>}
              </span>
              <button
                type="button"
                onClick={() => dismiss(item.key)}
                className="inline-flex min-h-11 min-w-11 items-center justify-center text-sm text-neutral-500 hover:text-neutral-700"
              >
                Skip
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
