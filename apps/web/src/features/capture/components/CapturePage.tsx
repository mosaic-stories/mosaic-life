// The capture page: choose or photograph the pages of a letter or handwritten
// story, put them in order, then send them to be read. Nothing is uploaded or
// requested until "Read these pages" is pressed, so leaving earlier sends
// nothing. Pages go up privately, one at a time (no gallery row, origin = this
// legacy); a page already uploaded is kept and not sent again on a retry.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowDown, ArrowLeft, ArrowUp, Camera, ImagePlus, Loader2, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  confirmMediaUpload,
  createMediaUpload,
  putUpload,
  WorldApiError,
} from '@/sdk/world';
import { worldClient } from '@/features/knowledge/worldClient';
import { validateFile } from '@/features/media';
import { useCreateCapture } from '../hooks/useCaptures';
import WriterChoice, { type WriterValue } from './WriterChoice';

export const MAX_PAGES = 10;
const ACCEPT = 'image/jpeg,image/png,image/webp';
const ACCEPTED_TYPES = ACCEPT.split(',');

interface PageItem {
  key: string;
  file: File;
  url: string;
}

type Phase = 'idle' | 'uploading' | 'creating';

export interface CapturePageProps {
  legacyId: string;
}

function describeFailure(error: unknown): string {
  if (error instanceof WorldApiError) {
    if (error.status === 429) {
      return "You've sent a lot of pages lately. Please try again in a little while.";
    }
    if (error.status === 403) return 'You do not have permission to add pages here.';
    if (error.status === 422) {
      return "One of these pages couldn't be used. Take it out and try again.";
    }
  }
  return "Something went wrong sending your pages. The ones that went up are kept; try again.";
}

