// The photos on a story, shown under the editor: thumbnails with a remove
// control, an "Add photos" button, one tile per file still going up, and a quiet
// line beside any file that did not make it. The upload state lives in the page
// (so it can hold the route change until files settle); this component only
// shows it and reads the attached photos.
import { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ImageIcon, ImagePlus, Loader2, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { getMedia } from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import type { useAddPhotos } from '../hooks/useAddPhotos';
import { useDetach } from '../hooks/useDetach';
import type { SeededPhotos } from '../hooks/useSeededPhotos';
import { useStoryAttachments } from '../hooks/useStoryAttachments';

export type PhotoUploads = ReturnType<typeof useAddPhotos>;

interface AttachmentStripProps {
  legacyId: string;
  /** The story's id; undefined for a new story that has no draft yet. */
  storyId: string | undefined;
  uploads: PhotoUploads;
  /**
   * Photos already in a gallery that the page shows before the story exists
   * (a photo question's photo). Each is a tile marked "Not attached yet" until
   * the draft is made and the photo attached to it.
   */
  seeded?: SeededPhotos;
}

const TILE = 'relative size-24 shrink-0 overflow-hidden rounded-lg border border-neutral-200 bg-neutral-50';

/** One gallery photo as the member may see it; a calm fallback stands in if it cannot be read. */
function useSeededMedia(legacyId: string, mediaId: string) {
  return useQuery({
    queryKey: ['world-seeded-media', legacyId, mediaId],
    queryFn: ({ signal }) => getMedia(worldClient, legacyId, mediaId, signal),
    retry: false,
  });
}

function SeededTile({
  legacyId,
  mediaId,
  status,
  onRemove,
}: {
  legacyId: string;
  mediaId: string;
  status: 'pending' | 'attaching';
  onRemove: () => void;
}) {
  const { data } = useSeededMedia(legacyId, mediaId);
  const alt = data?.caption || 'Photo';
  return (
    <li className="flex w-24 shrink-0 flex-col gap-1" data-testid="attachment-seeded">
      <div className={`${TILE} flex items-center justify-center`}>
        {data ? (
          <img src={data.content_path} alt={alt} className="size-full object-cover" loading="lazy" />
        ) : (
          <ImageIcon className="size-6 text-neutral-300" aria-hidden="true" />
        )}
        {status === 'attaching' ? (
          <span className="absolute inset-0 flex items-center justify-center bg-white/60">
            <Loader2 className="size-6 animate-spin text-theme-primary" aria-hidden="true" />
            <span className="sr-only">Adding {alt}</span>
          </span>
        ) : (
          <button
            type="button"
            aria-label={`Remove photo ${alt}`}
            onClick={onRemove}
            className="absolute right-0 top-0 inline-flex size-11 items-center justify-center"
          >
            <span className="inline-flex size-7 items-center justify-center rounded-full bg-black/60 text-white">
              <X className="size-4" aria-hidden="true" />
            </span>
          </button>
        )}
      </div>
      <span className="text-xs text-neutral-500">
        {status === 'attaching' ? 'Adding…' : 'Not attached yet'}
      </span>
    </li>
  );
}

function SeededFailure({
  legacyId,
  mediaId,
  onRetry,
  onSkip,
}: {
  legacyId: string;
  mediaId: string;
  onRetry: () => void;
  onSkip: () => void;
}) {
  const { data } = useSeededMedia(legacyId, mediaId);
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span role="status" className="min-w-0 text-sm text-neutral-600">
        <span className="break-all font-medium">{data?.caption || 'Photo'}</span>
        {': '}
        Couldn&apos;t add this photo —{' '}
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex min-h-11 items-center font-medium text-theme-primary underline underline-offset-2"
        >
          Try again
        </button>
      </span>
      <button
        type="button"
        onClick={onSkip}
        className="inline-flex min-h-11 min-w-11 items-center justify-center text-sm text-neutral-500 hover:text-neutral-700"
      >
        Skip
      </button>
    </li>
  );
}

export function AttachmentStrip({ legacyId, storyId, uploads, seeded }: AttachmentStripProps) {
  const { items, isUploading, addFiles, retry, dismiss, clearDone } = uploads;
  const { data, isFetching, isError, dataUpdatedAt } = useStoryAttachments(legacyId, storyId);
  const detach = useDetach(legacyId, storyId ?? '');
  const inputRef = useRef<HTMLInputElement>(null);

  const attachments = data?.attachments ?? [];
  const pending = items.filter((item) => item.status === 'uploading');
  const finishing = items.filter((item) => item.status === 'done');
  const failed = items.filter((item) => item.status === 'failed');
  const seededItems = seeded?.items ?? [];
  const seededShown = seededItems.filter((item) => item.status !== 'failed');
  const seededFailed = seededItems.filter((item) => item.status === 'failed');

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
        {attachments.length === 0 && items.length === 0 && seededItems.length === 0 && (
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

      {(attachments.length > 0 || pending.length > 0 || finishing.length > 0 || seededShown.length > 0) && (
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
          {seededShown.map((item) => (
            <SeededTile
              key={item.mediaId}
              legacyId={legacyId}
              mediaId={item.mediaId}
              status={item.status === 'attaching' ? 'attaching' : 'pending'}
              onRemove={() => seeded?.remove(item.mediaId)}
            />
          ))}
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

      {(failed.length > 0 || seededFailed.length > 0) && (
        <ul className="space-y-2">
          {seededFailed.map((item) => (
            <SeededFailure
              key={item.mediaId}
              legacyId={legacyId}
              mediaId={item.mediaId}
              onRetry={() => void seeded?.retry(item.mediaId)}
              onSkip={() => seeded?.remove(item.mediaId)}
            />
          ))}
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
