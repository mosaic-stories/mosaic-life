// The photos attached to a story, as a quiet row of thumbnails after the body
// on the reading page. Choosing one shows it larger, with its caption, in the
// shared Dialog. Renders nothing while loading, on error or when there are no
// photos, so the page never shows an empty heading or placeholder.
import { useState } from 'react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import type { WorldAttachmentWithMedia } from '@/sdk/world';
import { SourcesPanel } from '@/features/capture/components/SourcesPanel';
import { sourcePages } from '@/features/capture/sourcePages';
import { useStoryAttachments } from '../hooks/useStoryAttachments';

const FALLBACK_ALT = 'Photo attached to this story';

export interface AttachedPhotosProps {
  legacyId: string;
  storyId: string;
}

function altFor(entry: WorldAttachmentWithMedia): string {
  const caption = entry.media.caption?.trim();
  return caption || FALLBACK_ALT;
}

function PhotoThumbnails({ photos }: { photos: WorldAttachmentWithMedia[] }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const selected = photos.find((entry) => entry.media.id === openId) ?? null;
  const selectedCaption = selected?.media.caption?.trim() || null;

  return (
    <section aria-label="Photos attached to this story" className="mt-8">
      <ul className="flex flex-wrap gap-3">
        {photos.map((entry) => (
          <li key={entry.media.id}>
            <button
              type="button"
              onClick={() => setOpenId(entry.media.id)}
              aria-label={
                entry.media.caption?.trim()
                  ? `View photo: ${entry.media.caption.trim()}`
                  : 'View photo'
              }
              className="block overflow-hidden rounded-lg border border-stone-200 bg-stone-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-theme-primary focus-visible:ring-offset-2 transition-opacity hover:opacity-90"
            >
              <img
                src={entry.media.content_path}
                alt=""
                loading="lazy"
                className="size-24 object-cover sm:size-28"
              />
            </button>
          </li>
        ))}
      </ul>

      <Dialog open={selected !== null} onOpenChange={(open) => !open && setOpenId(null)}>
        <DialogContent className="sm:max-w-3xl">
          {selected && (
            <>
              <DialogHeader>
                <DialogTitle className="sr-only">Attached photo</DialogTitle>
                <DialogDescription className={selectedCaption ? 'font-serif text-base text-neutral-700' : 'sr-only'}>
                  {selectedCaption ?? FALLBACK_ALT}
                </DialogDescription>
              </DialogHeader>
              <img
                src={selected.media.content_path}
                alt={altFor(selected)}
                className="mx-auto max-h-[70vh] w-auto max-w-full rounded-md object-contain"
              />
            </>
          )}
        </DialogContent>
      </Dialog>
    </section>
  );
}

export default function AttachedPhotos({ legacyId, storyId }: AttachedPhotosProps) {
  const { data } = useStoryAttachments(legacyId, storyId);

  // Source pages (a story made from a capture) are shown in full, each with a
  // way to read its transcription. Other photos stay as thumbnails.
  const sources = sourcePages(data?.attachments);
  const photos = (data?.attachments ?? [])
    .filter((entry) => entry.role !== 'source' && entry.media.content_type.startsWith('image/'))
    .sort((a, b) => a.position - b.position);

  if (photos.length === 0 && sources.length === 0) return null;

  return (
    <>
      {sources.length > 0 && (
        <div className="mt-8">
          <SourcesPanel legacyId={legacyId} sources={sources} />
        </div>
      )}
      {photos.length > 0 && <PhotoThumbnails photos={photos} />}
    </>
  );
}