export default function CapturePage({ legacyId }: CapturePageProps) {
  const navigate = useNavigate();
  const createCapture = useCreateCapture(legacyId);
  const [pages, setPages] = useState<PageItem[]>([]);
  const [phase, setPhase] = useState<Phase>('idle');
  const [uploaded, setUploaded] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Who wrote it; nothing goes up until "Read these pages".
  const [writer, setWriter] = useState<WriterValue>({ ready: false, teller: null });
  const pickRef = useRef<HTMLInputElement>(null);
  const cameraRef = useRef<HTMLInputElement>(null);
  const counter = useRef(0);
  // Page key -> media id, for pages already uploaded and confirmed.
  const uploadedIds = useRef(new Map<string, string>());
  // Every object URL made, revoked once on unmount.
  const urls = useRef(new Set<string>());

  useEffect(() => {
    const held = urls.current;
    return () => {
      held.forEach((url) => URL.revokeObjectURL(url));
      held.clear();
    };
  }, []);

  const busy = phase !== 'idle';

  const addFiles = useCallback(
    (chosen: File[]) => {
      if (chosen.length === 0) return;
      const messages: string[] = [];
      const usable: File[] = [];
      for (const file of chosen) {
        if (!ACCEPTED_TYPES.includes(file.type)) {
          messages.push(`${file.name} isn't a JPEG, PNG or WebP picture.`);
        } else if (validateFile(file)) {
          // The type is fine, so what is left is the size limit.
          messages.push(`${file.name} is larger than 10 MB.`);
        } else {
          usable.push(file);
        }
      }
      const room = MAX_PAGES - pages.length;
      if (usable.length > room) {
        messages.push(
          `A letter can have up to ${MAX_PAGES} pages at a time. Send these first, then add the rest.`,
        );
      }
      const added = usable.slice(0, Math.max(room, 0)).map((file) => {
        const url = URL.createObjectURL(file);
        urls.current.add(url);
        return { key: `page-${(counter.current += 1)}`, file, url };
      });
      setPages((all) => [...all, ...added]);
      setNotice(messages.length > 0 ? messages.join(' ') : null);
      setError(null);
    },
    [pages.length],
  );

  const handlePick = (event: React.ChangeEvent<HTMLInputElement>) => {
    const chosen = Array.from(event.target.files ?? []);
    // Let the same file be chosen again.
    event.target.value = '';
    addFiles(chosen);
  };

  const move = (index: number, by: -1 | 1) => {
    setPages((all) => {
      const target = index + by;
      if (target < 0 || target >= all.length) return all;
      const next = [...all];
      const [item] = next.splice(index, 1);
      next.splice(target, 0, item as PageItem);
      return next;
    });
  };

  const remove = (key: string) => {
    setPages((all) => {
      const gone = all.find((p) => p.key === key);
      if (gone) {
        URL.revokeObjectURL(gone.url);
        urls.current.delete(gone.url);
      }
      return all.filter((p) => p.key !== key);
    });
    uploadedIds.current.delete(key);
    setNotice(null);
  };

  const send = async () => {
    if (pages.length === 0 || busy || !writer.ready) return;
    setError(null);
    setNotice(null);
    const order = pages;
    try {
      setPhase('uploading');
      setUploaded(order.filter((p) => uploadedIds.current.has(p.key)).length);
      for (const page of order) {
        if (uploadedIds.current.has(page.key)) continue;
        // Private by construction: no gallery row, and the server records this
        // legacy as the upload's origin, which `createCapture` requires.
        const target = await createMediaUpload(worldClient, legacyId, {
          filename: page.file.name,
          contentType: page.file.type,
          sizeBytes: page.file.size,
          gallery: false,
        });
        await putUpload(target, page.file);
        const media = await confirmMediaUpload(worldClient, legacyId, target.media_id);
        uploadedIds.current.set(page.key, media.id);
        setUploaded((n) => n + 1);
      }
      setPhase('creating');
      const mediaIds = order.map((p) => uploadedIds.current.get(p.key) as string);
      const capture = await createCapture.mutateAsync({
        kind: 'page',
        media_ids: mediaIds,
        teller: writer.teller,
      });
      navigate(`/legacy/${legacyId}/capture/${capture.id}`);
    } catch (failure) {
      setError(describeFailure(failure));
      setPhase('idle');
    }
  };

  const retrying = error !== null && uploadedIds.current.size > 0;
  const full = pages.length >= MAX_PAGES;

  let status: string | null = null;
  if (phase === 'uploading') status = `${uploaded} of ${pages.length} uploaded`;
  else if (phase === 'creating') status = 'Sending your pages to be read…';

  return (
    <main className="mx-auto max-w-2xl px-4 py-8 sm:px-6">
      <Link
        to={`/legacy/${legacyId}`}
        className="mb-6 inline-flex items-center gap-2 text-sm text-neutral-500 hover:text-neutral-800"
      >
        <ArrowLeft className="size-4" aria-hidden="true" />
        Back
      </Link>
      <h1 className="font-serif text-2xl font-semibold text-neutral-900">Add a letter or page</h1>
      <p className="mt-2 text-neutral-600">
        Photograph or choose the pages, in any order, and we&rsquo;ll read them into a draft only you
        can see.
      </p>

      <div className="mt-6 flex flex-wrap gap-3">
        <Button
          type="button"
          variant="outline"
          className="min-h-11 gap-2"
          disabled={busy || full}
          onClick={() => pickRef.current?.click()}
        >
          <ImagePlus className="size-4" aria-hidden="true" />
          Choose pictures
        </Button>
        <Button
          type="button"
          variant="outline"
          className="min-h-11 gap-2"
          disabled={busy || full}
          onClick={() => cameraRef.current?.click()}
        >
          <Camera className="size-4" aria-hidden="true" />
          Take a photo
        </Button>
        <input
          ref={pickRef}
          type="file"
          accept={ACCEPT}
          multiple
          hidden
          tabIndex={-1}
          aria-label="Choose page pictures"
          data-testid="capture-file-input"
          onChange={handlePick}
        />
        <input
          ref={cameraRef}
          type="file"
          accept={ACCEPT}
          capture="environment"
          hidden
          tabIndex={-1}
          aria-label="Take a photo of a page"
          data-testid="capture-camera-input"
          onChange={handlePick}
        />
      </div>

      {notice && (
        <p role="status" className="mt-3 text-sm text-neutral-600">
          {notice}
        </p>
      )}

      {pages.length > 0 && (
        <ol className="mt-6 space-y-3" aria-label="Pages, in reading order">
          {pages.map((page, index) => (
            <li
              key={page.key}
              className="flex items-center gap-3 rounded-lg border border-neutral-200 p-2"
            >
              <img
                src={page.url}
                alt={`Page ${index + 1}`}
                className="size-20 shrink-0 rounded object-cover"
              />
              <span className="min-w-0 flex-1 truncate text-sm text-neutral-700">
                Page {index + 1}
                <span className="block truncate text-xs text-neutral-500">{page.file.name}</span>
              </span>
              <div className="flex shrink-0 gap-1">
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="size-11"
                  aria-label={`Move page ${index + 1} up`}
                  disabled={busy || index === 0}
                  onClick={() => move(index, -1)}
                >
                  <ArrowUp className="size-4" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="size-11"
                  aria-label={`Move page ${index + 1} down`}
                  disabled={busy || index === pages.length - 1}
                  onClick={() => move(index, 1)}
                >
                  <ArrowDown className="size-4" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="size-11"
                  aria-label={`Remove page ${index + 1}`}
                  disabled={busy}
                  onClick={() => remove(page.key)}
                >
                  <X className="size-4" aria-hidden="true" />
                </Button>
              </div>
            </li>
          ))}
        </ol>
      )}

      <WriterChoice legacyId={legacyId} disabled={busy} onChange={setWriter} />

      <div className="mt-6 flex flex-wrap items-center gap-3">
        <Button
          type="button"
          className="min-h-11 gap-2"
          disabled={pages.length === 0 || busy || !writer.ready}
          onClick={() => void send()}
        >
          {busy && <Loader2 className="size-4 animate-spin" aria-hidden="true" />}
          {retrying ? 'Try again' : 'Read these pages'}
        </Button>
        {status && (
          <span role="status" className="text-sm text-neutral-600">
            {status}
          </span>
        )}
      </div>

      {error && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {error}
        </p>
      )}
    </main>
  );
}
