import { useCallback, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, RotateCw, Upload, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import {
  MAX_PHOTOS_PER_SELECTION,
  useGalleryUpload,
  type GalleryUpload,
} from '@/features/media/hooks/useGalleryUpload';

interface BulkPhotoUploaderProps {
  legacyId: string;
  /** Called each time one photo is stored. */
  onSuccess?: () => void;
}

function rowStatus(item: GalleryUpload): string {
  switch (item.status) {
    case 'waiting':
      return 'Waiting';
    case 'uploading':
      return `Uploading ${Math.round(item.progress * 100)}%`;
    case 'preparing':
      return 'Preparing';
    case 'done':
      return 'Added';
    case 'failed':
    case 'rejected':
      return item.error ?? 'This photo was not added.';
  }
}

/** One calm line for the whole batch, read out by screen readers as it changes. */
function summarize(items: GalleryUpload[]): string {
  if (items.length === 0) return '';
  const count = (status: GalleryUpload['status']) => items.filter((i) => i.status === status).length;
  const active = count('waiting') + count('uploading') + count('preparing');
  const done = count('done');
  const problems = count('failed') + count('rejected');
  if (active > 0) return `Adding photos. ${done} of ${items.length - problems} are in.`;
  if (problems > 0) {
    return done > 0
      ? 'Your photos are in. Some were not added, and you can see why below.'
      : 'Some photos were not added. You can see why below.';
  }
  return done === 1 ? 'Your photo is added.' : 'All of your photos are added.';
}

export default function BulkPhotoUploader({ legacyId, onSuccess }: BulkPhotoUploaderProps) {
  const { items, addFiles, retry, dismiss, clearDone } = useGalleryUpload(legacyId, onSuccess);
  const [dragActive, setDragActive] = useState(false);
  const [overflow, setOverflow] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const take = useCallback(
    (chosen: FileList | null) => {
      if (!chosen || chosen.length === 0) return;
      const { skipped } = addFiles(Array.from(chosen));
      setOverflow(skipped);
    },
    [addFiles],
  );

  const handleDrag = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.type === 'dragenter' || e.type === 'dragover') setDragActive(true);
    else if (e.type === 'dragleave') setDragActive(false);
  }, []);

  const handleDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setDragActive(false);
      take(e.dataTransfer.files);
    },
    [take],
  );

  const handleChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      take(e.target.files);
      // Let the same files be chosen again after a retry or a removal.
      e.target.value = '';
    },
    [take],
  );

  const hasDone = items.some((item) => item.status === 'done');
  const summary = summarize(items);

  return (
    <div className="space-y-4">
      <div
        className={`rounded-lg border-2 border-dashed p-8 text-center transition-colors ${
          dragActive ? 'border-stone-500 bg-stone-50' : 'border-stone-300 hover:border-stone-400'
        }`}
        onDragEnter={handleDrag}
        onDragLeave={handleDrag}
        onDragOver={handleDrag}
        onDrop={handleDrop}
        data-testid="photo-dropzone"
      >
        <input
          ref={inputRef}
          type="file"
          multiple
          accept="image/jpeg,image/png,image/gif,image/webp"
          className="hidden"
          aria-label="Photo files"
          onChange={handleChange}
        />
        <div className="flex flex-col items-center gap-2">
          <Upload className="size-8 text-neutral-400" aria-hidden="true" />
          <p className="text-neutral-600">Drag photos here, or choose them from your device</p>
          <Button type="button" variant="outline" onClick={() => inputRef.current?.click()}>
            Choose photos
          </Button>
          <p className="text-sm text-neutral-500">
            JPEG, PNG, GIF, or WebP, up to 10 MB each. Up to {MAX_PHOTOS_PER_SELECTION} at a time.
          </p>
        </div>
      </div>

      <p role="status" className="text-sm text-neutral-700">
        {summary}
        {overflow > 0 && (
          <>
            {summary ? ' ' : ''}The first {MAX_PHOTOS_PER_SELECTION} photos are on their way. You
            can choose the rest again once these are in.
          </>
        )}
      </p>

      {items.length > 0 && (
        <>
          <ul className="space-y-2" aria-label="Photos being added">
            {items.map((item) => {
              const failed = item.status === 'failed' || item.status === 'rejected';
              return (
                <li
                  key={item.key}
                  className="flex items-center gap-3 rounded-md border border-stone-200 p-3"
                >
                  {item.status === 'done' ? (
                    <CheckCircle2 className="size-4 shrink-0 text-green-700" aria-hidden="true" />
                  ) : failed ? (
                    <AlertCircle className="size-4 shrink-0 text-amber-700" aria-hidden="true" />
                  ) : null}
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm text-neutral-800">{item.file.name}</p>
                    <p className={`text-sm ${failed ? 'text-amber-800' : 'text-neutral-500'}`}>
                      {rowStatus(item)}
                    </p>
                    {item.status === 'uploading' && (
                      <Progress
                        value={Math.round(item.progress * 100)}
                        className="mt-1"
                        aria-label={`Progress for ${item.file.name}`}
                      />
                    )}
                  </div>
                  {item.status === 'failed' && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => retry(item.key)}
                      aria-label={`Try ${item.file.name} again`}
                    >
                      <RotateCw aria-hidden="true" />
                      Try again
                    </Button>
                  )}
                  {item.status !== 'done' && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => dismiss(item.key)}
                      aria-label={`Remove ${item.file.name}`}
                    >
                      <X aria-hidden="true" />
                      Remove
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
          {hasDone && (
            <Button type="button" variant="ghost" size="sm" onClick={clearDone}>
              Clear added photos from this list
            </Button>
          )}
        </>
      )}
    </div>
  );
}
